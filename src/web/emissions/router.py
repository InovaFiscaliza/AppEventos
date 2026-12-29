"""Rotas da emissão suspeita: cadastro, consulta e anexos."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from src.modules.emissions.models import EmissionFormData
from src.modules.session.user_session import UserSession
from src.web.common.attachment_uploads import AttachmentUploads
from src.web.common.parameters import OptionalQueryId, PathId
from src.web.emissions.emission_pages import EmissionPages

router = APIRouter(dependencies=[Depends(UserSession().sync)])
pages = EmissionPages()


@router.get(
    "/cadastro/emissao-suspeita",
    response_class=HTMLResponse,
    name="registration_suspicious_emission",
)
def show_emission_form(
    request: Request, entity_id: OptionalQueryId = None
) -> HTMLResponse:
    """Mostra o formulário da emissão no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        entity_id (int | None): Entidade já preenchida, se houver.

    Returns:
        HTMLResponse: Menu de cadastro com o formulário ou a escolha do evento.
    """
    return pages.show_form(request, entity_id)


@router.post(
    "/cadastro/emissao-suspeita", response_model=None, name="save_suspicious_emission"
)
def save_emission(
    request: Request,
    data: Annotated[EmissionFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava a emissão no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (EmissionFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Arquivos escolhidos.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro ou um novo.
    """
    return pages.save(request, data, uploads)


@router.get(
    "/consulta/emissao-suspeita",
    response_class=HTMLResponse,
    name="query_suspicious_emission",
)
def show_emission_query(request: Request) -> HTMLResponse:
    """Lista os registros do evento de trabalho; aberta a qualquer usuário.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista ou escolha do evento.
    """
    return pages.show_query(request)


@router.get(
    "/consulta/emissao-suspeita/{emission_id}",
    response_class=HTMLResponse,
    name="query_suspicious_emission_detail",
)
def show_emission(
    request: Request, emission_id: PathId, edit: bool = False
) -> HTMLResponse:
    """Mostra a emissão, em leitura ou em edição, que é só da equipe do evento.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        emission_id (int): Registro do evento de trabalho.
        edit (bool): Abre em edição; ignorado para quem só consulta.

    Returns:
        HTMLResponse: Detalhe ou escolha do evento.
    """
    return pages.show_record(request, emission_id, edit)


@router.post(
    "/consulta/emissao-suspeita/{emission_id}",
    response_model=None,
    name="save_query_suspicious_emission",
)
def save_emission_changes(
    request: Request,
    emission_id: PathId,
    data: Annotated[EmissionFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava a edição da emissão; só para a equipe do evento.

    Args:
        request (Request): Requisição com a sessão fiscal.
        emission_id (int): Registro do evento de trabalho.
        data (EmissionFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Arquivos novos.

    Returns:
        HTMLResponse | RedirectResponse: Edição com o erro ou o registro em leitura.
    """
    return pages.save_changes(request, emission_id, data, uploads)


@router.get(
    "/consulta/emissao-suspeita/{emission_id}/anexos/{attachment_id}",
    response_class=FileResponse,
    name="query_suspicious_emission_attachment",
)
def show_emission_attachment(
    request: Request, emission_id: PathId, attachment_id: PathId
) -> FileResponse:
    """Abre ou baixa um anexo da emissão.

    Args:
        request (Request): Requisição com a sessão fiscal.
        emission_id (int): Registro do evento de trabalho.
        attachment_id (int): Anexo do registro.

    Returns:
        FileResponse: Arquivo do anexo.
    """
    return pages.show_attachment(request, emission_id, attachment_id)


@router.get(
    "/consulta/emissao-suspeita/{emission_id}/anexos/{attachment_id}/miniatura",
    response_class=FileResponse,
    name="query_suspicious_emission_attachment_thumbnail",
)
def show_emission_attachment_thumbnail(
    request: Request, emission_id: PathId, attachment_id: PathId
) -> FileResponse:
    """Mostra a miniatura de uma imagem anexada.

    Args:
        request (Request): Requisição com a sessão fiscal.
        emission_id (int): Registro do evento de trabalho.
        attachment_id (int): Anexo do registro.

    Returns:
        FileResponse: Imagem reduzida.
    """
    return pages.show_attachment(request, emission_id, attachment_id, thumbnail=True)
