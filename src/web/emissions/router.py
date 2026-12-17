"""Rotas da emissão suspeita: cadastro e consulta."""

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
    "/cadastro/emissao-suspeita",
    response_class=HTMLResponse,
    name="registration_suspicious_emission",
)
def show_emission_form(request: Request) -> HTMLResponse:
    """Exibe o cadastro de emissão suspeita no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro com o evento de trabalho ou a escolha dele.
    """
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = {
        "registration_type": "emissao-suspeita",
        "needs_work_event": True,
        "return_route": "registration_suspicious_emission",
        **work_event,
    }
    return render_page(request, "emissions/emission_reg.html", context)


# --- Consulta ---


@router.get(
    "/consulta/emissao-suspeita",
    response_class=HTMLResponse,
    name="query_suspicious_emission",
)
def show_emission_query(request: Request) -> HTMLResponse:
    """Exibe a consulta de emissões suspeitas.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de consulta com emissões suspeitas selecionado.
    """
    return render_page(
        request, "emissions/emission_query.html", {"query_type": "emissao-suspeita"}
    )
