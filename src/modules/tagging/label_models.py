"""Localiza os lotes de etiquetas para as regras de cadastro e de arte."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from psycopg import Error

from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch, TaggingError

logger = logging.getLogger(__name__)


class LabelModels:
    """Base das regras que partem de um lote da página do evento ou do grupo.

    Um modelo são os lotes com o mesmo dono, permissão e prefixo, que dividem a
    arte, como os trechos de uma numeração não sequencial.

    Args:
        None.

    Returns:
        LabelModels: Regras comuns, sem estado próprio.
    """

    failure_message = "Não foi possível gravar o lote no banco de dados."

    @staticmethod
    def _find_model(
        handler: LabelBatchHandler,
        batch_id: int,
        event_id: int | None,
        group_id: int | None,
        hint: str,
    ) -> list[LabelBatch]:
        """Localiza o lote e os outros do mesmo modelo.

        Args:
            handler (LabelBatchHandler): Handler aberto.
            batch_id (int): Lote.
            event_id (int | None): Evento da página; None na página do grupo,
                que alcança os lotes de todas as sedes.
            group_id (int | None): Grupo do evento, ou o grupo da página.
            hint (str): O que fazer se o lote for de outro evento.

        Returns:
            list[LabelBatch]: O lote pedido e, depois dele, os do mesmo modelo.

        Raises:
            TaggingError: Se o lote não existir ou for de outro evento.
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        batches = handler.list_batches(event_id, group_id)
        batch = LabelModels._find_batch(batches, batch_id)
        if event_id is not None and batch.event_id not in (None, event_id):
            raise TaggingError(f"O lote {batch.title} é de outro evento. {hint}")
        others = [item for item in batches if item.id != batch_id]
        return [batch, *(item for item in others if item.model() == batch.model())]

    @staticmethod
    def _find_batch(batches: list[LabelBatch], batch_id: int) -> LabelBatch:
        """Localiza o lote entre os que dividem a numeração.

        Args:
            batches (list[LabelBatch]): Lotes do evento ou do grupo.
            batch_id (int): Lote.

        Returns:
            LabelBatch: Lote encontrado.

        Raises:
            TaggingError: Se o lote não existir ou for de outro dono.
        """
        batch = next((item for item in batches if item.id == batch_id), None)
        if batch is None:
            raise TaggingError("O lote não existe mais.")
        return batch

    @contextmanager
    def _translate_db_error(self) -> Iterator[None]:
        """Traduz as falhas do banco em mensagem para a tela.

        Args:
            None.

        Returns:
            Iterator[None]: Contexto da operação.

        Raises:
            TaggingError: Se o banco falhar (`unavailable`).
        """
        try:
            yield
        except Error as error:
            logger.exception("Falha ao acessar os lotes de etiquetas.")
            raise TaggingError(self.failure_message, unavailable=True) from error
