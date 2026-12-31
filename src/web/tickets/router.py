"""Rotas do menu Tickets: lista, abertura, edição e tratamento."""

from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.common.models import TICKET_EDITABLE
from src.modules.session.user_session import UserSession
from src.modules.tickets.models import (
    TicketError,
    TicketFormData,
    TicketTreatmentData,
)
from src.modules.tickets.ticket_attachments import TicketAttachments
from src.modules.tickets.ticket_handler import TicketHandler
from src.modules.tickets.ticket_registration import TicketRegistration
from src.modules.tickets.ticket_workflow import TICKET_ACTIONS, TicketWorkflow
from src.web.common.attachment_responses import (
    attachment_response,
    thumbnail_response,
)
from src.web.common.attachment_uploads import AttachmentUploads
from src.web.common.notices import notify
from src.web.common.parameters import PathId
from src.web.common.record_form import attachment_items, attachment_rules
from src.web.layout.rendering import render_page
from src.web.layout.work_event import (
    can_coordinate,
    query_event_context,
)
from src.web.tickets.ticket_form import (
    ATTACHMENTS_PAGE,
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


# --- Lista ---


@router.get("/tickets", response_class=HTMLResponse, name="tickets")
def show_tickets(request: Request) -> HTMLResponse:
    """Lista os tickets do evento de trabalho, os devolvidos e reabertos primeiro.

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
    notify(
        request, "Ticket aberto", f"O ticket {ticket_id} foi aberto e está pendente."
    )
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse(str(ticket_id), status_code=303)


# --- Detalhe e edição ---


@router.get("/tickets/{ticket_id}", response_class=HTMLResponse, name="ticket_detail")
def show_ticket(
    request: Request, ticket_id: PathId, edit: bool = False
) -> HTMLResponse:
    """Mostra um ticket do evento de trabalho, com o tratamento ou em edição.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        ticket_id (int): ID_TICKET.
        edit (bool): Abre o formulário; só vale para a equipe, no ticket
            pendente ou em andamento.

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
    if edit and can_register and ticket["CO_SITUACAO"] in TICKET_EDITABLE:
        context.update(ticket_form_context(form, ticket_form_values(ticket)))
        context["ticket_id"] = ticket_id
        return render_page(request, "tickets/ticket_edit.html", context)
    context.update(_detail_context(request, ticket, form, event_id))
    if not can_register:
        # Fora da equipe, o ticket e o histórico são só para leitura.
        context.update(actions={}, can_edit=False)
    return render_page(request, "tickets/ticket_detail.html", context)


@router.post("/tickets/{ticket_id}", response_model=None, name="save_ticket_changes")
def save_ticket_changes(
    request: Request, ticket_id: PathId, data: Annotated[TicketFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de um ticket pendente ou em andamento.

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
    notify(request, "Ticket atualizado", "As alterações do ticket foram gravadas.")
    return RedirectResponse(str(ticket_id), status_code=303)


# --- Tratamento ---


@router.post(
    "/tickets/{ticket_id}/tratamento", response_model=None, name="treat_ticket"
)
def treat_ticket(
    request: Request,
    ticket_id: PathId,
    data: Annotated[TicketTreatmentData, Form()],
    uploads: AttachmentUploads,
) -> HTMLResponse | RedirectResponse:
    """Grava um comentário, com os anexos, ou muda a situação do ticket.

    Args:
        request (Request): Requisição com a sessão fiscal.
        ticket_id (int): ID_TICKET.
        data (TicketTreatmentData): Operação escolhida, texto e anexos retirados.
        uploads (list[AttachmentUpload]): Arquivos novos.

    Returns:
        HTMLResponse | RedirectResponse: Ticket com o erro e o texto digitado,
            ou redirecionamento ao ticket com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho ou se a operação
            for só do coordenador, 404 se o ticket não for desse evento ou 503
            se o banco falhar.
    """
    context, event_id = _required_work_event(request)
    action = TICKET_ACTIONS.get(data.action)
    if action and action.needs_coordinator and not can_coordinate(request, event_id):
        raise HTTPException(
            403, "Só o coordenador do evento conclui ou devolve um ticket."
        )
    ticket = _load_ticket(ticket_id, event_id)
    try:
        if action is None:
            raise TicketError("Escolha o que você quer fazer.")
        TicketWorkflow().apply(
            ticket, action, data, uploads, request.session["fiscal_id"]
        )
    except TicketError as error:
        form = _required_form(event_id)
        context.update(
            _detail_context(request, ticket, form, event_id),
            error=str(error),
            form=data,
            lost_uploads=len(uploads),
        )
        return render_page(
            request,
            "tickets/ticket_detail.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    notify(request, f"Ticket {ticket_id}", action.success)
    return RedirectResponse(f"../{ticket_id}", status_code=303)


# --- Anexos ---


@router.get(
    "/tickets/{ticket_id}/anexos/{attachment_id}",
    response_class=FileResponse,
    name="ticket_attachment",
)
def show_ticket_attachment(
    request: Request, ticket_id: PathId, attachment_id: PathId
) -> FileResponse:
    """Abre ou baixa um anexo do ticket.

    Args:
        request (Request): Requisição com a sessão fiscal.
        ticket_id (int): Ticket do evento de trabalho.
        attachment_id (int): Anexo do ticket.

    Returns:
        FileResponse: Arquivo do anexo.
    """
    row = _load_attachment(request, ticket_id, attachment_id)
    return attachment_response(row, TicketAttachments())


@router.get(
    "/tickets/{ticket_id}/anexos/{attachment_id}/miniatura",
    response_class=FileResponse,
    name="ticket_attachment_thumbnail",
)
def show_ticket_attachment_thumbnail(
    request: Request, ticket_id: PathId, attachment_id: PathId
) -> FileResponse:
    """Mostra a miniatura de uma imagem anexada.

    Args:
        request (Request): Requisição com a sessão fiscal.
        ticket_id (int): Ticket do evento de trabalho.
        attachment_id (int): Anexo do ticket.

    Returns:
        FileResponse: Imagem reduzida.
    """
    row = _load_attachment(request, ticket_id, attachment_id)
    return thumbnail_response(row, TicketAttachments())


def _load_attachment(request: Request, ticket_id: int, attachment_id: int) -> DbRow:
    """Coleta: lê um anexo, desde que o ticket seja do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        ticket_id (int): Ticket do endereço.
        attachment_id (int): Anexo do endereço.

    Returns:
        DbRow: Anexo lido por TicketHandler.get_attachment.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho, 404 se o anexo não
            for de um ticket dele e 503 se o banco falhar.
    """
    work_event = query_event_context(request)["work_event"]
    if not work_event:
        raise HTTPException(403, "Escolha o evento de trabalho para abrir o anexo.")
    try:
        with closing(TicketHandler()) as handler:
            row = handler.get_attachment(ticket_id, attachment_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o anexo.") from error
    if row is None or row["ID_EVENTO"] != work_event["ID_EVENTO"]:
        raise HTTPException(404, "Anexo não encontrado no evento de trabalho.")
    return row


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
            `history`, `return_reason` (motivo da última devolução ou reabertura,
            se o ticket voltou por ela), `actions`, `can_edit`, `form` (o
            tratamento em branco) e os anexos, com as regras e as rotas deles.
    """
    (item,) = ticket_items([ticket], form, request.session.get("fiscal_id"))
    history = ticket_history(ticket, form)
    reasons = [
        entry["content"] for entry in history if entry["code"] == ticket["RETORNO"]
    ]
    records = ticket_records(form)
    status = str(ticket["CO_SITUACAO"])
    actions = TicketWorkflow.list_available(status, can_coordinate(request, event_id))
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
        "return_reason": reasons[0] if reasons else None,
        "actions": actions,
        "can_edit": status in TICKET_EDITABLE,
        # O comentário, primeiro da lista, já vem marcado: não muda o andamento.
        "form": TicketTreatmentData(action=next(iter(actions), "")),
        "record_id": ticket["ID_TICKET"],
        "page": ATTACHMENTS_PAGE,
        "attachments": attachment_items(ticket["ANEXOS"], "ID_TICKET_ANEXO"),
        "attachment_rules": attachment_rules(),
    }
