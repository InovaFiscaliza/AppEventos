"""Rotas do menu Consulta: evento, teste e etiquetagem, incidente e emissão suspeita."""

import logging
from contextlib import closing
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_filters import EventFilters
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import (
    Event,
    EventFormData,
    EventPermissions,
    RegistrationError,
)
from src.modules.session.user_session import UserSession
from src.modules.tagging.models import TaggingError, TaggingFormData
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.tagging.tagging_registration import TaggingRegistration
from src.web.forms.event_form import (
    event_form_context,
    event_form_data,
    event_form_fields,
    recover_action,
    saved_action,
)
from src.web.forms.tagging_form import (
    TIMEZONE,
    chosen_entity_id,
    tagging_form_context,
    tagging_form_data,
    tagging_form_values,
)
from src.web.layout.work_event import work_event_context, work_event_data
from src.web.rendering import render_page

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(UserSession().sync)])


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
    return render_page(request, "query/layout.html", {"query_type": ""})


# --- Evento ---

EventId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get("/consulta/evento", response_model=None, name="query_event")
def list_events(
    request: Request,
    show_all: Annotated[bool, Query(alias="all")] = False,
    name: Annotated[str, Query(max_length=200)] = "",
    state: Annotated[str, Query(max_length=2)] = "",
    start_date: Annotated[str, Query(max_length=10)] = "",
    end_date: Annotated[str, Query(max_length=10)] = "",
    active: Annotated[str, Query(max_length=1)] = "",
) -> HTMLResponse | RedirectResponse:
    """Abre o evento de trabalho do cabeçalho ou lista os eventos, com filtros.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        show_all (bool): Exibe a lista mesmo com um evento selecionado. Vem do
            parâmetro `all` da URL.
        name (str): Trecho do nome do evento. Vazio não filtra.
        state (str): UF do município do evento. Vazio não filtra.
        start_date (str): Início do período procurado (ISO). Vazio não filtra.
        end_date (str): Fim do período procurado (ISO). Vazio não filtra.
        active (str): "1" só ativos, "0" só desativados. Vazio mostra os dois.

    Returns:
        HTMLResponse | RedirectResponse: Redirecionamento ao evento ativo ou
            lista, que pode ser vazia.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event_id = request.session.get("event_id")
    if not show_all and permissions.can_register(event_id):
        return RedirectResponse(f"evento/{event_id}", status_code=303)
    # Coleta: ativos e excluídos numa leitura só.
    try:
        with closing(EventHandler()) as handler:
            events = [Event.from_row(row) for row in handler.list_summaries()]
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar os eventos.") from error
    # Manipulação: separa os grupos e aplica o mesmo filtro aos dois.
    filters, filter_error = EventFilters.parse(
        name=name, state=state, start_date=start_date, end_date=end_date, active=active
    )
    active_events = [event for event in events if event.is_active]
    inactive_events = [event for event in events if not event.is_active]
    # Ação: retira o aviso da sessão e renderiza.
    notice = request.session.pop("notice", None)
    return render_page(
        request,
        "query/event_query.html",
        {
            "query_type": "evento",
            "events": filters.apply(active_events),
            "total": len(active_events),
            "inactive_events": filters.apply(inactive_events),
            "inactive_total": len(inactive_events),
            "states": EventFilters.list_states(events),
            "filters": filters,
            "filter_chips": _filter_chips(filters),
            "filter_error": filter_error,
            "notice": notice,
        },
    )


@router.get(
    "/consulta/evento/{event_id}",
    response_class=HTMLResponse,
    name="query_event_detail",
)
def show_event(request: Request, event_id: EventId, edit: bool = False) -> HTMLResponse:
    """Exibe um evento a qualquer usuário, editável quando solicitado e permitido.

    Um evento desativado (IC_ATIVO = 0) abre só para leitura.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.
        edit (bool): Pede os campos editáveis. É ignorado sem permissão.

    Returns:
        HTMLResponse: Formulário preenchido.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(event_id)
    form = event_form_data()
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    notice = request.session.pop("notice", None)
    # Evento desativado fica só para leitura, qualquer que seja o perfil.
    is_active = event["IC_ATIVO"] == 1
    can_edit = is_active and permissions.can_edit(event_id)
    values = {
        **event_form_fields(event),
        **saved_action(event, request.session["fiscal_id"]),
        "is_active": is_active,
        "can_edit": can_edit,
        "can_delete": is_active and permissions.can_delete(event_id),
        "can_reactivate": not is_active and permissions.is_elevated,
        "read_only": not (edit and can_edit),
        "notice": notice,
    }
    context = _event_query_context(request, form, values)
    return render_page(request, "query/event_query_detail.html", context)


