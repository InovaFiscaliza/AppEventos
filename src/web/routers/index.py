"""Página inicial e seleção do contexto do AppEventos."""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.modules.events.event_access import EventAccess
from src.modules.events.models import DEFAULT_ROLE
from src.modules.session.user_session import UserSession
from src.web.rendering import render_page

router = APIRouter(dependencies=[Depends(UserSession().sync)])


@router.get("/", response_class=HTMLResponse, name="index")
def index(request: Request) -> HTMLResponse:
    """Exibe a página inicial com o contexto da identidade do usuário.

    O aviso do último cadastro é retirado da sessão para aparecer uma única vez.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Página inicial com o cabeçalho de eventos e perfis.
    """
    return render_page(request, "index.html", {"notice": request.session.pop("notice", None)})


@router.post("/contexto", name="select_context")
def select_context(
    request: Request,
    role: str | None = Form(None),
    event_id: int | None = Form(None),
) -> RedirectResponse:
    """Atualiza o perfil ou o evento selecionado na sessão autenticada.

    Args:
        request (Request): Requisição que contém a sessão do fiscal.
        role (str | None): Perfil solicitado no menu do usuário.
        event_id (int | None): Evento solicitado no seletor. Vazio limpa a seleção.

    Returns:
        RedirectResponse: Redirecionamento à página inicial após a seleção.

    Raises:
        HTTPException: Com status 401 sem sessão, 403 sem acesso ou 503
            se a autorização não puder ser consultada.
    """
    fiscal_id = request.session.get("fiscal_id")
    if fiscal_id is None:
        raise HTTPException(401, "Entre para selecionar um perfil ou evento.")

    requested_role = role if role is not None else request.session.get("active_role", DEFAULT_ROLE)
    try:
        permissions = EventAccess().fetch(fiscal_id, requested_role)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o acesso aos eventos.") from error

    if role is not None and role != permissions.role:
        raise HTTPException(403, "Perfil indisponível.")
    allowed_events = {event["ID_EVENTO"] for event in permissions.events}
    if event_id is not None and event_id not in allowed_events:
        raise HTTPException(403, "Evento indisponível neste perfil.")

    request.session["active_role"] = permissions.role
    selected = request.session.get("event_id") if role is not None else event_id
    if selected in allowed_events:
        request.session["event_id"] = selected
    else:
        request.session.pop("event_id", None)
    return RedirectResponse(request.url_for("index"), status_code=303)
