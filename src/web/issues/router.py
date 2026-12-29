"""Rotas do incidente: cadastro, consulta e anexos."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from src.modules.issues.models import IssueFormData
from src.modules.session.user_session import UserSession
from src.web.common.attachment_uploads import AttachmentUploads
from src.web.common.parameters import PathId
from src.web.issues.issue_pages import IssuePages

router = APIRouter(dependencies=[Depends(UserSession().sync)])
pages = IssuePages()


@router.get(
    "/cadastro/incidente", response_class=HTMLResponse, name="registration_issue"
)
def show_issue_form(request: Request) -> HTMLResponse:
    """Mostra o formulário do incidente no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro com o formulário ou a escolha do evento.
    """
    return pages.show_form(request)


@router.post("/cadastro/incidente", response_model=None, name="save_issue")
def save_issue(
    request: Request, data: Annotated[IssueFormData, Form()], uploads: AttachmentUploads
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o incidente no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (IssueFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Arquivos escolhidos.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro ou um novo.
    """
    return pages.save(request, data, uploads)


@router.get("/consulta/incidente", response_class=HTMLResponse, name="query_issue")
def show_issue_query(request: Request) -> HTMLResponse:
    """Lista os registros do evento de trabalho; aberta a qualquer usuário.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista ou escolha do evento.
    """
    return pages.show_query(request)


@router.get(
    "/consulta/incidente/{issue_id}",
    response_class=HTMLResponse,
    name="query_issue_detail",
)
def show_issue(request: Request, issue_id: PathId, edit: bool = False) -> HTMLResponse:
    """Mostra o incidente, em leitura ou em edição, que é só da equipe do evento.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        issue_id (int): Registro do evento de trabalho.
        edit (bool): Abre em edição; ignorado para quem só consulta.

    Returns:
        HTMLResponse: Detalhe ou escolha do evento.
    """
    return pages.show_record(request, issue_id, edit)


@router.post(
    "/consulta/incidente/{issue_id}",
    response_model=None,
    name="save_query_issue",
)
def save_issue_changes(
    request: Request,
    issue_id: PathId,
    data: Annotated[IssueFormData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava a edição do incidente; só para a equipe do evento.

    Args:
        request (Request): Requisição com a sessão fiscal.
        issue_id (int): Registro do evento de trabalho.
        data (IssueFormData): Campos enviados pelo formulário.
        uploads (list[AttachmentUpload]): Arquivos novos.

    Returns:
        HTMLResponse | RedirectResponse: Edição com o erro ou o registro em leitura.
    """
    return pages.save_changes(request, issue_id, data, uploads)


@router.get(
    "/consulta/incidente/{issue_id}/anexos/{attachment_id}",
    response_class=FileResponse,
    name="query_issue_attachment",
)
def show_issue_attachment(
    request: Request, issue_id: PathId, attachment_id: PathId
) -> FileResponse:
    """Abre ou baixa um anexo do incidente.

    Args:
        request (Request): Requisição com a sessão fiscal.
        issue_id (int): Registro do evento de trabalho.
        attachment_id (int): Anexo do registro.

    Returns:
        FileResponse: Arquivo do anexo.
    """
    return pages.show_attachment(request, issue_id, attachment_id)


@router.get(
    "/consulta/incidente/{issue_id}/anexos/{attachment_id}/miniatura",
    response_class=FileResponse,
    name="query_issue_attachment_thumbnail",
)
def show_issue_attachment_thumbnail(
    request: Request, issue_id: PathId, attachment_id: PathId
) -> FileResponse:
    """Mostra a miniatura de uma imagem anexada.

    Args:
        request (Request): Requisição com a sessão fiscal.
        issue_id (int): Registro do evento de trabalho.
        attachment_id (int): Anexo do registro.

    Returns:
        FileResponse: Imagem reduzida.
    """
    return pages.show_attachment(request, issue_id, attachment_id, thumbnail=True)
