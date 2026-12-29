"""Valida e cadastra grupos de eventos."""

import logging
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace

from psycopg import Error
from psycopg.errors import UniqueViolation

from src.modules.events.event_handler import EventHandler
from src.modules.events.models import (
    MAX_GROUP_NAME_LENGTH,
    EventError,
    EventGroup,
    EventGroupEditData,
    EventGroupFormData,
)
from src.modules.tagging.label_batch_builder import LabelBatchBuilder
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_ranges import LabelRanges
from src.modules.tagging.models import (
    SINGLE_PLACE,
    BatchOverlapError,
    LabelBatch,
    LabelBatchChanges,
    TaggingError,
)

logger = logging.getLogger(__name__)
_CHANGED_GROUP = "O grupo mudou enquanto a página estava aberta. Abra-o de novo."
# Onde valem as etiquetas de um grupo: em todos os eventos, em nenhum ou na sede
# do prefixo, que pode aguardar o cadastro do evento dela.
_SCOPES = ("all", "waiting", "forbidden")


class EventGroupRegistration:
    """Aplica as regras de cadastro de um grupo de eventos e o grava.

    Args:
        None.

    Returns:
        EventGroupRegistration: Fluxo de cadastro, sem estado próprio.
    """

    def register(
        self, data: EventGroupFormData, images: Mapping[str, bytes]
    ) -> EventGroup:
        """Cadastra um grupo de eventos com nome inédito.

        Maiúsculas e minúsculas não diferenciam dois nomes. A autorização (modo
        Administrador ou Desenvolvedor) deve ser conferida antes.

        Args:
            data (EventGroupFormData): Valores recebidos do formulário.
            images (Mapping[str, bytes]): Arquivos das etiquetas, pelo campo.

        Returns:
            EventGroup: Grupo gravado.

        Raises:
            EventError: Se um campo for inválido ou o nome já existir,
                ou se o banco falhar (`unavailable`).
        """
        name = self._validate_name(data.name)
        has_labeling_test = self._validate_labeling_test(data.has_labeling_test)
        try:
            batches = (
                LabelBatchBuilder.build_with_art(data, images, None, _SCOPES)
                if has_labeling_test
                else []
            )
        except TaggingError as error:
            raise EventError(str(error)) from error
        try:
            with closing(EventHandler()) as handler:
                existing = handler.find_event_group(name)
                if existing is None:
                    return handler.insert_event_group(
                        EventGroup(None, name, has_labeling_test), batches
                    )
        except BatchOverlapError as error:
            # Duas faixas locais da mesma sede com números em comum.
            raise EventError(str(error)) from error
        except UniqueViolation as error:
            # Dois cadastros simultâneos do mesmo nome passam pela busca prévia.
            raise EventError(self._describe_duplicate(name)) from error
        except Error as error:
            logger.exception("Falha ao cadastrar o grupo de eventos.")
            raise EventError(
                "Não foi possível gravar o grupo no banco de dados.", unavailable=True
            ) from error
        raise EventError(self._describe_duplicate(existing.name))

    def update(self, group_id: int, data: EventGroupEditData) -> EventGroup:
        """Grava a edição do grupo: nome, teste, faixas e lotes novos.

        Tudo é gravado junto, ou nada. A arte é mudada na página dela. A
        autorização (modo Administrador ou Desenvolvedor) deve ser conferida
        antes.

        Args:
            group_id (int): ID_GRUPO_EVENTO.
            data (EventGroupEditData): Valores recebidos do formulário.

        Returns:
            EventGroup: Grupo gravado.

        Raises:
            EventError: Se um campo for inválido, o nome for de outro
                grupo, o teste for retirado com eventos que o têm, uma faixa se sobrepuser a outra ou deixar de fora
                etiquetas usadas, o grupo ou um lote tiver mudado, ou se o
                banco falhar (`unavailable`).
        """
        group = EventGroup(
            group_id,
            self._validate_name(data.name),
            self._validate_labeling_test(data.has_labeling_test),
        )
        try:
            with (
                closing(EventHandler()) as handler,
                closing(LabelBatchHandler()) as batch_handler,
            ):
                existing = handler.find_event_group(group.name)
                # O mesmo grupo pode só trocar maiúsculas e minúsculas.
                if existing is not None and existing.id != group_id:
                    raise EventError(self._describe_duplicate(existing.name))
                if not group.has_labeling_test and (
                    tested := handler.list_tested_events(group_id)
                ):
                    raise EventError(
                        "O grupo não pode ficar sem teste de etiquetagem enquanto "
                        f"houver evento dele com teste: {', '.join(tested)}."
                    )
                changes = self._validate_batch_changes(
                    group_id,
                    data,
                    batch_handler.list_batches(None, group_id),
                    handler.list_group_event_ids(group_id),
                )
                if not handler.update_event_group(group, changes):
                    raise EventError(_CHANGED_GROUP)
        except (TaggingError, BatchOverlapError) as error:
            raise EventError(str(error)) from error
        except UniqueViolation as error:
            raise EventError(self._describe_duplicate(group.name)) from error
        except Error as error:
            logger.exception("Falha ao atualizar o grupo de eventos.")
            raise EventError(
                "Não foi possível gravar o grupo no banco de dados.", unavailable=True
            ) from error
        return group

    @staticmethod
    def _validate_batch_changes(
        group_id: int,
        data: EventGroupEditData,
        current: list[LabelBatch],
        event_ids: set[int],
    ) -> LabelBatchChanges:
        """Compara as faixas enviadas com as gravadas e monta as mudanças.

        Args:
            group_id (int): ID_GRUPO_EVENTO.
            data (EventGroupEditData): Valores recebidos do formulário.
            current (list[LabelBatch]): Lotes do grupo, lidos agora.
            event_ids (set[int]): Eventos ativos do grupo.

        Returns:
            LabelBatchChanges: Só os lotes que mudaram, os excluídos e os novos.

        Raises:
            TaggingError: Se uma faixa ou um evento for inválido, ou um lote
                não existir mais.
        """
        if (
            not len(data.batch_ids)
            == len(data.batch_acronyms)
            == len(data.batch_event_ids)
        ):
            raise TaggingError("As faixas de etiquetas chegaram incompletas.")
        ranges = LabelRanges.parse(
            data.batch_acronyms, data.batch_initial_numbers, data.batch_final_numbers
        )
        saved = {batch.id: batch for batch in current}
        try:
            ids = [int(text) for text in data.batch_ids]
            deleted = {int(text) for text in data.deleted_batch_ids}
        except ValueError as error:
            raise TaggingError(_CHANGED_GROUP) from error
        if not set(ids) <= set(saved) or not deleted <= set(ids):
            raise TaggingError(_CHANGED_GROUP)
        updated = []
        for batch_id, item, event in zip(
            ids, ranges, data.batch_event_ids, strict=True
        ):
            batch = saved[batch_id]
            if batch_id in deleted:
                continue
            event_id = batch.event_id
            # Só o lote de sede muda de evento: os outros valem em todo o grupo.
            if batch.permission_code == SINGLE_PLACE:
                event_id = int(event) if event.isdigit() else None
                if event_id is not None and event_id not in event_ids | {
                    batch.event_id
                }:
                    raise TaggingError(
                        f"Escolha um evento ativo do grupo para o lote {batch.title}."
                    )
            changed = replace(
                batch,
                acronym=item.code,
                initial_number=item.first,
                final_number=item.last,
                event_id=event_id,
            )
            if changed != batch:
                updated.append(changed)
        added = EventGroupRegistration._validate_new_batches(group_id, data, event_ids)
        return LabelBatchChanges(updated, sorted(deleted), added)

    @staticmethod
    def _validate_new_batches(
        group_id: int, data: EventGroupEditData, event_ids: set[int]
    ) -> list[LabelBatch]:
        """Monta os lotes das faixas novas; as de um local valem num evento do grupo.

        A faixa de um local sem evento fica aguardando o cadastro dele. A
        sobreposição com os outros lotes do grupo é conferida na gravação.

        Args:
            group_id (int): ID_GRUPO_EVENTO.
            data (EventGroupEditData): Valores recebidos do formulário.
            event_ids (set[int]): Eventos ativos do grupo.

        Returns:
            list[LabelBatch]: Um lote por faixa. Vazia sem faixas novas.

        Raises:
            TaggingError: Se um campo for inválido ou o evento não for do grupo.
        """
        batches = LabelBatchBuilder.build(data, group_id, _SCOPES)
        if len(data.label_event_ids) != len(batches):
            raise TaggingError("As faixas de etiquetas chegaram incompletas.")
        added = []
        for batch, event in zip(batches, data.label_event_ids, strict=True):
            if event and batch.is_waiting:
                event_id = int(event) if event.isdigit() else None
                if event_id not in event_ids:
                    raise TaggingError(
                        f"Escolha um evento ativo do grupo para a faixa {batch.title}."
                    )
                batch = replace(batch, event_id=event_id)
            added.append(batch)
        return added

    @staticmethod
    def _validate_labeling_test(flag: str) -> bool:
        """Valida o indicador de teste de etiquetagem.

        Args:
            flag (str): "1" para Sim e "0" para Não.

        Returns:
            bool: True se o grupo tem teste de etiquetagem.

        Raises:
            EventError: Se o valor não for "0" nem "1".
        """
        if flag not in ("0", "1"):
            raise EventError("Informe se o grupo possui teste de etiquetagem.")
        return flag == "1"

    @staticmethod
    def _validate_name(name: str) -> str:
        """Valida o nome do grupo.

        Args:
            name (str): Nome enviado pelo formulário.

        Returns:
            str: Nome sem espaços nas extremidades nem repetidos no meio.

        Raises:
            EventError: Se o nome estiver vazio ou for longo demais.
        """
        name = " ".join(name.split())
        if not name:
            raise EventError("Informe o nome do grupo.")
        if len(name) > MAX_GROUP_NAME_LENGTH:
            raise EventError(
                f"O nome do grupo deve ter até {MAX_GROUP_NAME_LENGTH} caracteres."
            )
        return name

    @staticmethod
    def _describe_duplicate(name: str) -> str:
        """Descreve a recusa de um nome já cadastrado.

        Args:
            name (str): Nome do grupo existente.

        Returns:
            str: Mensagem exibida no formulário.
        """
        return f'Já existe o grupo "{name}".'
