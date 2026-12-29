"""Valida, registra e atualiza incidentes."""

from collections.abc import Collection, Mapping

from src.infra.db_handler import DbRow
from src.modules.common.entity_registration import EntityRegistration
from src.modules.common.record_registration import RecordRegistration
from src.modules.issues.issue_attachments import IssueAttachments
from src.modules.issues.issue_handler import IssueHandler
from src.modules.issues.models import (
    Issue,
    IssueError,
    IssueFiscal,
    IssueFormData,
)


class IssueRegistration(RecordRegistration):
    """Aplica as regras do incidente e grava pelo IssueHandler.

    A autorização (equipe do evento, coordenador ou admin) é conferida pela
    rota antes de chamar esta classe. A entidade e as emissões de RF são
    opcionais; quando informadas, seguem as regras comuns de
    EntityRegistration e FrequencyRegistration.

    Attributes:
        Os mesmos de RecordRegistration.
    """

    error = IssueError
    handler = IssueHandler
    attachments = IssueAttachments
    missing_message = "O incidente não existe mais."
    failure_message = "Não foi possível gravar o incidente no banco de dados."

    def _validate(
        self,
        data: IssueFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: IssueHandler,
        record_id: int | None,
    ) -> Issue:
        """Confere os campos na ordem da tela e monta o registro.

        Args:
            data (IssueFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (IssueHandler): Handler com a conexão em uso.
            record_id (int | None): Registro em edição, ou None na inclusão.

        Returns:
            Issue: Registro validado, com os filhos.

        Raises:
            IssueError: Na primeira regra violada.
        """
        # TX_OBSERVACAO é TEXT, sem limite de tamanho, mas não aceita vazio.
        notes = data.notes.strip()
        if not notes:
            raise IssueError("Descreva o incidente.")
        place = self._validate_place(data, options, handler, "do incidente")
        fiscal_ids = self._validate_fiscais(data.fiscal_ids, team)
        type_code = self._choice(
            data.type_code,
            self._values(options["types"], "CO_TIPO_INCIDENTE"),
            "Escolha o tipo de incidente.",
        )
        status_code = self._choice(
            data.status_code,
            self._values(options["statuses"], "CO_SITUACAO"),
            "Escolha a situação do incidente.",
        )
        entity, responsibles = EntityRegistration(IssueError).validate_optional(
            data, event_id, options["profiles"], handler
        )
        frequencies = self._validate_frequencies(data, options)
        return Issue(
            event_id=event_id,
            type_code=type_code,
            status_code=status_code,
            notes=notes,
            entity=entity,
            created_at=self._parse_opened_at(data.opened_at),
            responsibles=responsibles,
            frequencies=frequencies,
            id=record_id,
            fiscais=tuple(IssueFiscal(fiscal) for fiscal in fiscal_ids),
            **place,
        )
