"""Rotas do menu Tickets: lista, abertura, edição e tratamento."""

from contextlib import closing
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.common.models import MAX_INTEGER, TICKET_PENDING
from src.modules.session.user_session import UserSession
from src.modules.tickets.models import TicketError, TicketFormData
from src.modules.tickets.ticket_handler import TicketHandler
from src.modules.tickets.ticket_registration import TicketRegistration
from src.modules.tickets.ticket_workflow import TICKET_ACTIONS, TicketWorkflow
from src.web.layout.rendering import render_page
from src.web.layout.work_event import (
    can_coordinate,
    query_event_context,
)
from src.web.tickets.ticket_form import (
    new_ticket_values,
    ticket_form_context,
    ticket_form_data,
    ticket_form_values,
    ticket_history,
    ticket_items,
    ticket_options,
    ticket_records,
)

# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])

TicketId = Annotated[int, Path(ge=1, le=MAX_INTEGER)]


# --- Lista ---


@router.get("/tickets", response_class=HTMLResponse, name="tickets")
def show_tickets(request: Request) -> HTMLResponse:
    """Lista os tickets do evento de trabalho, os devolvidos primeiro.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista de tickets ou escolha do evento.
    """
    context = _tickets_context(request)
    if context["work_event"]:
        event_id = context["work_event"]["ID_EVENTO"]
        form = ticket_form_data(event_id)
        rows = _load_tickets(event_id)
        if form is None or rows is None:
            context["form_unavailable"] = True
        else:
            context["tickets"] = ticket_items(
                rows, form, request.session.get("fiscal_id")
            )
    return render_page(request, "tickets/ticket_list.html", context)


def _load_tickets(event_id: int) -> list[DbRow] | None:
    """Coleta: lê os tickets do evento.

    Args:
        event_id (int): Evento de trabalho.

    Returns:
        list[DbRow] | None: Tickets; None se o banco falhar.
    """
    try:
        with closing(TicketHandler()) as handler:
            return handler.list_tickets(event_id)
    except Error:
        return None


# --- Abertura ---


@router.get("/tickets/novo", response_class=HTMLResponse, name="new_ticket")
def show_ticket_form(request: Request) -> HTMLResponse:
    """Exibe o formulário de abertura no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Formulário ou escolha do evento.

    Raises:
        HTTPException: Com status 403 para quem só consulta o evento.
    """
    context = _tickets_context(request)
    if context["work_event"] and not context["can_register"]:
        raise HTTPException(403, "Só a equipe do evento abre e trata os tickets.")
    if context["work_event"]:
        form = ticket_form_data(context["work_event"]["ID_EVENTO"])
        if form is None:
            context["form_unavailable"] = True
        else:
            data = new_ticket_values(request.session.get("fiscal_id"))
            context.update(ticket_form_context(form, data))
    return render_page(request, "tickets/ticket_new.html", context)


