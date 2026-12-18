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
    """Aplica as regras dos lotes a partir da página de um evento ou de um grupo.

    A autorização (modo Administrador ou Desenvolvedor) e a situação do evento
    devem ser conferidas antes. Ligar e desligar recebem o evento lido por
    EventHandler.get_event; cadastrar e excluir recebem o evento e o grupo da
    página, com o evento None na página do grupo.

    Args:
        None.

    Returns:
        LabelBatchRegistration: Fluxo de cadastro, sem estado próprio.
    """

    def register(
        self, data: LabelBatchFormData, event_id: int | None, group_id: int | None
    ) -> None:
        """Valida e grava os lotes do evento ou do grupo.

        Cada faixa vira um lote, com o prefixo dela.

        Args:
            data (LabelBatchFormData): Valores recebidos.
            event_id (int | None): Evento da página; None na página do grupo.
            group_id (int | None): Grupo do evento, ou o grupo da página.

        Returns:
            None.

        Raises:
            TaggingError: Se os dados forem inválidos, uma faixa se sobrepuser à
                de outro lote ou o banco falhar (`unavailable`).
        """
        batches = self.validate(data, event_id, group_id)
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
            batch = self._find(
                handler, batch_id, event["ID_EVENTO"], event["ID_GRUPO_EVENTO"]
            )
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
            batch = self._find(
                handler, batch_id, event["ID_EVENTO"], event["ID_GRUPO_EVENTO"]
            )
            if batch.event_group_id is None or batch.event_id != event["ID_EVENTO"]:
                raise TaggingError(f"O lote {batch.title} não é de sede deste evento.")
            if batch.used:
                raise TaggingError(_USED_BATCH.format(batch.title, "desligado"))
            if not handler.unlink_batch(batch_id, event["ID_EVENTO"]):
                raise TaggingError(_CHANGED_BATCH)
        return batch

    def delete_model(
        self, batch_id: int, event_id: int | None, group_id: int | None
    ) -> list[LabelBatch]:
        """Apaga um modelo de etiqueta: a arte e todas as faixas dele.

        O modelo são os lotes com o mesmo dono, permissão e prefixo, que
        dividem a arte.

        Args:
            batch_id (int): Um dos lotes do modelo.
            event_id (int | None): Evento da página; None na página do grupo.
            group_id (int | None): Grupo do evento, ou o grupo da página.

        Returns:
            list[LabelBatch]: Lotes apagados, o pedido primeiro.

        Raises:
            TaggingError: Se o lote for de outra sede, alguma faixa já tiver
                etiquetas usadas ou o banco falhar.
        """
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            batch = self._find(handler, batch_id, event_id, group_id)
            if event_id is not None and batch.event_id not in (None, event_id):
                raise TaggingError(
                    f"O lote {batch.title} é de outro evento. Exclua-o na página dele."
                )
            batches = [
                batch,
                *(
                    item
                    for item in handler.list_batches(event_id, group_id)
                    if item.id != batch.id and item.model() == batch.model()
                ),
            ]
            self._delete(handler, batches)
        return batches

    def delete_all(self, event_id: int | None, group_id: int | None) -> int:
        """Apaga todas as etiquetas da página: artes e faixas.

        Na página do evento, só as dele; na do grupo, as de todas as sedes.

        Args:
            event_id (int | None): Evento da página; None na página do grupo.
            group_id (int | None): Grupo do evento, ou o grupo da página.

        Returns:
            int: Quantidade de lotes apagados.

        Raises:
            TaggingError: Se não houver lotes, algum já tiver etiquetas usadas
                ou o banco falhar.
        """
        with self._translate_db_error(), closing(LabelBatchHandler()) as handler:
            batches = [
                batch
                for batch in handler.list_batches(event_id, group_id)
                if event_id is None or batch.event_id == event_id
            ]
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

    # --- Validação ---

    def validate(
        self, data: LabelBatchFormData, event_id: int | None, group_id: int | None
    ) -> list[LabelBatch]:
        """Confere os campos e monta os lotes.

        Args:
            data (LabelBatchFormData): Valores recebidos.
            event_id (int | None): Evento da página; None na página do grupo.
            group_id (int | None): Grupo do evento, ou o grupo da página.

        Returns:
            list[LabelBatch]: Um lote pronto para gravar por faixa.

        Raises:
            TaggingError: Se um campo for inválido.
        """
        # "Só neste evento" pede um evento; "outra sede", um grupo.
        if (
            data.scope not in BATCH_SCOPES
            or (data.scope == "waiting" and group_id is None)
            or (data.scope == "event" and event_id is None)
        ):
            raise TaggingError("Informe onde o lote vale.")
        ranges = LabelRanges.parse(
            data.label_acronyms, data.label_initial_numbers, data.label_final_numbers
        )
        if not ranges:
            raise TaggingError("Adicione ao menos uma faixa de etiquetas.")
        LabelRanges.check_disjoint(ranges)
        # Num grupo, só o lote de sede se liga a um evento.
        is_linked = group_id is None or data.scope == "event"
        return [
            LabelBatch(
                event_group_id=group_id,
                event_id=event_id if is_linked else None,
                permission_code=BATCH_SCOPES[data.scope],
                initial_number=item.first,
                final_number=item.last,
                acronym=item.code,
            )
            for item in ranges
        ]

    @staticmethod
    def _find(
        handler: LabelBatchHandler,
        batch_id: int,
        event_id: int | None,
        group_id: int | None,
    ) -> LabelBatch:
        """Localiza o lote entre os que dividem a numeração com o evento ou grupo.

        Args:
            handler (LabelBatchHandler): Handler aberto.
            batch_id (int): Lote.
            event_id (int | None): Evento; None na página do grupo.
            group_id (int | None): Grupo do evento, ou o grupo da página.

        Returns:
            LabelBatch: Lote encontrado.

        Raises:
            TaggingError: Se o lote não existir ou for de outro dono.
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        batches = handler.list_batches(event_id, group_id)
        for batch in batches:
            if batch.id == batch_id:
                return batch
        raise TaggingError("O lote não existe mais.")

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