@router.post(
    "/consulta/evento/{event_id}", response_model=None, name="save_query_event"
)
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
            editar, 404 se o evento não for acessível, 409 se estiver
            desativado ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(event_id)
    if event["IC_ATIVO"] != 1:
        raise HTTPException(409, "O evento está desativado e não pode ser editado.")
    if not permissions.can_edit(event_id):
        raise HTTPException(403, "Seu perfil não permite editar este evento.")

    fiscal_id = request.session["fiscal_id"]
    registration = EventRegistration()
    try:
        registration.update(event, data, fiscal_id)
    except (RegistrationError, Error) as error:
        if isinstance(error, RegistrationError):
            message, municipality, unavailable = (
                str(error),
                error.municipality,
                error.unavailable,
            )
        else:
            logger.exception("Falha inesperada na edição de evento.")
            message = "Não foi possível salvar as alterações. Tente novamente."
            municipality, unavailable = None, True
        if registration.is_action_kept(data, event):
            action = saved_action(event, fiscal_id)
        else:
            action = recover_action(data, fiscal_id)
        values = {
            **data.model_dump(),
            **action,
            "event_id": event_id,
            "municipality": municipality,
            "error": message,
            "can_edit": True,
            "can_delete": permissions.can_delete(event_id),
        }
        context = _event_query_context(request, event_form_data(), values)
        return render_page(
            request,
            "query/event_query_detail.html",
            context,
            status_code=503 if unavailable else 400,
        )

    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Evento atualizado",
        "text": f"As alterações de {data.name.strip()} foram salvas.",
    }
    # Quem deixa a coordenação continua podendo consultar o evento.
    return RedirectResponse(str(event_id), status_code=303)


