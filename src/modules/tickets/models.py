"""Formulários, anexos e erro dos tickets.

As demais tabelas (Ticket, TicketFiscal, TicketEmission, TicketIssue e
TicketOperation) ficam em src.modules.common.models: a emissão e o incidente
também as gravam.
"""

from dataclasses import dataclass
from typing import ClassVar

from pydantic import BaseModel, Field

from src.modules.common.models import Attachment, RegistrationError


class TicketFormData(BaseModel):
    """Agrupa os valores recebidos do formulário de ticket.

    Args:
        priority_code (str): Prioridade (CO_PRIORIDADE).
        notes (str): Descrição do problema (TX_OBSERVACAO).
        fiscal_ids (list[str]): IDs dos fiscais designados.
        emission_ids (list[str]): IDs das emissões suspeitas vinculadas.
        issue_ids (list[str]): IDs dos incidentes vinculados.

    Returns:
        TicketFormData: Valores ainda sujeitos às regras de validação.
    """

    priority_code: str = ""
    notes: str = ""
    fiscal_ids: list[str] = Field(default_factory=list)
    emission_ids: list[str] = Field(default_factory=list)
    issue_ids: list[str] = Field(default_factory=list)


class TicketTreatmentData(BaseModel):
    """Agrupa os valores recebidos do formulário de tratamento do ticket.

    Args:
        action (str): O que a pessoa quer fazer, chave de TICKET_ACTIONS.
        content (str): Comentário, providência ou motivo (TX_CONTEUDO).
        removed_attachment_ids (list[str]): Anexos gravados marcados para
            exclusão.

    Returns:
        TicketTreatmentData: Valores ainda sujeitos às regras de validação.
    """

    action: str = ""
    content: str = ""
    removed_attachment_ids: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class TicketAttachment(Attachment):
    """Uma foto, vídeo ou documento do tratamento (TB_TICKET_ANEXO).

    As colunas são as de Attachment, com o ticket como pai. A operação do
    histórico com que o arquivo foi enviado entra na gravação (TicketHandler).

    Args:
        Os mesmos de Attachment.

    Returns:
        TicketAttachment: Anexo já gravado em disco.
    """

    TABLE: ClassVar[str] = "TB_TICKET_ANEXO"
    ID_COLUMN: ClassVar[str] = "ID_TICKET_ANEXO"
    PARENT_TABLE: ClassVar[str] = "TB_TICKET"
    PARENT_COLUMN: ClassVar[str] = "ID_TICKET"


# Falha do banco ao abrir, editar ou tratar um ticket.
TICKET_FAILURE = "Não foi possível gravar o ticket no banco de dados."


class TicketError(RegistrationError):
    """Indica por que o ticket não foi gravado ou não mudou de situação.

    Args:
        message (str): Motivo da falha, exibido ao usuário.
        unavailable (bool): True quando o banco falhou e False quando o
            usuário pode corrigir os dados.

    Returns:
        TicketError: Erro para reapresentar na tela.
    """
