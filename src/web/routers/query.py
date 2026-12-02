"""Consulta e edição de eventos já cadastrados."""

import logging
from contextlib import closing
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.event_summary import EventSummary
from src.modules.events.models import (
    DEFAULT_ROLE,
    EventFormData,
    EventPermissions,
    RegistrationError,
)
from src.modules.session.user_session import UserSession
from src.web.event_form import recover_action, render_event_form
from src.web.rendering import render_page

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(UserSession().sync)])

EventId = Annotated[int, Path(ge=1, le=2_147_483_647)]


def _fetch_permissions(request: Request) -> EventPermissions:
    """Consulta a autorização vigente do fiscal da sessão.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        EventPermissions: Eventos e perfil em uso.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    fiscal_id = request.session.get("fiscal_id")
    if fiscal_id is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    try:
        return EventAccess().fetch(fiscal_id, request.session.get("active_role", DEFAULT_ROLE))
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o acesso aos eventos.") from error


def _load_event(permissions: EventPermissions, event_id: int) -> DbRow:
    """Lê um evento acessível ao fiscal.

    Args:
        permissions (EventPermissions): Autorização vigente.
        event_id (int): Identificador do evento.

    Returns:
        DbRow: Evento com município e equipe.

    Raises:
        HTTPException: Com status 404 se o evento não existir ou não for
            acessível, sem distinguir os casos, ou 503 se o banco falhar.
    """
    event = None
    if permissions.can_view(event_id):
        try:
            with closing(EventHandler()) as handler:
                event = handler.get_event(event_id)
        except Error as error:
            raise HTTPException(503, "Não foi possível consultar o evento.") from error
    if event is None:
        raise HTTPException(404, "Evento não encontrado neste perfil.")
    return event


def _saved_action(event: DbRow, fiscal_id: int) -> dict[str, str]:
    """Apresenta a ação gravada no evento como já verificada.

    Args:
        event (DbRow): Evento gravado.
        fiscal_id (int): Fiscal da sessão.

    Returns:
        dict[str, str]: Comprovante e texto da ação. Ambos são vazios quando o
            evento não tem ação.
    """
    code = event["CO_ACAO_INSPECAO"]
    if code is None:
        return {"action_receipt": "", "action_text": ""}
    text = str(event["TX_ACAO_INSPECAO"] or code)
    return {"action_receipt": ActionReceipt().issue(int(code), text, fiscal_id), "action_text": text}


def _event_fields(event: DbRow, fiscal_id: int) -> dict[str, object]:
    """Converte o evento gravado nos valores dos campos do formulário.

    Args:
        event (DbRow): Evento gravado.
        fiscal_id (int): Fiscal da sessão.

    Returns:
        dict[str, object]: Valores dos campos. Colunas nulas viram texto vazio.
    """
    def as_text(column: str) -> str:
        value = event[column]
        # str() usa notação científica em decimais pequenos, como 0E-6.
        return "" if value is None else f"{value:f}" if isinstance(value, Decimal) else str(value)

    return {
        "event_id": event["ID_EVENTO"],
        "name": as_text("NO_EVENTO"),
        "start_date": as_text("DT_INICIO"),
        "end_date": as_text("DT_FIM"),
        "latitude": as_text("VR_LATITUDE"),
        "longitude": as_text("VR_LONGITUDE"),
        "municipality": event["MUNICIPIO"],
        "responsible_fiscal_id": as_text("ID_FISCAL_RESPONSAVEL"),
        "labeling_test": as_text("IC_TESTE_ETIQUETAGEM"),
        "notes": as_text("TX_OBSERVACAO"),
        "fiscal_ids": [str(fiscal) for fiscal in event["EQUIPE"]],
        "action_code": as_text("CO_ACAO_INSPECAO"),
        **_saved_action(event, fiscal_id),
    }


@router.get("/consulta", response_class=HTMLResponse, name="query")
@router.get("/consulta/teste-e-etiquetagem", response_class=HTMLResponse, name="query_labeling_test")
@router.get("/consulta/incidente", response_class=HTMLResponse, name="query_incident")
@router.get("/consulta/emissao-suspeita", response_class=HTMLResponse, name="query_suspicious_emission")
def show_query(request: Request) -> HTMLResponse:
    """Exibe o menu de consulta e indica o tipo selecionado, quando houver.

    Args:
        request (Request): Requisição da página inicial ou de um tipo de consulta.

    Returns:
        HTMLResponse: Menu de consulta com a página selecionada.
    """
    query_type = request.scope["route"].path.removeprefix("/consulta").lstrip("/")
    return render_page(request, "consulta/base.html", {"query_type": query_type})


@router.get("/consulta/evento", response_model=None, name="query_event")
def list_events(
    request: Request, show_all: Annotated[bool, Query(alias="all")] = False
) -> HTMLResponse | RedirectResponse:
    """Abre o evento selecionado no cabeçalho ou lista os eventos acessíveis.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        show_all (bool): Exibe a lista mesmo com um evento selecionado. Vem do
            parâmetro `all` da URL.

    Returns:
        HTMLResponse | RedirectResponse: Redirecionamento ao evento ativo ou
            lista, que pode ser vazia.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event_id = request.session.get("event_id")
    if not show_all and event_id is not None and permissions.can_view(event_id):
        return RedirectResponse(f"evento/{event_id}", status_code=303)
    try:
        events = EventSummary().summarize(int(event["ID_EVENTO"]) for event in permissions.events)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar os eventos.") from error
    return render_page(request, "consulta/eventos.html", {"query_type": "evento", "events": events})


