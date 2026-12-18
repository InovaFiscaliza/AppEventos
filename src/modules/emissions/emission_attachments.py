"""Anexos da emissão suspeita: a pasta, a tabela e o erro do módulo."""

from src.modules.common.attachment_files import AttachmentFiles
from src.modules.emissions.models import EmissionAttachment, EmissionError


class EmissionAttachments(AttachmentFiles):
    """Aplica as regras comuns dos anexos às fotos, vídeos e documentos da emissão.

    Args:
        store (FileStore | None): Armazenamento; None usa a pasta configurada.

    Returns:
        EmissionAttachments: Regras dos anexos de emissão.
    """

    attachment = EmissionAttachment
    folder = "emissao-suspeita"
    owner = "a emissão"
    error = EmissionError