@router.post("/tickets/novo", response_model=None, name="save_ticket")
def save_ticket(
    request: Request, data: Annotated[TicketFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e abre um ticket no evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        data (TicketFormData): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou o ticket
            aberto com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho ou 503 se o
            formulário não carregar.
    """
    context, event_id = _required_work_event(request)
    form = _required_form(event_id)
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        ticket_id = TicketRegistration().register(
            data, event_id, team, ticket_options(form), request.session["fiscal_id"]
        )
    except TicketError as error:
        context.update(ticket_form_context(form, data), error=str(error))
        return render_page(
            request,
            "tickets/ticket_new.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Ticket aberto",
        "text": f"O ticket {ticket_id} foi aberto e está pendente.",
    }
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse(str(ticket_id), status_code=303)


# --- Detalhe e edição ---


@router.get("/tickets/{ticket_id}", response_class=HTMLResponse, name="ticket_detail")
def show_ticket(
    request: Request, ticket_id: TicketId, edit: bool = False
) -> HTMLResponse:
    """Mostra um ticket do evento de trabalho, com o tratamento ou em edição.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        ticket_id (int): ID_TICKET.
        edit (bool): Abre o formulário; só vale para a equipe, no ticket
            pendente.

    Returns:
        HTMLResponse: Detalhe do ticket ou escolha do evento.

    Raises:
        HTTPException: Com status 404 se o ticket não for do evento de trabalho
            ou 503 se o banco falhar.
    """
    context = _tickets_context(request)
    if not context["work_event"]:
        return render_page(request, "tickets/ticket_list.html", context)
    event_id = context["work_event"]["ID_EVENTO"]
    ticket = _load_ticket(ticket_id, event_id)
    form = _required_form(event_id)
    can_register = context["can_register"]
    if edit and can_register and ticket["CO_SITUACAO"] == TICKET_PENDING:
        context.update(ticket_form_context(form, ticket_form_values(ticket)))
        context["ticket_id"] = ticket_id
        return render_page(request, "tickets/ticket_edit.html", context)
    context.update(_detail_context(request, ticket, form, event_id))
    if not can_register:
        # Fora da equipe, o ticket e o histórico são só para leitura.
        context.update(actions=set(), can_edit=False)
    return render_page(request, "tickets/ticket_detail.html", context)


@router.post("/tickets/{ticket_id}", response_model=None, name="save_ticket_changes")
def save_ticket_changes(
    request: Request, ticket_id: TicketId, data: Annotated[TicketFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de um ticket pendente.

    Args:
        request (Request): Requisição com a sessão fiscal.
        ticket_id (int): ID_TICKET.
        data (TicketFormData): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou o ticket
            com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o ticket
            não for desse evento ou 503 se o banco falhar.
    """
    context, event_id = _required_work_event(request)
    ticket = _load_ticket(ticket_id, event_id)
    form = _required_form(event_id)
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        TicketRegistration().update(
            ticket, data, team, ticket_options(form), request.session["fiscal_id"]
        )
    except TicketError as error:
        context.update(
            ticket_form_context(form, data), ticket_id=ticket_id, error=str(error)
        )
        return render_page(
            request,
            "tickets/ticket_edit.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Ticket atualizado",
        "text": "As alterações do ticket foram gravadas.",
    }
    return RedirectResponse(str(ticket_id), status_code=303)


# --- Tratamento ---


@router.post(
    "/tickets/{ticket_id}/{action}", response_model=None, name="apply_ticket_action"
)
def apply_ticket_action(
    request: Request,
    ticket_id: TicketId,
    action: Literal["relatar", "concluir", "encerrar", "devolver"],
    content: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    """Registra um relato ou muda a situação do ticket.

    Args:
        request (Request): Requisição com a sessão fiscal.
        ticket_id (int): ID_TICKET.
        action (str): Chave de TICKET_ACTIONS.
        content (str): Relato, providência ou motivo da devolução.

    Returns:
        HTMLResponse | RedirectResponse: Ticket com o erro e o texto digitado,
            ou redirecionamento ao ticket com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho ou se a operação
            for só do coordenador, 404 se o ticket não for desse evento ou 503
            se o banco falhar.
    """
    context, event_id = _required_work_event(request)
    chosen = TICKET_ACTIONS[action]
    if chosen.needs_coordinator and not can_coordinate(request, event_id):
        raise HTTPException(403, "Só o coordenador do evento encerra ou devolve.")
    ticket = _load_ticket(ticket_id, event_id)
    try:
        TicketWorkflow().apply(
            ticket_id,
            str(ticket["CO_SITUACAO"]),
            chosen,
            content,
            request.session["fiscal_id"],
        )
    except TicketError as error:
        form = _required_form(event_id)
        context.update(
            _detail_context(request, ticket, form, event_id),
            error=str(error),
            content=content,
        )
        return render_page(
            request,
            "tickets/ticket_detail.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": f"Ticket {ticket_id}",
        "text": chosen.success,
    }
    return RedirectResponse(f"../{ticket_id}", status_code=303)


# --- Partes comuns ---


def _tickets_context(request: Request) -> dict:
    """Monta o contexto comum às telas de ticket e retira o aviso da sessão.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        dict: Módulo ativo, evento de trabalho, opções de escolha e aviso.
    """
    return {
        "tickets_page": True,  # marca o módulo ativo no menu
        "return_route": "tickets",  # volta ao escolher o evento
        "notice": request.session.pop("notice", None),
        **query_event_context(request),
    }


def _required_work_event(request: Request) -> tuple[dict, int]:
    """Exige um evento em que o usuário possa registrar, não só consultar.

    Args:
        request (Request): Requisição com a sessão fiscal.

    Returns:
        tuple[dict, int]: Contexto de _tickets_context e ID_EVENTO.

    Raises:
        HTTPException: Com status 403 sem um evento ou fora da equipe dele.
    """
    context = _tickets_context(request)
    if not context["can_register"]:
        raise HTTPException(403, "Só a equipe do evento abre e trata os tickets.")
    return context, context["work_event"]["ID_EVENTO"]


def _required_form(event_id: int) -> dict:
    """Lê os dados do formulário e recusa a página se o banco falhar.

    Args:
        event_id (int): Evento de trabalho.

    Returns:
        dict: Resultado de ticket_form_data.

    Raises:
        HTTPException: Com status 503 se o banco falhar.
    """
    form = ticket_form_data(event_id)
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o ticket.")
    return form


def _load_ticket(ticket_id: int, event_id: int) -> DbRow:
    """Lê um ticket e confere se ele é do evento de trabalho.

    Args:
        ticket_id (int): ID_TICKET.
        event_id (int): Evento de trabalho.

    Returns:
        DbRow: Ticket lido por TicketHandler.get_ticket.

    Raises:
        HTTPException: Com status 404 se o ticket não existir ou for de outro
            evento, ou 503 se o banco falhar.
    """
    try:
        with closing(TicketHandler()) as handler:
            ticket = handler.get_ticket(ticket_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o ticket.") from error
    if ticket is None or ticket["ID_EVENTO"] != event_id:
        raise HTTPException(404, "Ticket não encontrado no evento de trabalho.")
    return ticket


def _detail_context(request: Request, ticket: DbRow, form: dict, event_id: int) -> dict:
    """Manipulação: monta a parte do contexto que mostra um ticket gravado.

    Args:
        request (Request): Requisição, para as permissões já consultadas.
        ticket (DbRow): Ticket lido por _load_ticket.
        form (dict): Resultado de ticket_form_data.
        event_id (int): Evento de trabalho.

    Returns:
        dict: `ticket` (como em ticket_items), `linked` (registros vinculados),
            `history`, `return_reason` (motivo da última devolução, se o ticket
            estiver devolvido), `actions` e `can_edit`.
    """
    (item,) = ticket_items([ticket], form, request.session.get("fiscal_id"))
    history = ticket_history(ticket, form)
    reasons = [entry["content"] for entry in history if entry["code"] == "DEVOLUCAO"]
    records = ticket_records(form)
    status = str(ticket["CO_SITUACAO"])
    return {
        "ticket": item,
        "linked": {
            "emissions": [
                row for row in records["emissions"] if row["id"] in ticket["EMISSOES"]
            ],
            "issues": [
                row for row in records["issues"] if row["id"] in ticket["INCIDENTES"]
            ],
        },
        "history": history,
        "return_reason": reasons[0] if ticket["DEVOLVIDO"] else None,
        "actions": TicketWorkflow.list_available(
            status, can_coordinate(request, event_id)
        ),
        "can_edit": status == TICKET_PENDING,
    }
