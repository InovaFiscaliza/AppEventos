"""Exclui lotes de etiquetas."""

from contextlib import closing

from psycopg.errors import ForeignKeyViolation

from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_models import LabelModels
from src.modules.tagging.models import (
    LabelBatch,
    TaggingError,
)

_CHANGED_BATCH = "O lote mudou enquanto a página estava aberta. Confira a lista."


class LabelBatchRegistration(LabelModels):
    """Aplica as regras da exclusão de lotes pelo dono deles.

    O dono é o grupo ou o evento fora de um; o outro vem None. A autorização (modo
    Administrador ou Desenvolvedor) e a situação do evento devem ser conferidas
    antes. O cadastro e a ligação ao evento são do EventRegistration e do
    EventGroupRegistration.

    Args:
        None.

    Returns:
        LabelBatchRegistration: Fluxo de exclusão, sem estado próprio.
    """

    def delete_model(
        self, batch_id: int, event_id: int | None, group_id: int | None
    ) -> list[LabelBatch]:
        """Apaga um modelo de etiqueta: a arte e todas as faixas dele.

        Args:
            batch_id (int): Um dos lotes do modelo.
            event_id (int | None): Evento fora de grupo, dono dos lotes.
            group_id (int | None): Grupo dono dos lotes.

        Returns:
            list[LabelBatch]: Lotes apagados, o pedido primeiro.

        Raises:
            TaggingError: Se o lote for de outro dono, alguma faixa já tiver
                etiquetas usadas ou o banco falhar.
        """
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            batches = self._find_model(handler, batch_id, event_id, group_id)
            self._delete(handler, batches)
        return batches

    def delete_all(self, event_id: int | None, group_id: int | None) -> int:
        """Apaga todas as etiquetas do dono: artes e faixas.

        No grupo, vão as de todas as sedes.

        Args:
            event_id (int | None): Evento fora de grupo, dono dos lotes.
            group_id (int | None): Grupo dono dos lotes.

        Returns:
            int: Quantidade de lotes apagados.

        Raises:
            TaggingError: Se não houver lotes, algum já tiver etiquetas usadas
                ou o banco falhar.
        """
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            batches = handler.list_batches(event_id, group_id)
            if not batches:
                raise TaggingError("Não há lotes para excluir.")
            self._delete(handler, batches)
        return len(batches)

    @staticmethod
    def _delete(handler: LabelBatchHandler, batches: list[LabelBatch]) -> None:
        """Apaga os lotes, recusando os que têm etiquetas usadas.

        Args:
            handler (LabelBatchHandler): Handler aberto.
            batches (list[LabelBatch]): Lotes lidos por list_batches.

        Returns:
            None.

        Raises:
            TaggingError: Se algum lote tiver etiquetas usadas ou tiver mudado.
            psycopg.Error: Se a exclusão falhar.
        """
        if used := [batch.title for batch in batches if batch.used]:
            raise TaggingError(
                "Nada foi excluído: já há etiquetas usadas em testes no"
                f"{'s lotes' if len(used) > 1 else ' lote'} {', '.join(used)}."
            )
        try:
            deleted = handler.delete_batches(
                [batch.id for batch in batches if batch.id]
            )
        except ForeignKeyViolation as error:
            raise TaggingError(
                "Nada foi excluído: um dos lotes passou a ter etiquetas usadas."
            ) from error
        if not deleted:
            raise TaggingError(_CHANGED_BATCH)
