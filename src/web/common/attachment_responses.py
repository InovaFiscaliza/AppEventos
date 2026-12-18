"""Respostas com o arquivo de um anexo ou a miniatura dele.

As rotas de cada módulo conferem o acesso (o anexo é de um registro do evento
de trabalho) e chamam estas funções com a linha lida pelo handler.
"""

import logging

from fastapi import HTTPException
from fastapi.responses import FileResponse

from src.infra.db_handler import DbRow
from src.modules.common.attachment_files import INLINE_TYPES, AttachmentFiles

logger = logging.getLogger(__name__)


def attachment_response(row: DbRow, files: AttachmentFiles) -> FileResponse:
    """Entrega o arquivo de um anexo com o nome e o tipo gravados.

    PDF e imagens abrem no navegador; os demais tipos são baixados.

    Args:
        row (DbRow): Anexo com `TX_REFERENCIA_ARQUIVO`, `DE_TIPO_CONTEUDO` e
            `NO_ARQUIVO`.
        files (AttachmentFiles): Regras dos anexos do módulo.

    Returns:
        FileResponse: Conteúdo do arquivo.

    Raises:
        HTTPException: Com status 404 se o arquivo faltar na pasta.
    """
    path = files.find_file(str(row["TX_REFERENCIA_ARQUIVO"]))
    if path is None:
        logger.error(
            "Arquivo do anexo %s não encontrado.", row["TX_REFERENCIA_ARQUIVO"]
        )
        raise HTTPException(404, "O arquivo deste anexo não foi encontrado.")
    content_type = str(row["DE_TIPO_CONTEUDO"] or "application/octet-stream")
    return FileResponse(
        path,
        media_type=content_type,
        filename=str(row["NO_ARQUIVO"]),
        content_disposition_type="inline"
        if content_type in INLINE_TYPES
        else "attachment",
        # O tipo gravado vale: o navegador não tenta adivinhar outro.
        headers={"X-Content-Type-Options": "nosniff"},
    )


def thumbnail_response(row: DbRow, files: AttachmentFiles) -> FileResponse:
    """Entrega a miniatura JPEG de um anexo de imagem.

    O anexo não muda depois de gravado (só é excluído), então o navegador
    guarda a miniatura por uma semana, só para o próprio usuário.

    Args:
        row (DbRow): Anexo com `TX_REFERENCIA_ARQUIVO`.
        files (AttachmentFiles): Regras dos anexos do módulo.

    Returns:
        FileResponse: Miniatura em JPEG.

    Raises:
        HTTPException: Com status 404 se o anexo não for uma imagem com
            miniatura ou a imagem não puder ser lida.
    """
    path = files.find_thumbnail(str(row["TX_REFERENCIA_ARQUIVO"]))
    if path is None:
        raise HTTPException(404, "Este anexo não tem miniatura.")
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=604800",
            "X-Content-Type-Options": "nosniff",
        },
    )