@router.post(
    "/consulta/evento/{event_id}/excluir", response_model=None, name="delete_event"
)
def delete_event(request: Request, event_id: EventId) -> RedirectResponse:
    """Exclui um evento, que continua gravado com IC_ATIVO = 0.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.

    Returns:
        RedirectResponse: Lista de eventos com o aviso de exclusão, ou o
            próprio evento com o motivo da recusa.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 sem permissão para
            excluir, 404 se o evento não existir, 409 se já estiver
            desativado ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(event_id)
    if event["IC_ATIVO"] != 1:
        raise HTTPException(409, "O evento já está desativado.")
    if not permissions.can_delete(event_id):
        raise HTTPException(403, "Seu perfil não permite excluir este evento.")

    try:
        EventRegistration().deactivate(event_id)
    except RegistrationError as error:
        request.session["notice"] = {
            "kind": "falha",
            "title": "O evento não foi excluído",
            "text": str(error),
        }
        return RedirectResponse(f"../{event_id}", status_code=303)
    except Error as error:
        logger.exception("Falha inesperada na exclusão de evento.")
        raise HTTPException(503, "Não foi possível excluir o evento.") from error

    if request.session.get("event_id") == event_id:
        request.session.pop("event_id")
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Evento excluído",
        "text": f"{event['NO_EVENTO']} foi excluído.",
    }
    return RedirectResponse("../../evento?all=1", status_code=303)


@router.post(
    "/consulta/evento/{event_id}/reativar",
    response_model=None,
    name="reactivate_event",
)
def reactivate_event(request: Request, event_id: EventId) -> RedirectResponse:
    """Reativa um evento desativado, se a ação de inspeção estiver livre.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.

    Returns:
        RedirectResponse: O próprio evento, com o aviso de reativação ou o
            motivo da recusa.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 fora dos modos
            Administrador e Desenvolvedor, 404 se o evento não existir, 409 se
            já estiver ativo ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(event_id)
    if event["IC_ATIVO"] == 1:
        raise HTTPException(409, "O evento já está ativo.")
    if not permissions.is_elevated:
        raise HTTPException(403, "Seu perfil não permite reativar este evento.")

    try:
        EventRegistration().reactivate(event)
    except RegistrationError as error:
        request.session["notice"] = {
            "kind": "falha",
            "title": "O evento não foi reativado",
            "text": str(error),
        }
    except Error as error:
        logger.exception("Falha inesperada na reativação de evento.")
        raise HTTPException(503, "Não foi possível reativar o evento.") from error
    else:
        request.session["notice"] = {
            "kind": "sucesso",
            "title": "Evento reativado",
            "text": f"{event['NO_EVENTO']} voltou a aceitar registros.",
        }
    return RedirectResponse(f"../{event_id}", status_code=303)


