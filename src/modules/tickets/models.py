"""Formulário e erro dos tickets.

As tabelas (Ticket, TicketFiscal, TicketEmission, TicketIssue e
TicketOperation) ficam em src.modules.common.models: a emissão e o incidente
também as gravam.
"""

from pydantic import BaseModel, Field

from src.modules.common.models import RegistrationError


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
