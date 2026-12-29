"""Grava lotes de etiquetas sem deixar que as numerações se sobreponham."""

from collections.abc import Iterable, Sequence
from dataclasses import replace

from src.modules.arts.label_art_reader import LabelArtReader
from src.modules.arts.models import LabelArt
from src.modules.tagging.models import (
    BatchOverlapError,
    LabelBatch,
    LabelBatchChanges,
    TaggingError,
    TaggingLabel,
)


class LabelBatchWriter(LabelArtReader):
    """Base dos handlers que gravam em TB_ETIQUETA_LOTE.

    Evento, grupo e lote avulso gravam lotes em transações próprias; a regra de
    não sobreposição fica só aqui.

    Args:
        None.

    Returns:
        LabelBatchWriter: Handler configurado para abrir a sessão sob demanda.
    """

    def _add_label_batches(self, batches: Sequence[LabelBatch]) -> None:
        """Grava os lotes, ou nenhum se um deles se sobrepuser a outro.

        Todos têm o mesmo dono: o grupo ou, no evento isolado, o evento. O
        bloqueio dele impede que dois cadastros simultâneos passem pela
        conferência com faixas sobrepostas. O lote sem arte herda a dos que já
        existem do mesmo modelo.

        Args:
            batches (Sequence[LabelBatch]): Lotes já validados. Pode ser vazia.

        Returns:
            None.

        Raises:
            BatchOverlapError: Se parte de uma faixa já for de outro lote.
            psycopg.Error: Se a gravação falhar.
        """
        if not batches:
            return
        table, key, owner_id = (
            ("TB_EVENTO", "ID_EVENTO", batches[0].event_id)
            if batches[0].event_group_id is None
            else ("TB_GRUPO_EVENTO", "ID_GRUPO_EVENTO", batches[0].event_group_id)
        )
        saved_arts: dict[tuple[int, str | None], int] = {}
        with self._unit_of_work():
            self._select_batch(table, {key: owner_id}, columns=(key,), for_update=True)
            for batch in batches:
                self._check_overlap(batch)
                if batch.art is not None:
                    # Um registro por prefixo: cada modelo muda de arte sozinho.
                    art_key = (id(batch.art), batch.acronym)
                    if art_key not in saved_arts:
                        saved_arts[art_key] = self._insert_label_art(batch.art)
                    art_id = saved_arts[art_key]
                else:
                    siblings = self._select_batch(
                        LabelBatch.TABLE, batch.model(), columns=("ID_ARTE_ETIQUETA",)
                    )
                    art_ids = [row["ID_ARTE_ETIQUETA"] for row in siblings]
                    art_id = next(filter(None, art_ids), None)
                self._insert_row(
                    LabelBatch.TABLE, {**batch.columns(), "ID_ARTE_ETIQUETA": art_id}
                )

    def _link_batches(
        self, batch_ids: Sequence[int], group_id: int, event_id: int
    ) -> bool:
        """Liga a um evento lotes de sede do grupo que aguardavam, tudo ou nada.

        Args:
            batch_ids (Sequence[int]): Lotes, sem repetição.
            group_id (int): Grupo dos lotes e do evento.
            event_id (int): Evento da sede.

        Returns:
            bool: False se um lote não existir mais no grupo ou já estiver
                ligado; dentro de uma transação, o chamador deve desfazê-la.

        Raises:
            BatchOverlapError: Se o evento ficar com números repetidos.
            psycopg.Error: Se a gravação falhar.
        """
        with self._unit_of_work():
            self._lock_group(group_id)
            rows = self._select_batch(
                LabelBatch.TABLE,
                {"ID_LOTE_ETIQUETA__in": list(batch_ids), "ID_GRUPO_EVENTO": group_id},
                for_update=True,
            )
            batches = [LabelBatch.from_row(row) for row in rows]
            if len(batches) != len(batch_ids) or not all(
                batch.is_waiting for batch in batches
            ):
                return False
            for batch in batches:
                self._check_overlap(replace(batch, event_id=event_id))
                self._update_row(
                    LabelBatch.TABLE,
                    {"ID_EVENTO": event_id},
                    {"ID_LOTE_ETIQUETA": batch.id},
                )
        return True

    def _unlink_batches(
        self, batch_ids: Sequence[int], group_id: int, event_id: int
    ) -> bool:
        """Desliga lotes de um evento, tudo ou nada: eles voltam a aguardar no grupo.

        Args:
            batch_ids (Sequence[int]): Lotes, sem repetição.
            group_id (int): Grupo dos lotes e do evento.
            event_id (int): Evento a que eles estão ligados.

        Returns:
            bool: False se um lote não for mais do evento; dentro de uma
                transação, o chamador deve desfazê-la.

        Raises:
            TaggingError: Se um lote já tiver etiquetas usadas em testes.
            psycopg.Error: Se a gravação falhar.
        """
        with self._unit_of_work():
            # O bloqueio segura a gravação de testes com etiquetas destes lotes.
            rows = self._select_batch(
                LabelBatch.TABLE,
                {
                    "ID_LOTE_ETIQUETA__in": list(batch_ids),
                    "ID_GRUPO_EVENTO": group_id,
                    "ID_EVENTO": event_id,
                },
                for_update=True,
            )
            if len(rows) != len(batch_ids):
                return False
            for batch in map(LabelBatch.from_row, rows):
                self._check_used_labels(batch, replace(batch, event_id=None))
                self._update_row(
                    LabelBatch.TABLE,
                    {"ID_EVENTO": None},
                    {"ID_LOTE_ETIQUETA": batch.id},
                )
        return True

    def _lock_group(self, group_id: int) -> None:
        """Bloqueia o grupo, dono da numeração, até o fim da transação.

        Args:
            group_id (int): ID_GRUPO_EVENTO.

        Returns:
            None.

        Raises:
            psycopg.Error: Se a consulta falhar.
        """
        self._select_batch(
            "TB_GRUPO_EVENTO",
            {"ID_GRUPO_EVENTO": group_id},
            columns=("ID_GRUPO_EVENTO",),
            for_update=True,
        )

    def _apply_batch_changes(self, group_id: int, changes: LabelBatchChanges) -> bool:
        """Exclui, altera e acrescenta lotes do grupo, tudo ou nada.

        Deve rodar dentro de uma transação do chamador, com o grupo bloqueado.
        As sobreposições são conferidas depois de todas as mudanças, para que
        duas faixas possam trocar números entre si.

        Args:
            group_id (int): Grupo dono dos lotes.
            changes (LabelBatchChanges): Mudanças validadas.

        Returns:
            bool: False se um lote alterado ou excluído não existir mais no
                grupo; o chamador deve desfazer a transação.

        Raises:
            TaggingError: Se uma mudança deixar de fora etiquetas usadas.
            BatchOverlapError: Se uma faixa se sobrepuser à de outro lote.
            psycopg.Error: Se a gravação falhar.
        """
        changed = {batch.id: batch for batch in changes.updated}
        ids = [*changed, *changes.deleted_ids]
        if ids:
            # O bloqueio segura a gravação de testes com etiquetas destes lotes.
            rows = self._select_batch(
                LabelBatch.TABLE,
                {"ID_LOTE_ETIQUETA__in": ids, "ID_GRUPO_EVENTO": group_id},
                for_update=True,
            )
            if len(rows) != len(set(ids)):
                return False
            saved = {row["ID_LOTE_ETIQUETA"]: LabelBatch.from_row(row) for row in rows}
            art_ids = {row["ID_LOTE_ETIQUETA"]: row["ID_ARTE_ETIQUETA"] for row in rows}
            for batch_id in ids:
                self._check_used_labels(saved[batch_id], changed.get(batch_id))
        if changes.deleted_ids:
            self._delete_batch(
                LabelBatch.TABLE, {"ID_LOTE_ETIQUETA__in": changes.deleted_ids}
            )
            self._delete_unused_arts(
                art_ids[batch_id] for batch_id in changes.deleted_ids
            )
        for batch in changes.updated:
            self._update_row(
                LabelBatch.TABLE,
                {
                    "SG_LOTE": batch.acronym,
                    "NU_INICIAL": batch.initial_number,
                    "NU_FINAL": batch.final_number,
                    "ID_EVENTO": batch.event_id,
                },
                {"ID_LOTE_ETIQUETA": batch.id},
            )
        self._add_label_batches(changes.added)
        for batch in changes.updated:
            self._check_overlap(batch)
        return True

    def _check_used_labels(self, saved: LabelBatch, batch: LabelBatch | None) -> None:
        """Recusa a mudança que deixaria etiquetas usadas sem lote válido.

        O prefixo pode mudar: corrige um erro de digitação sem mudar os números.

        Args:
            saved (LabelBatch): Lote como está no banco, já bloqueado.
            batch (LabelBatch | None): Lote alterado; None se for excluído.

        Returns:
            None.

        Raises:
            TaggingError: Se o lote tiver etiquetas usadas e for excluído,
                mudar de evento ou deixar alguma fora da faixa.
            psycopg.Error: Se a consulta falhar.
        """
        rows = self._select_batch(
            TaggingLabel.TABLE,
            {"ID_LOTE_ETIQUETA": saved.id},
            columns=("CO_ETIQUETA",),
        )
        if not rows:
            return
        if batch is None:
            raise TaggingError(
                f"O lote {saved.title} já tem etiquetas usadas em testes e não "
                "pode ser excluído."
            )
        if batch.event_id != saved.event_id:
            raise TaggingError(
                f"O lote {saved.title} já tem etiquetas usadas em testes e não "
                "pode mudar de evento."
            )
        outside = sorted(
            number
            for number in (int(row["CO_ETIQUETA"]) for row in rows)
            if not batch.initial_number <= number <= batch.final_number
        )
        if outside:
            raise TaggingError(
                f"A faixa nova de {saved.title} deixaria de fora etiquetas já "
                f"usadas em testes, como a {outside[0]:05d}."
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

    def _check_overlap(self, batch: LabelBatch) -> None:
        """Recusa o lote que repete números onde eles se confundiriam.

        O mesmo número só se repete no grupo com prefixos diferentes e em lotes
        que nunca valem no mesmo evento. O dono já deve estar bloqueado.

        Args:
            batch (LabelBatch): Lote novo, ou um gravado com o evento que receberá.

        Returns:
            None.

        Raises:
            BatchOverlapError: Se houver conflito com outro lote.
            psycopg.Error: Se a consulta falhar.
        """
        owner = (
            {"ID_EVENTO": batch.event_id}
            if batch.event_group_id is None
            else {"ID_GRUPO_EVENTO": batch.event_group_id}
        )
        rows = self._select_batch(
            LabelBatch.TABLE,
            {
                **owner,
                "NU_INICIAL__lte": batch.final_number,
                "NU_FINAL__gte": batch.initial_number,
            },
            order_by=(("NU_INICIAL", "ASC"),),
        )
        for row in rows:
            other = LabelBatch.from_row(row)
            same_code = (batch.acronym or "").casefold() == (
                other.acronym or ""
            ).casefold()
            if other.id != batch.id and (same_code or batch.meets(other)):
                raise BatchOverlapError(batch, other)

    def _insert_label_art(self, art: LabelArt) -> int:
        """Grava uma arte nova, com a imagem ou o modelo.

        Args:
            art (LabelArt): Arte ainda sem identificador.

        Returns:
            int: ID_ARTE_ETIQUETA gerado.

        Raises:
            psycopg.Error: Se a gravação falhar.
            RuntimeError: Se o insert não devolver o identificador.
        """
        return self._insert_returning(LabelArt.TABLE, art.columns(), "ID_ARTE_ETIQUETA")
