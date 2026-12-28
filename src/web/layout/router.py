"""Rotas da moldura comum: página inicial, cabeçalho e menus Cadastro e Consulta."""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error
from starlette.routing import Match, NoMatchFound

from src.modules.events.event_access import EventAccess
from src.modules.events.models import DEFAULT_ROLE
from src.modules.session.user_session import UserSession
from src.web.layout.rendering import render_page

router = APIRouter(dependencies=[Depends(UserSession().sync)])


# --- Página inicial ---


@router.get("/", response_class=HTMLResponse, name="index")
def index(request: Request) -> HTMLResponse:
    """Exibe a página inicial com o contexto da identidade do usuário.

    O aviso do último cadastro é retirado da sessão para aparecer uma única vez.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Página inicial com o cabeçalho de eventos e perfis.
    """
    return render_page(
        request, "layout/index.html", {"notice": request.session.pop("notice", None)}
    )


# --- Cabeçalho: evento de trabalho e modo ---

# Página para onde volta quem limpa o evento numa página que depende dele.
_WITHOUT_EVENT = {"query_event_detail": "query_event"}
# Registros de um evento: ao trocar o evento, volta à lista do novo evento.
_EVENT_RECORDS = {
    "query_tagging_detail": "query_tagging",
    "save_query_tagging": "query_tagging",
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
        event_id (int | None): Evento de trabalho após a seleção.

    Returns:
        str: Endereço da página de origem, ou da inicial quando ela não é aceita.
    """
    name = _EVENT_RECORDS.get(name or "", name)
    if event_id is None:
        name = _WITHOUT_EVENT.get(name or "", name)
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
) -> RedirectResponse:
    """Atualiza o modo ou o evento de trabalho na sessão autenticada.

    Args:
        request (Request): Requisição que contém a sessão do fiscal.
        role (str | None): Modo solicitado no menu do usuário.
        event_id (int | None): Evento solicitado no seletor. Vazio limpa a seleção.
        next_route (str | None): Rota da página de origem, para onde o usuário volta.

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
    if event_id is not None and not permissions.can_register(event_id):
        raise HTTPException(403, "Você não pode trabalhar neste evento.")

    request.session["active_role"] = permissions.role
    selected = request.session.get("event_id") if role is not None else event_id
    if permissions.can_register(selected):
        request.session["event_id"] = selected
    else:
        request.session.pop("event_id", None)
    return RedirectResponse(
        _return_url(request, next_route, request.session.get("event_id")),
        status_code=303,
    )


# --- Menus Cadastro e Consulta ---


@router.get("/cadastro", response_class=HTMLResponse, name="registration")
def show_registration_menu(request: Request) -> HTMLResponse:
    """Exibe o menu de cadastro com os tipos de registro.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de cadastro sem tipo selecionado.
    """
    return render_page(
        request, "layout/registration_layout.html", {"registration_type": ""}
    )


@router.get("/consulta", response_model=None, name="query")
def show_query_menu(request: Request) -> HTMLResponse | RedirectResponse:
    """Exibe o menu de consulta, ou abre direto o evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse | RedirectResponse: Menu de consulta, ou redirecionamento
            ao evento de trabalho quando há um selecionado.
    """
    event_id = request.session.get("event_id")
    if event_id is not None:
        # Relativo: /consulta resolve a partir da raiz pública, mesmo atrás do proxy.
        return RedirectResponse(f"consulta/evento/{event_id}", status_code=303)
    return render_page(request, "layout/query_layout.html", {"query_type": ""})