@router.get("/consulta/evento/{event_id}", response_class=HTMLResponse, name="query_event_detail")
def show_event(request: Request, event_id: EventId, edit: bool = False) -> HTMLResponse:
    """Exibe um evento, editável quando solicitado e permitido.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.
        edit (bool): Pede os campos editáveis. É ignorado sem permissão.

    Returns:
        HTMLResponse: Formulário preenchido.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(permissions, event_id)
    can_edit = permissions.can_edit(event_id)
    return render_event_form(request, {
        **_event_fields(event, request.session["fiscal_id"]),
        "can_edit": can_edit,
        "read_only": not (edit and can_edit),
        "notice": request.session.pop("notice", None),
    }, page="query")


@router.post("/consulta/evento/{event_id}", response_model=None, name="save_query_event")
def save_event(
    request: Request, event_id: EventId, data: Annotated[EventFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de um evento.

    A permissão é conferida de novo, pois o formulário não é confiável.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.
        data (EventFormData): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro encontrado, ou
            redirecionamento à consulta, que exibe o aviso de sucesso.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 sem permissão para
            editar, 404 se o evento não for acessível ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(permissions, event_id)
    if not permissions.can_edit(event_id):
        raise HTTPException(403, "Seu perfil não permite editar este evento.")

    fiscal_id = request.session["fiscal_id"]
    registration = EventRegistration()
    try:
        registration.update(event, data, fiscal_id)
    except (RegistrationError, Error) as error:
        if isinstance(error, RegistrationError):
            message, municipality, unavailable = str(error), error.municipality, error.unavailable
        else:
            logger.exception("Falha inesperada na edição de evento.")
            message = "Não foi possível salvar as alterações. Tente novamente."
            municipality, unavailable = None, True
        if registration.is_action_kept(data, event):
            action = _saved_action(event, fiscal_id)
        else:
            action = recover_action(data, fiscal_id)
        context = {
            **data.model_dump(),
            **action,
            "event_id": event_id,
            "municipality": municipality,
            "error": message,
            "can_edit": True,
        }
        return render_event_form(
            request, context, page="query", status_code=503 if unavailable else 400
        )

    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Evento atualizado",
        "text": f"As alterações de {data.name.strip()} foram salvas.",
    }
    # Quem sai da equipe ou da coordenação pode perder o acesso ao próprio evento.
    try:
        still_accessible = _fetch_permissions(request).can_view(event_id)
    except HTTPException:
        still_accessible = False
    return RedirectResponse(str(event_id) if still_accessible else "../../", status_code=303)