def _fetch_permissions(request: Request) -> EventPermissions:
    """Consulta a autorização vigente do fiscal da sessão.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        EventPermissions: Eventos e perfil em uso.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    permissions = UserSession().fetch_permissions(request)
    if permissions is None:
        raise HTTPException(503, "Não foi possível consultar o acesso aos eventos.")
    return permissions


def _load_event(event_id: int) -> DbRow:
    """Lê um evento para consulta, que é pública a todo usuário identificado.

    Args:
        event_id (int): Identificador do evento.

    Returns:
        DbRow: Evento com município e equipe, ativo ou desativado (`IC_ATIVO`).

    Raises:
        HTTPException: Com status 404 se o evento não existir ou 503 se o banco falhar.
    """
    try:
        with closing(EventHandler()) as handler:
            event = handler.get_event(event_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o evento.") from error
    if event is None:
        raise HTTPException(404, "Evento não encontrado.")
    return event


def _filter_chips(filters: EventFilters) -> list[dict[str, str]]:
    """Descreve os filtros aplicados, cada um com o endereço que o remove.

    Args:
        filters (EventFilters): Filtros válidos da lista.

    Returns:
        list[dict[str, str]]: `label` exibido e `query` (parâmetros da URL sem
            esse filtro). Vazia sem filtros.
    """
    # Chaves = parâmetros da URL; "0" (só desativados) é texto, logo verdadeiro.
    values = {
        "name": filters.name,
        "state": filters.state,
        "start_date": filters.start_date.isoformat() if filters.start_date else None,
        "end_date": filters.end_date.isoformat() if filters.end_date else None,
        "active": None if filters.active is None else str(int(filters.active)),
    }
    labels = {
        "name": f"Nome: {filters.name}",
        "state": f"Estado: {filters.state}",
        "active": "Só ativos" if filters.active else "Só desativados",
        "start_date": f"A partir de {filters.start_date:%d/%m/%Y}"
        if filters.start_date
        else "",
        "end_date": f"Até {filters.end_date:%d/%m/%Y}" if filters.end_date else "",
    }
    return [
        {
            "label": labels[key],
            "query": urlencode(
                {
                    "all": 1,
                    **{other: v for other, v in values.items() if v and other != key},
                }
            ),
        }
        for key, value in values.items()
        if value
    ]


def _event_query_context(request: Request, form: dict | None, values: dict) -> dict:
    """Manipulação: monta o contexto da página de detalhe do evento.

    Não lê o banco nem renderiza: recebe o que a rota já coletou.

    Args:
        request (Request): Requisição da rota, para os endereços de consulta.
        form (dict | None): Resultado de event_form_data; None numa página de
            erro em que o banco também falhou.
        values (dict): Valores dos campos, permissões e, se houver, `error`.

    Returns:
        dict: Contexto de query/event_query_detail.html.
    """
    return {
        "query_type": "evento",  # marca a opção ativa no menu
        **event_form_context(request, form),
        **values,
    }


# --- Teste e etiquetagem ---

TestId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get(
    "/consulta/teste-e-etiquetagem", response_class=HTMLResponse, name="query_tagging"
)
def show_tagging_query(request: Request) -> HTMLResponse:
    """Lista os testes do evento de trabalho, do mais recente ao mais antigo.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista de testes ou escolha do evento.
    """
    notice = request.session.pop("notice", None)
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = _tagging_query_context(work_event, notice)
    if context["work_event"]:
        try:
            with closing(TaggingHandler()) as handler:
                tests = handler.list_tests(context["work_event"]["ID_EVENTO"])
                kinds = {
                    row["CO_TIPO_EQUIPAMENTO"]: row["DE_TIPO_EQUIPAMENTO"]
                    for row in handler.list_equipment_types()
                }
        except Error:
            logger.exception("Falha ao listar os testes de etiquetagem.")
            context["form_unavailable"] = True
        else:
            context["tests"] = [
                {
                    **test,
                    "equipment_type": kinds.get(
                        test["CO_TIPO_EQUIPAMENTO"], test["CO_TIPO_EQUIPAMENTO"]
                    ),
                    "created_at": test["DH_CRIACAO"].astimezone(TIMEZONE),
                }
                for test in tests
            ]
    return render_page(request, "query/tagging_query.html", context)


@router.get(
    "/consulta/teste-e-etiquetagem/{test_id}",
    response_class=HTMLResponse,
    name="query_tagging_detail",
)
def show_tagging_test(
    request: Request, test_id: TestId, edit: bool = False
) -> HTMLResponse:
    """Mostra um teste do evento de trabalho, em leitura ou em edição.

    Só testes do evento de trabalho são abertos; ele já garante que o usuário
    é da equipe ou usa um modo elevado, e por isso pode editar.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        test_id (int): ID_TESTE_ETIQUETAGEM.
        edit (bool): Abre o formulário em edição.

    Returns:
        HTMLResponse: Detalhe do teste ou escolha do evento.

    Raises:
        HTTPException: Com status 404 se o teste não for do evento de trabalho.
    """
    notice = request.session.pop("notice", None)
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = _tagging_query_context(work_event, notice)
    if not context["work_event"]:
        return render_page(request, "query/tagging_query.html", context)
    test = _load_tagging_test(test_id, context["work_event"]["ID_EVENTO"])
    data = tagging_form_values(test)
    form = tagging_form_data(test["ID_EVENTO"], chosen_entity_id(data), test_id)
    context.update(
        _tagging_test_context(
            test, data, form, request.session.get("fiscal_id"), read_only=not edit
        )
    )
    return render_page(request, "query/tagging_query_detail.html", context)


@router.post(
    "/consulta/teste-e-etiquetagem/{test_id}",
    response_model=None,
    name="save_query_tagging",
)
def save_tagging_test(
    request: Request, test_id: TestId, data: Annotated[TaggingFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de um teste do evento de trabalho.

    Args:
        request (Request): Requisição com a sessão fiscal.
        test_id (int): ID_TESTE_ETIQUETAGEM.
        data (TaggingFormData): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro, ou o teste
            em leitura com o aviso de sucesso.

    Raises:
        HTTPException: Com status 403 sem evento de trabalho ou 404 se o
            teste não for desse evento.
    """
    notice = request.session.pop("notice", None)
    events = work_event_data(request)
    work_event = work_event_context(events, request.session.get("event_id"))
    context = _tagging_query_context(work_event, notice)
    if not context["work_event"]:
        raise HTTPException(403, "Escolha o evento de trabalho para editar o teste.")
    event_id = context["work_event"]["ID_EVENTO"]
    test = _load_tagging_test(test_id, event_id)
    # A mesma leitura do banco serve para validar e para reapresentar com erro.
    form = tagging_form_data(event_id, chosen_entity_id(data), test_id)
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    context.update(
        _tagging_test_context(
            test, data, form, request.session.get("fiscal_id"), read_only=False
        )
    )
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        TaggingRegistration().update(test_id, data, event_id, team, form["options"])
    except TaggingError as error:
        context["error"] = str(error)
        return render_page(
            request,
            "query/tagging_query_detail.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Teste atualizado",
        "text": "As alterações do teste foram gravadas.",
    }
    # O POST fica no mesmo endereço do detalhe.
    return RedirectResponse(str(test_id), status_code=303)


