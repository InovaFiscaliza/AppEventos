"""Consulta e grava os lotes de etiquetas dos eventos e grupos."""

from collections.abc import Iterable, Sequence
from dataclasses import replace

from src.infra.db_handler import DbRow
from src.modules.tagging.label_batch_writer import LabelBatchWriter
from src.modules.tagging.models import LabelArt, LabelBatch, TaggingLabel


class LabelBatchHandler(LabelBatchWriter):
    """Lê e grava TB_ETIQUETA_LOTE no esquema SC_EVENTOS.

    O dono da numeração é o grupo ou, no evento isolado, o próprio evento.

    Args:
        None.

    Returns:
        LabelBatchHandler: Handler configurado para abrir a sessão sob demanda.
    """

    def list_batches(self, event_id: int, group_id: int | None) -> list[LabelBatch]:
        """Lista os lotes que dividem a numeração com o evento.

        Num grupo, traz os de todas as sedes e os que aguardam evento.

        Args:
            event_id (int): Evento consultado.
            group_id (int | None): Grupo do evento, ou None se for isolado.

        Returns:
            list[LabelBatch]: Lotes em ordem de numeração, com o nome do evento
                ligado e a quantidade de etiquetas usadas.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            rows = self._select_batch(
                LabelBatch.TABLE,
                self._owner(event_id, group_id),
                order_by=(("NU_INICIAL", "ASC"),),
            )
            if not rows:
                return []
            events = self._select_batch(
                "TB_EVENTO",
                {"ID_EVENTO__in": list({row["ID_EVENTO"] for row in rows} - {None})},
                columns=("ID_EVENTO", "NO_EVENTO"),
            )
            usage = self._select_aggregate(
                TaggingLabel.TABLE,
                {"QT_USADAS": ("count", None, None)},
                group_by=("ID_LOTE_ETIQUETA",),
                where={"ID_LOTE_ETIQUETA__in": [r["ID_LOTE_ETIQUETA"] for r in rows]},
            )
            arts = self._read_label_arts(row["ID_ARTE_ETIQUETA"] for row in rows)
        names = {event["ID_EVENTO"]: event["NO_EVENTO"] for event in events}
        used = {row["ID_LOTE_ETIQUETA"]: row["QT_USADAS"] for row in usage}
        return [
            LabelBatch.from_row(
                row,
                names.get(row["ID_EVENTO"]),
                used.get(row["ID_LOTE_ETIQUETA"], 0),
                arts.get(row["ID_ARTE_ETIQUETA"]),
            )
            for row in rows
        ]

    def insert_batches(self, batches: Sequence[LabelBatch]) -> None:
        """Grava os lotes de um evento ou grupo, todos ou nenhum.

        Args:
            batches (Sequence[LabelBatch]): Lotes validados, do mesmo dono.

        Returns:
            None.

        Raises:
            BatchOverlapError: Se parte de uma faixa já for de outro lote.
            psycopg.Error: Se a gravação falhar.
        """
        self._add_label_batches(batches)

    def link_batch(self, batch: LabelBatch, event_id: int) -> bool:
        """Liga um lote que aguarda ao evento da sede.

        Args:
            batch (LabelBatch): Lote de grupo lido por list_batches.
            event_id (int): Evento da sede.

        Returns:
            bool: False se o lote não existir mais ou já estiver ligado.

        Raises:
            BatchOverlapError: Se o evento já tiver um lote com os mesmos números.
            psycopg.Error: Se a gravação falhar.
        """
        with self._unit_of_work():
            self._select_batch(
                "TB_GRUPO_EVENTO",
                {"ID_GRUPO_EVENTO": batch.group_id},
                columns=("ID_GRUPO_EVENTO",),
                for_update=True,
            )
            self._check_overlap(replace(batch, event_id=event_id))
            return bool(
                self._update_row(
                    LabelBatch.TABLE,
                    {"ID_EVENTO": event_id},
                    {
                        "ID_LOTE_ETIQUETA": batch.id,
                        "ID_GRUPO_EVENTO": batch.group_id,
                        "ID_EVENTO": None,
                    },
                )
            )

    def unlink_batch(self, batch_id: int, event_id: int) -> bool:
        """Desliga o lote do evento, se nenhuma etiqueta dele tiver sido usada.

        Args:
            batch_id (int): Lote de sede.
            event_id (int): Evento a que o lote está ligado.

        Returns:
            bool: False se o lote já tiver etiquetas usadas ou não estiver mais
                ligado ao evento.

        Raises:
            psycopg.Error: Se a gravação falhar.
        """
        with self._unit_of_work():
            # O bloqueio segura a gravação de testes com etiquetas do lote.
            self._select_batch(
                LabelBatch.TABLE,
                {"ID_LOTE_ETIQUETA": batch_id},
                columns=("ID_LOTE_ETIQUETA",),
                for_update=True,
            )
            if self._select_row(
                TaggingLabel.TABLE,
                {"ID_LOTE_ETIQUETA": batch_id},
                columns=("ID_LOTE_ETIQUETA",),
            ):
                return False
            return bool(
                self._update_row(
                    LabelBatch.TABLE,
                    {"ID_EVENTO": None},
                    {"ID_LOTE_ETIQUETA": batch_id, "ID_EVENTO": event_id},
                )
            )

    def delete_batch(self, batch_id: int, event_id: int | None) -> bool:
        """Apaga um lote. O banco recusa se houver etiquetas usadas.

        Args:
            batch_id (int): Lote.
            event_id (int | None): Evento a que o lote estava ligado na leitura.

        Returns:
            bool: False se o lote não existir mais ou tiver mudado de evento.

        Raises:
            psycopg.errors.ForeignKeyViolation: Se o lote tiver etiquetas usadas.
            psycopg.Error: Se a exclusão falhar.
        """
        where = {"ID_LOTE_ETIQUETA": batch_id, "ID_EVENTO": event_id}
        with self._unit_of_work():
            row = self._select_row(
                LabelBatch.TABLE, where, columns=("ID_ARTE_ETIQUETA",)
            )
            if row is None or not self._delete_row(LabelBatch.TABLE, where):
                return False
            self._delete_unused_arts([row["ID_ARTE_ETIQUETA"]])
        return True

    # --- Arte ---

    def get_art_image(self, art_id: int) -> bytes | None:
        """Lê a imagem de uma arte.

        Args:
            art_id (int): Arte.

        Returns:
            bytes | None: Arquivo PNG; None se a arte não existir ou for desenhada
                na aplicação.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        row = self._select_row(
            LabelArt.TABLE, {"ID_ARTE_ETIQUETA": art_id}, columns=("BI_ARTE",)
        )
        if row is None or row["BI_ARTE"] is None:
            return None
        return bytes(row["BI_ARTE"])

    def replace_art(self, batch_ids: Sequence[int], art: LabelArt | None) -> bool:
        """Troca a arte dos lotes e apaga a anterior, se ninguém mais a usar.

        A troca cria outro registro: como a imagem de um identificador nunca
        muda, o navegador pode guardá-la.

        Args:
            batch_ids (Sequence[int]): Lotes do mesmo modelo.
            art (LabelArt | None): Arte nova; None só retira a atual.

        Returns:
            bool: False, sem gravar nada, se algum lote não existir mais.

        Raises:
            psycopg.Error: Se a gravação falhar.
        """
        with self._unit_of_work():
            rows = self._lock_batches(batch_ids)
            if len(rows) != len(batch_ids):
                return False
            art_id = None if art is None else self._insert_label_art(art)
            self._set_art(batch_ids, art_id)
            self._delete_unused_arts(row["ID_ARTE_ETIQUETA"] for row in rows)
        return True

    def move_art_number(self, batch_ids: Sequence[int], art: LabelArt) -> bool:
        """Grava a posição do número e põe a arte em todos os lotes do modelo.

        Args:
            batch_ids (Sequence[int]): Lotes do mesmo modelo.
            art (LabelArt): Arte gravada, com a posição nova.

        Returns:
            bool: False, sem gravar nada, se um lote não existir mais ou a arte
                tiver sido trocada.

        Raises:
            psycopg.Error: Se a gravação falhar.
        """
        with self._unit_of_work():
            rows = self._lock_batches(batch_ids)
            if len(rows) != len(batch_ids) or art.id not in {
                row["ID_ARTE_ETIQUETA"] for row in rows
            }:
                return False
            self._update_row(
                LabelArt.TABLE, art.position_columns(), {"ID_ARTE_ETIQUETA": art.id}
            )
            self._set_art(batch_ids, art.id)
            self._delete_unused_arts(row["ID_ARTE_ETIQUETA"] for row in rows)
        return True

    def _lock_batches(self, batch_ids: Sequence[int]) -> list[DbRow]:
        """Bloqueia os lotes e lê a arte atual de cada um.

        Args:
            batch_ids (Sequence[int]): Lotes.

        Returns:
            list[DbRow]: `ID_ARTE_ETIQUETA` de cada lote encontrado.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            LabelBatch.TABLE,
            {"ID_LOTE_ETIQUETA__in": list(batch_ids)},
            columns=("ID_ARTE_ETIQUETA",),
            order_by=(("ID_LOTE_ETIQUETA", "ASC"),),
            for_update=True,
        )

    def _set_art(self, batch_ids: Sequence[int], art_id: int | None) -> None:
        """Aponta os lotes para uma arte.

        Args:
            batch_ids (Sequence[int]): Lotes bloqueados.
            art_id (int | None): Arte, ou None para nenhuma.

        Returns:
            None.

        Raises:
            psycopg.Error: Se a gravação falhar.
        """
        for batch_id in batch_ids:
            self._update_row(
                LabelBatch.TABLE,
                {"ID_ARTE_ETIQUETA": art_id},
                {"ID_LOTE_ETIQUETA": batch_id},
            )

    def _delete_unused_arts(self, art_ids: Iterable[int | None]) -> None:
        """Apaga as artes que nenhum lote usa mais.

        Args:
            art_ids (Iterable[int | None]): Artes que os lotes deixaram de usar.

        Returns:
            None.

        Raises:
            psycopg.Error: Se a gravação falhar.
        """
        for art_id in set(art_ids) - {None}:
            where = {"ID_ARTE_ETIQUETA": art_id}
            if not self._select_batch(
                LabelBatch.TABLE, where, columns=("ID_LOTE_ETIQUETA",), limit=1
            ):
                self._delete_row(LabelArt.TABLE, where)

    @staticmethod
    def _owner(event_id: int, group_id: int | None) -> dict[str, object]:
        """Filtra os lotes pelo dono da numeração.

        Args:
            event_id (int): Evento.
            group_id (int | None): Grupo do evento, ou None.

        Returns:
            dict[str, object]: Filtro de TB_ETIQUETA_LOTE.
        """
        if group_id is None:
            return {"ID_EVENTO": event_id}
        return {"ID_GRUPO_EVENTO": group_id}
