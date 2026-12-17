"""Rotas do incidente: cadastro e consulta."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from src.modules.session.user_session import UserSession
from src.web.layout.rendering import render_page
from src.web.layout.work_event import work_event_context, work_event_data

# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])


# --- Cadastro ---


@router.get(
    "/cadastro/incidente", response_class=HTMLResponse, name="registration_issue"
)
def show_issue_form(request: Request) -> HTMLResponse:
    """Exibe o cadastro de incidente no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro com o evento de trabalho ou a escolha dele.
    """
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = {
        "registration_type": "incidente",
        "needs_work_event": True,
        "return_route": "registration_issue",
        **work_event,
    }
    return render_page(request, "issues/issue_reg.html", context)


# --- Consulta ---


@router.get("/consulta/incidente", response_class=HTMLResponse, name="query_issue")
def show_issue_query(request: Request) -> HTMLResponse:
    """Exibe a consulta de incidentes.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de consulta com incidentes selecionado.
    """
    return render_page(request, "issues/issue_query.html", {"query_type": "incidente"})
