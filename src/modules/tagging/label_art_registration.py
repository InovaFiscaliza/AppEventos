"""Valida e grava a arte das etiquetas de um lote."""

import logging
from collections.abc import Iterator
from contextlib import closing, contextmanager

from psycopg import Error

from src.modules.arts.label_identity import LabelIdentity
from src.modules.arts.models import ArtError
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import (
    LabelBatch,
    TaggingError,
)

logger = logging.getLogger(__name__)
_CHANGED_BATCH = "O lote mudou enquanto a página estava aberta. Abra a arte de novo."


class LabelArtRegistration:
    """Aplica as regras da arte a partir da página de um evento.

    A arte vale para todos os lotes do mesmo modelo: os que têm o mesmo dono, a
    mesma permissão e a mesma sigla, como os trechos de uma numeração não
    sequencial. A autorização e a situação do evento devem ser conferidas antes.

    Args:
        None.

    Returns:
        LabelArtRegistration: Fluxo da arte, sem estado próprio.
    """

    def find_models(
        self, batch_id: int, event_id: int | None, group_id: int | None
    ) -> list[LabelBatch]:
        """Localiza o lote e os outros do mesmo modelo.

        Args:
            batch_id (int): Lote cuja arte é aberta.
            event_id (int | None): Evento de cuja página partiu o pedido; None
                na página do grupo, que alcança os lotes de todas as sedes.
            group_id (int | None): Grupo do evento, ou o grupo consultado.

        Returns:
            list[LabelBatch]: O lote pedido e, depois dele, os do mesmo modelo.

        Raises:
            TaggingError: Se o lote não existir, for de outro evento ou o banco
                falhar (`unavailable`).
        """
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            batches = handler.list_batches(event_id, group_id)
        batch = next((item for item in batches if item.id == batch_id), None)
        if batch is None:
            raise TaggingError("O lote não existe mais.")
        if event_id is not None and batch.event_id not in (None, event_id):
            raise TaggingError(
                f"O lote {batch.title} é de outro evento. Mude a arte na página dele."
            )
        others = [item for item in batches if item.id != batch_id]
        return [batch, *(item for item in others if item.model() == batch.model())]

    def save(self, identity: str, content: bytes, batches: list[LabelBatch]) -> None:
        """Grava a aparência escolhida em todos os lotes do modelo.

        Args:
            identity (str): Escolha da tela, em JSON (LabelIdentity).
            content (bytes): Arquivo SVG, PNG ou JPG. Vazio mantém a imagem atual.
            batches (list[LabelBatch]): Lotes de find_models.

        Returns:
            None.

        Raises:
            TaggingError: Se a escolha ou o arquivo for recusado, os lotes
                tiverem mudado ou o banco falhar (`unavailable`).
        """
        try:
            art = LabelIdentity.parse(identity).build_art(content, batches[0].art)
        except ArtError as error:
            raise TaggingError(str(error)) from error
        ids = [batch.id for batch in batches if batch.id is not None]
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            saved = (
                handler.replace_art(ids, art)
                if art is None or art.id is None
                else handler.move_art_number(ids, art)
            )
        if not saved:
            raise TaggingError(_CHANGED_BATCH)

    @staticmethod
    @contextmanager
    def _translate_db_error() -> Iterator[None]:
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
            logger.exception("Falha ao acessar a arte das etiquetas.")
            raise TaggingError(
                "Não foi possível acessar a arte no banco de dados.", unavailable=True
            ) from error
