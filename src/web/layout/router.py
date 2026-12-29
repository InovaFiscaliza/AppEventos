"""Rotas da moldura comum: página inicial, cabeçalho e menus Cadastro e Consulta."""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error
from starlette.routing import Match, NoMatchFound

from src.modules.events.event_access import EventAccess
from src.modules.events.models import DEFAULT_ROLE
from src.modules.session.user_session import UserSession
from src.web.events.event_overview import event_overview
from src.web.layout.rendering import render_page
from src.web.layout.work_event import (
    home_events,
    query_event_context,
    work_event_context,
    work_event_data,
)

router = APIRouter(dependencies=[Depends(UserSession().sync)])


# --- Página inicial ---


@router.get("/", response_class=HTMLResponse, name="index")
def index(request: Request) -> HTMLResponse:
    """Exibe a escolha do evento ou, com um escolhido, os dados dele.

    A escolha e o seletor do cabeçalho gravam o mesmo evento da sessão. O aviso
    do último cadastro é retirado da sessão para aparecer uma única vez.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Eventos ativos para escolher, ou a página do escolhido.
    """
    notice = request.session.pop("notice", None)
    # None: o banco falhou, e o cabeçalho já informa events_unavailable à página.
    chosen = query_event_context(request)
    context = {"notice": notice}
    if chosen["work_event"]:
        context["overview"] = event_overview(chosen["work_event"]["ID_EVENTO"])
    else:
        context.update(home_events(chosen["work_events"]))
    return render_page(request, "layout/index.html", context)


# --- Cabeçalho: evento escolhido e modo ---

# Páginas de eventos: escolher um evento a partir delas abre a página inicial dele.
_EVENT_PAGES = {
    "query_event_list",
    "query_event_detail",
    "save_query_event",
    "query_event_group",
    "query_event_group_detail",
    "save_query_event_group",
}
# Registros de um evento: ao trocar o evento, volta à lista do novo evento.
_EVENT_RECORDS = {
    "query_tagging_detail": "query_tagging",
    "save_query_tagging": "query_tagging",
    "query_suspicious_emission_detail": "query_suspicious_emission",
    "save_query_suspicious_emission": "query_suspicious_emission",
    "query_issue_detail": "query_issue",
    "save_query_issue": "query_issue",
    "read_ute_act": "registration_ute",
    "query_ute_detail": "query_ute",
    "delete_query_ute": "query_ute",
    "ticket_detail": "tickets",
    "save_ticket_changes": "tickets",
    "apply_ticket_action": "tickets",
}


def _return_url(request: Request, name: str | None, event_id: int | None) -> str:
    """Escolhe a página para onde voltar depois da seleção.

    Só são aceitas páginas GET da aplicação, identificadas pelo nome da rota;
    assim o formulário não consegue redirecionar para fora. Páginas de um
    evento, como a consulta, passam a mostrar o evento recém-selecionado.

    Args:
        request (Request): Requisição que contém a aplicação.
        name (str | None): Nome da rota da página de origem.
        event_id (int | None): Evento escolhido após a seleção.

    Returns:
        str: Endereço da página de origem, ou da inicial quando ela não é aceita.
    """
    name = _EVENT_RECORDS.get(name or "", name)
    candidates = [{}] if event_id is None else [{}, {"event_id": event_id}]
    for params in candidates:
        try:
            path = request.app.url_path_for(name or "", **params)
        except NoMatchFound:
            continue
        scope = {"type": "http", "method": "GET", "path": path, "root_path": ""}
        if any(
            route.matches(scope)[0] == Match.FULL for route in request.app.router.routes
        ):
            return str(request.url_for(name, **params))
        break
    return str(request.url_for("index"))


@router.post("/contexto", name="select_context")
def select_context(
    request: Request,
    role: str | None = Form(None),
    event_id: int | None = Form(None),
    next_route: str | None = Form(None),
    test_id: int | None = Form(None, ge=1, le=2_147_483_647),
) -> RedirectResponse:
    """Atualiza o modo ou o evento escolhido na sessão autenticada.

    Qualquer evento ativo pode ser escolhido para consulta; cada rota de
    cadastro confere depois se o usuário pode registrar nele.

    Args:
        request (Request): Requisição que contém a sessão do fiscal.
        role (str | None): Modo solicitado no menu do usuário.
        event_id (int | None): Evento solicitado no seletor. Vazio limpa a seleção.
        next_route (str | None): Rota da página de origem, para onde o usuário volta.
        test_id (int | None): Teste do evento solicitado, a abrir em seguida: a
            consulta de etiqueta acha testes de outros eventos do grupo.

    Returns:
        RedirectResponse: Redirecionamento à página de origem ou à inicial.

    Raises:
        HTTPException: Com status 401 sem sessão, 403 sem acesso ou 503
            se a autorização não puder ser consultada.
    """
    fiscal_id = request.session.get("fiscal_id")
    if fiscal_id is None:
        raise HTTPException(401, "Entre para selecionar um perfil ou evento.")

    requested_role = (
        role if role is not None else request.session.get("active_role", DEFAULT_ROLE)
    )
    try:
        permissions = EventAccess().fetch(fiscal_id, requested_role)
    except Error as error:
        raise HTTPException(
            503, "Não foi possível consultar o acesso aos eventos."
        ) from error

    if role is not None and role != permissions.role:
        raise HTTPException(403, "Perfil indisponível.")
    if event_id is not None and not permissions.can_view(event_id):
        raise HTTPException(403, "Este evento não está disponível para consulta.")

    request.session["active_role"] = permissions.role
    selected = request.session.get("event_id") if role is not None else event_id
    if permissions.can_view(selected):
        request.session["event_id"] = selected
    else:
        request.session.pop("event_id", None)
    if role is None and next_route in _EVENT_PAGES:
        next_route = "index"
    if test_id is not None and request.session.get("event_id") is not None:
        # O detalhe confere se o teste é mesmo do evento escolhido.
        url = request.url_for("query_tagging_detail", test_id=test_id)
        return RedirectResponse(url, status_code=303)
    return RedirectResponse(
        _return_url(request, next_route, request.session.get("event_id")),
        status_code=303,
    )


# --- Menus Cadastro e Consulta ---


@router.get("/cadastro", response_class=HTMLResponse, name="registration")
def show_registration_menu(request: Request) -> HTMLResponse:
    """Exibe o menu de cadastro ou, sem um evento em que registrar, a escolha dele.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro sem tipo selecionado, ou a escolha do evento.
    """
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = {
        "registration_type": "",
        "needs_work_event": work_event["work_event"] is None,
        "return_route": "registration",  # volta ao escolher o evento
        **work_event,
    }
    return render_page(request, "layout/registration_layout.html", context)


@router.get("/consulta", response_class=HTMLResponse, name="query")
def show_query_menu(request: Request) -> HTMLResponse:
    """Exibe os registros que podem ser consultados, ou a escolha do evento.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de consulta sem tipo selecionado, ou a escolha do evento.
    """
    context = {
        "query_type": "",
        "return_route": "query",  # volta ao escolher o evento
        **query_event_context(request),
    }
    return render_page(request, "layout/query_layout.html", context)
