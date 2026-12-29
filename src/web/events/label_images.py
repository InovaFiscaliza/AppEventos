"""Arquivos de etiqueta enviados com os formulários."""

from typing import Annotated

from fastapi import Depends, Request
from starlette.datastructures import UploadFile

from src.modules.arts.label_art_adapter import MAX_UPLOAD_BYTES


async def read_label_images(request: Request) -> dict[str, bytes]:
    """Coleta: lê os arquivos enviados com o formulário (dependência de rota).

    O FastAPI já leu o formulário; aqui só se buscam nele os arquivos.

    Args:
        request (Request): Requisição com o formulário.

    Returns:
        dict[str, bytes]: Conteúdo pelo nome do campo. Só os arquivos escolhidos.
    """
    form = await request.form()
    return {
        # Um byte além do limite basta para o arquivo grande ser recusado.
        name: await value.read(MAX_UPLOAD_BYTES + 1)
        for name, value in form.items()
        if isinstance(value, UploadFile) and value.filename
    }


# Arquivos de etiqueta enviados com os formulários, pelo nome do campo.
LabelImages = Annotated[dict[str, bytes], Depends(read_label_images)]
