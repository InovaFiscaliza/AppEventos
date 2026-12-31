"""Anexos do ticket: a pasta, a tabela e o erro do módulo."""

from src.modules.common.attachment_files import AttachmentFiles
from src.modules.tickets.models import TicketAttachment, TicketError


class TicketAttachments(AttachmentFiles):
    """Aplica as regras comuns dos anexos às evidências do tratamento.

    Args:
        store (FileStore | None): Armazenamento; None usa a pasta configurada.

    Returns:
        TicketAttachments: Regras dos anexos de ticket.
    """

    attachment = TicketAttachment
    folder = "ticket"
    owner = "o ticket"
    error = TicketError