def _tagging_query_context(work_event: dict, notice: dict | None) -> dict:
    """Manipulação: monta o contexto comum às páginas de consulta de teste.

    Args:
        work_event (dict): Resultado de work_event_context.
        notice (dict | None): Aviso retirado da sessão.

    Returns:
        dict: Tipo da consulta, evento de trabalho, opções de escolha e aviso.
    """
    return {
        "query_type": "teste-e-etiquetagem",  # marca a opção ativa no menu
        "return_route": "query_tagging",  # para onde voltar ao escolher o evento
        "notice": notice,
        **work_event,
    }


def _load_tagging_test(test_id: int, event_id: int) -> DbRow:
    """Lê um teste e confere se ele é do evento de trabalho.

    Args:
        test_id (int): ID_TESTE_ETIQUETAGEM.
        event_id (int): Evento de trabalho.

    Returns:
        DbRow: Teste lido por TaggingHandler.get_test.

    Raises:
        HTTPException: Com status 404 se o teste não existir ou for de outro
            evento, ou 503 se o banco falhar.
    """
    try:
        with closing(TaggingHandler()) as handler:
            test = handler.get_test(test_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o teste.") from error
    if test is None or test["ID_EVENTO"] != event_id:
        raise HTTPException(404, "Teste não encontrado no evento de trabalho.")
    return test


def _tagging_test_context(
    test: DbRow,
    data: TaggingFormData,
    form: dict | None,
    fiscal_id: int | None,
    *,
    read_only: bool,
) -> dict:
    """Manipulação: monta a parte do contexto que mostra um teste gravado.

    Completa o contexto de _tagging_query_context; não lê o banco nem renderiza.

    Args:
        test (DbRow): Teste gravado, para o ID e o DH_CRIACAO.
        data (TaggingFormData): Valores a exibir: os gravados ou os enviados.
        form (dict | None): Resultado de tagging_form_data; None se o banco falhou.
        fiscal_id (int | None): Fiscal da sessão.
        read_only (bool): Mostra os campos desabilitados.

    Returns:
        dict: Chaves a juntar ao contexto de query/tagging_query_detail.html.
    """
    return {
        "test_id": test["ID_TESTE_ETIQUETAGEM"],
        "form": data,
        "read_only": read_only,
        "opened_at": test["DH_CRIACAO"].astimezone(TIMEZONE),
        **tagging_form_context(form, data, fiscal_id),
    }


# --- Incidente ---


@router.get("/consulta/incidente", response_class=HTMLResponse, name="query_issue")
def show_issue_query(request: Request) -> HTMLResponse:
    """Exibe a consulta de incidentes.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de consulta com incidentes selecionado.
    """
    return render_page(request, "query/issue_query.html", {"query_type": "incidente"})


# --- Emissão suspeita ---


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
        request, "query/emission_query.html", {"query_type": "emissao-suspeita"}
    )
