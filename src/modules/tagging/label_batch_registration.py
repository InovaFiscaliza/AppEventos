"""Valida, cadastra, liga e exclui lotes de etiquetas."""

import logging
from collections.abc import Iterator
from contextlib import closing, contextmanager

from psycopg import Error
from psycopg.errors import ForeignKeyViolation

from src.infra.db_handler import DbRow
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_ranges import LabelRanges
from src.modules.tagging.models import (
    BATCH_SCOPES,
    BatchOverlapError,
    LabelBatch,
    LabelBatchFormData,
    TaggingError,
)

logger = logging.getLogger(__name__)

_USED_BATCH = "O lote {} já tem etiquetas usadas em testes e não pode ser {}."
_CHANGED_BATCH = "O lote mudou enquanto a página estava aberta. Confira a lista."


class LabelBatchRegistration:
    """Aplica as regras dos lotes a partir da página de um evento.

    A autorização (modo Administrador ou Desenvolvedor) e a situação do evento
    devem ser conferidas antes. Os métodos recebem o evento lido por
    EventHandler.get_event.

    Args:
        None.

    Returns:
        LabelBatchRegistration: Fluxo de cadastro, sem estado próprio.
    """

    def register(self, data: LabelBatchFormData, event: DbRow) -> None:
        """Valida e grava os lotes do evento ou do grupo dele.

        Cada faixa vira um lote, com o prefixo dela.

        Args:
            data (LabelBatchFormData): Valores recebidos.
            event (DbRow): Evento em que os lotes são cadastrados.

        Returns:
            None.

        Raises:
            TaggingError: Se os dados forem inválidos, uma faixa se sobrepuser à
                de outro lote ou o banco falhar (`unavailable`).
        """
        batches = self._validate(data, event)
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            try:
                handler.insert_batches(batches)
            except BatchOverlapError as error:
                raise TaggingError(str(error)) from error

    def link(self, batch_id: int, event: DbRow) -> LabelBatch:
        """Liga ao evento um lote do grupo que aguardava a sede.

        Args:
            batch_id (int): Lote.
            event (DbRow): Evento da sede.

        Returns:
            LabelBatch: Lote ligado, como estava antes.

        Raises:
            TaggingError: Se o lote não aguardar evento, o evento já tiver os
                mesmos números ou o banco falhar.
        """
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            batch = self._find(handler, batch_id, event)
            if not batch.is_waiting:
                raise TaggingError(f"O lote {batch.title} não aguarda um evento.")
            try:
                linked = handler.link_batch(batch, event["ID_EVENTO"])
            except BatchOverlapError as error:
                raise TaggingError(str(error)) from error
            if not linked:
                raise TaggingError(_CHANGED_BATCH)
        return batch

    def unlink(self, batch_id: int, event: DbRow) -> LabelBatch:
        """Desliga do evento um lote de sede, que volta a aguardar.

        Args:
            batch_id (int): Lote.
            event (DbRow): Evento a que o lote está ligado.

        Returns:
            LabelBatch: Lote desligado, como estava antes.

        Raises:
            TaggingError: Se o lote não for uma sede ligada a este evento, já
                tiver etiquetas usadas ou o banco falhar.
        """
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            batch = self._find(handler, batch_id, event)
            if batch.group_id is None or batch.event_id != event["ID_EVENTO"]:
                raise TaggingError(f"O lote {batch.title} não é de sede deste evento.")
            if batch.used:
                raise TaggingError(_USED_BATCH.format(batch.title, "desligado"))
            if not handler.unlink_batch(batch_id, event["ID_EVENTO"]):
                raise TaggingError(_CHANGED_BATCH)
        return batch

    def delete(self, batch_id: int, event: DbRow) -> LabelBatch:
        """Apaga um lote sem etiquetas usadas.

        Args:
            batch_id (int): Lote.
            event (DbRow): Evento de cuja página partiu a exclusão.

        Returns:
            LabelBatch: Lote apagado.

        Raises:
            TaggingError: Se o lote for de outra sede, já tiver etiquetas usadas
                ou o banco falhar.
        """
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            batch = self._find(handler, batch_id, event)
            if batch.event_id not in (None, event["ID_EVENTO"]):
                raise TaggingError(
                    f"O lote {batch.title} é de outro evento. Exclua-o na página dele."
                )
            try:
                deleted = handler.delete_batch(batch_id, batch.event_id)
            except ForeignKeyViolation as error:
                raise TaggingError(
                    _USED_BATCH.format(batch.title, "excluído")
                ) from error
            if not deleted:
                raise TaggingError(_CHANGED_BATCH)
        return batch

    # --- Validação ---

    def _validate(self, data: LabelBatchFormData, event: DbRow) -> list[LabelBatch]:
        """Confere os campos e monta os lotes.

        Args:
            data (LabelBatchFormData): Valores recebidos.
            event (DbRow): Evento em que os lotes são cadastrados.

        Returns:
            list[LabelBatch]: Um lote pronto para gravar por faixa.

        Raises:
            TaggingError: Se um campo for inválido.
        """
        group_id = event["ID_GRUPO_EVENTO"]
        if data.scope not in BATCH_SCOPES or (
            data.scope == "waiting" and group_id is None
        ):
            raise TaggingError("Informe onde o lote vale.")
        ranges = LabelRanges.parse(
            data.label_codes, data.label_firsts, data.label_lasts
        )
        if not ranges:
            raise TaggingError("Adicione ao menos uma faixa de etiquetas.")
        LabelRanges.check_disjoint(ranges)
        # Num grupo, só o lote de sede se liga a um evento.
        is_linked = group_id is None or data.scope == "event"
        return [
            LabelBatch(
                group_id=group_id,
                event_id=event["ID_EVENTO"] if is_linked else None,
                permission=BATCH_SCOPES[data.scope],
                first=item.first,
                last=item.last,
                code=item.code,
            )
            for item in ranges
        ]

    @staticmethod
    def _find(handler: LabelBatchHandler, batch_id: int, event: DbRow) -> LabelBatch:
        """Localiza o lote entre os que dividem a numeração com o evento.

        Args:
            handler (LabelBatchHandler): Handler aberto.
            batch_id (int): Lote.
            event (DbRow): Evento.

        Returns:
            LabelBatch: Lote encontrado.

        Raises:
            TaggingError: Se o lote não existir ou for de outro dono.
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        batches = handler.list_batches(event["ID_EVENTO"], event["ID_GRUPO_EVENTO"])
        for batch in batches:
            if batch.id == batch_id:
                return batch
        raise TaggingError("O lote não existe mais neste evento.")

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
            logger.exception("Falha ao gravar o lote de etiquetas.")
            raise TaggingError(
                "Não foi possível gravar o lote no banco de dados.", unavailable=True
            ) from error
