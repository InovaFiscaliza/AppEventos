"""Valida, registra e atualiza incidentes."""

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import replace
from typing import cast

from psycopg import Error
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from src.infra.db_handler import DbRow
from src.modules.common.entity_registration import EntityRegistration
from src.modules.common.frequency_registration import FrequencyRegistration
from src.modules.common.models import AttachmentUpload
from src.modules.common.registration import Registration
from src.modules.issues.issue_attachments import IssueAttachments
from src.modules.issues.issue_handler import IssueHandler
from src.modules.issues.models import (
    MAX_LOCATION_LENGTH,
    Issue,
    IssueError,
    IssueFiscal,
    IssueFormData,
)


class IssueRegistration(Registration):
    """Aplica as regras do incidente e grava pelo IssueHandler.

    A autorização (equipe do evento, coordenador ou admin) é conferida pela
    rota antes de chamar esta classe. A entidade e as emissões de RF são
    opcionais; quando informadas, seguem as regras comuns de
    EntityRegistration e FrequencyRegistration.

    Args:
        None.

    Returns:
        IssueRegistration: Fluxo de cadastro e edição, sem estado próprio.
    """

    error = IssueError

    def register(
        self,
        data: IssueFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
        *,
        author_id: int,
    ) -> int:
        """Valida e grava um incidente novo, que já abre um ticket para tratá-lo.

        Os anexos são gravados na pasta antes do banco; se o banco falhar, os
        arquivos são apagados.

        Args:
            data (IssueFormData): Valores recebidos do formulário.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário, lidas
                pelo IssueHandler.
            uploads (Sequence[AttachmentUpload]): Fotos, vídeos e documentos.
            author_id (int): Fiscal que cadastra.

        Returns:
            int: ID_INCIDENTE gravado.

        Raises:
            IssueError: Se os dados forem inválidos ou o banco falhar.
        """
        attachments = IssueAttachments()
        with self._translate_db_error(), closing(IssueHandler()) as handler:
            issue = self._validate(data, event_id, team, options, handler)
            files = attachments.validate(uploads, kept=0)
            stored = attachments.store_files(files)
            try:
                return handler.insert_issue(
                    replace(issue, attachments=tuple(stored)), author_id
                )
            except BaseException:
                attachments.discard(stored)
                raise

    def update(
        self,
        issue_id: int,
        data: IssueFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
    ) -> None:
        """Valida e atualiza um incidente, substituindo as tabelas filhas.

        Os anexos gravados ficam, exceto os marcados para exclusão, cujos
        arquivos só são apagados depois que o banco confirma; os novos se somam.

        Args:
            issue_id (int): ID_INCIDENTE.
            data (IssueFormData): Valores recebidos do formulário.
            event_id (int): Evento do incidente.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário.
            uploads (Sequence[AttachmentUpload]): Anexos novos.

        Returns:
            None.

        Raises:
            IssueError: Se os dados forem inválidos, o incidente não existir
                mais ou o banco falhar.
        """
        attachments = IssueAttachments()
        with self._translate_db_error(), closing(IssueHandler()) as handler:
            issue = self._validate(data, event_id, team, options, handler)
            saved = {
                cast(int, row["ID_INCIDENTE_ANEXO"]): cast(
                    str, row["TX_REFERENCIA_ARQUIVO"]
                )
                for row in handler.list_attachments(issue_id)
            }
            removed = attachments.parse_removed(data.removed_attachment_ids, saved)
            files = attachments.validate(uploads, kept=len(saved) - len(removed))
            stored = attachments.store_files(files)
            try:
                found = handler.update_issue(
                    replace(issue, id=issue_id, attachments=tuple(stored)), removed
                )
            except BaseException:
                attachments.discard(stored)
                raise
        if not found:
            attachments.discard(stored)
            raise IssueError("O incidente não existe mais.")
        attachments.discard(saved[item] for item in removed)

    # --- Validação ---

    def _validate(
        self,
        data: IssueFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: IssueHandler,
    ) -> Issue:
        """Confere todos os campos e monta o incidente a gravar, com os filhos.

        A ordem das conferências segue a da tela: identificação, local,
        fiscais, detalhes, entidade e frequências.

        Args:
            data (IssueFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (IssueHandler): Handler para conferir o município, as
                entidades e os responsáveis.

        Returns:
            Issue: Incidente validado, ainda sem os anexos.

        Raises:
            IssueError: Na primeira regra violada.
        """
        # TX_OBSERVACAO é TEXT, sem limite de tamanho, mas não aceita vazio.
        notes = data.notes.strip()
        if not notes:
            raise IssueError("Descreva o incidente.")
        municipality_code = self._validate_municipality(
            data.municipality_ibge_code,
            options["municipalities"],
            handler,
            "Escolha o município do incidente.",
        )
        location = self._required(
            data.location,
            "Informe o local ou a referência do incidente.",
            MAX_LOCATION_LENGTH,
        )
        latitude = self._parse_coordinate(data.latitude, 90)
        longitude = self._parse_coordinate(data.longitude, 180)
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
        frequencies = FrequencyRegistration(IssueError).validate(
            data.frequencies_mhz,
            data.bandwidths_khz,
            data.application_type_ids,
            options["application_types"],
        )
        return Issue(
            event_id=event_id,
            type_code=type_code,
            status_code=status_code,
            municipality_ibge_code=municipality_code,
            location=location,
            latitude=latitude,
            longitude=longitude,
            notes=notes,
            entity=entity,
            created_at=self._parse_opened_at(data.opened_at),
            responsibles=responsibles,
            frequencies=frequencies,
            fiscais=tuple(IssueFiscal(fiscal) for fiscal in fiscal_ids),
        )

    @staticmethod
    @contextmanager
    def _translate_db_error() -> Iterator[None]:
        """Traduz falhas do banco em mensagens para o formulário.

        Args:
            None.

        Returns:
            Iterator[None]: Contexto da operação.

        Raises:
            IssueError: Se o banco rejeitar a gravação.
        """
        try:
            yield
        except UniqueViolation as error:
            raise IssueError(
                "Um documento acabou de ser gravado em outro cadastro. "
                "Confira os dados e tente novamente."
            ) from error
        except ForeignKeyViolation as error:
            raise IssueError(
                "Um dos valores escolhidos não existe mais. "
                "Recarregue a página e tente novamente."
            ) from error
        except Error as error:
            raise IssueError(
                "Não foi possível gravar o incidente no banco de dados.",
                unavailable=True,
            ) from error
