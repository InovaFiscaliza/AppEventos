"""Anexos do incidente: a pasta, a tabela e o erro do módulo."""

from src.modules.common.attachment_files import AttachmentFiles
from src.modules.issues.models import IssueAttachment, IssueError


class IssueAttachments(AttachmentFiles):
    """Aplica as regras comuns dos anexos às fotos, vídeos e documentos do incidente.

    Args:
        store (FileStore | None): Armazenamento; None usa a pasta configurada.

    Returns:
        IssueAttachments: Regras dos anexos de incidente.
    """

    attachment = IssueAttachment
    folder = "incidente"
    owner = "o incidente"
    error = IssueError
