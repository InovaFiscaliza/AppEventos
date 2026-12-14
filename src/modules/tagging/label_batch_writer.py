"""Grava lotes de etiquetas sem deixar que as numerações se sobreponham."""

from collections.abc import Sequence
from typing import cast

from src.modules.tagging.label_art_reader import LabelArtReader
from src.modules.tagging.models import BatchOverlapError, LabelArt, LabelBatch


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
            if batches[0].group_id is None
            else ("TB_GRUPO_EVENTO", "ID_GRUPO_EVENTO", batches[0].group_id)
        )
        saved_arts: dict[tuple[int, str | None], int] = {}
        with self._unit_of_work():
            self._select_batch(table, {key: owner_id}, columns=(key,), for_update=True)
            for batch in batches:
                self._check_overlap(batch)
                if batch.art is not None:
                    # Um registro por prefixo: cada modelo muda de arte sozinho.
                    art_key = (id(batch.art), batch.code)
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
            if batch.group_id is None
            else {"ID_GRUPO_EVENTO": batch.group_id}
        )
        rows = self._select_batch(
            LabelBatch.TABLE,
            {**owner, "NU_INICIAL__lte": batch.last, "NU_FINAL__gte": batch.first},
            order_by=(("NU_INICIAL", "ASC"),),
        )
        for row in rows:
            other = LabelBatch.from_row(row)
            same_code = (batch.code or "").casefold() == (other.code or "").casefold()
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
        row = self._insert_row(
            LabelArt.TABLE, art.columns(), returning=("ID_ARTE_ETIQUETA",)
        )
        if row is None:
            raise RuntimeError("A inserção da arte não retornou o código.")
        return cast(int, row["ID_ARTE_ETIQUETA"])
