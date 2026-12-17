"""Documentos e evidências enviados com o formulário de teste e etiquetagem."""

from typing import Annotated

from fastapi import Depends, Request
from starlette.datastructures import UploadFile

from src.modules.tagging.models import MAX_ATTACHMENT_BYTES, AttachmentUpload

# Nome do campo de arquivos no formulário.
FIELD = "attachments"


async def read_attachment_uploads(request: Request) -> list[AttachmentUpload]:
    """Coleta: lê os arquivos escolhidos no campo de anexos (dependência de rota).

    O FastAPI já leu o formulário; aqui só se buscam nele os arquivos. Um
    formulário sem arquivos (ou não multipart) devolve a lista vazia.

    Args:
        request (Request): Requisição com o formulário.

    Returns:
        list[AttachmentUpload]: Arquivos na ordem do envio.
    """
    form = await request.form()
    return [
        # Um byte além do limite basta para o arquivo grande ser recusado.
        AttachmentUpload(value.filename, await value.read(MAX_ATTACHMENT_BYTES + 1))
        for value in form.getlist(FIELD)
        if isinstance(value, UploadFile) and value.filename
    ]


# Parâmetro de rota com os arquivos de anexo do formulário.
AttachmentUploads = Annotated[list[AttachmentUpload], Depends(read_attachment_uploads)]
