"""Anexos do teste e etiquetagem: a pasta, a tabela e o erro do módulo."""

from src.modules.common.attachment_files import AttachmentFiles
from src.modules.tagging.models import TaggingAttachment, TaggingError


class TaggingAttachments(AttachmentFiles):
    """Aplica as regras comuns dos anexos aos documentos e evidências do teste.

    Args:
        store (FileStore | None): Armazenamento; None usa a pasta configurada.

    Returns:
        TaggingAttachments: Regras dos anexos de teste.
    """

    attachment = TaggingAttachment
    folder = "teste-etiquetagem"
    owner = "o teste"
    error = TaggingError
