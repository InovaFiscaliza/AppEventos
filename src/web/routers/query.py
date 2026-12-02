"""Rotas do menu Consulta: evento, teste e etiquetagem, incidente e emissão suspeita."""

import logging
from contextlib import closing
from datetime import date
from decimal import Decimal
from typing import Annotated
from urllib.parse import urlencode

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
    EventFilters,
    EventFormData,
    EventPermissions,
    RegistrationError,
)
from src.modules.session.user_session import UserSession
from src.modules.tagging.models import TaggingError, TaggingFormData
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.tagging.tagging_registration import TaggingRegistration
from src.web.event_form import recover_action, render_event_form
from src.web.rendering import render_page
from src.web.tagging_form import TIMEZONE, tagging_form_data
from src.web.work_event import work_event_context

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
    return render_page(request, "shared/query_layout.html", {"query_type": ""})


# --- Evento ---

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


def _load_event(event_id: int) -> DbRow:
    """Lê um evento para consulta, que é pública a todo usuário identificado.

    Args:
        event_id (int): Identificador do evento.

    Returns:
        DbRow: Evento com município e equipe.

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


def _parse_filters(state: str, start_date: str, end_date: str) -> tuple[EventFilters, str | None]:
    """Converte os campos do filtro da lista de eventos.

    Args:
        state (str): Sigla da UF, ou texto vazio.
        start_date (str): Data inicial em formato ISO, ou texto vazio.
        end_date (str): Data final em formato ISO, ou texto vazio.

    Returns:
        tuple[EventFilters, str | None]: Filtros válidos e a mensagem do
            problema encontrado, se houver. Uma data inválida é ignorada.
    """
    dates = []
    error = None
    for value in (start_date, end_date):
        try:
            dates.append(date.fromisoformat(value) if value else None)
        except ValueError:
            dates.append(None)
            error = "Informe as datas no formato dd/mm/aaaa."
    start, end = dates
    if start and end and start > end:
        error = "A data inicial do filtro é posterior à final."
    return EventFilters(state.strip().upper() or None, start, end), error


def _filter_chips(filters: EventFilters) -> list[dict[str, str]]:
    """Descreve os filtros aplicados, cada um com o endereço que o remove.

    Args:
        filters (EventFilters): Filtros válidos da lista.

    Returns:
        list[dict[str, str]]: `label` exibido e `query` (parâmetros da URL sem
            esse filtro). Vazia sem filtros.
    """
    values = {
        "state": filters.state,
        "start_date": filters.start_date.isoformat() if filters.start_date else None,
        "end_date": filters.end_date.isoformat() if filters.end_date else None,
    }
    labels = {
        "state": f"Estado: {filters.state}",
        "start_date": f"A partir de {filters.start_date:%d/%m/%Y}" if filters.start_date else "",
        "end_date": f"Até {filters.end_date:%d/%m/%Y}" if filters.end_date else "",
    }
    return [
        {
            "label": labels[key],
            "query": urlencode(
                {"all": 1, **{other: v for other, v in values.items() if v and other != key}}
            ),
        }
        for key, value in values.items() if value
    ]


@router.get("/consulta/evento", response_model=None, name="query_event")
def list_events(
    request: Request,
    show_all: Annotated[bool, Query(alias="all")] = False,
    state: Annotated[str, Query(max_length=2)] = "",
    start_date: Annotated[str, Query(max_length=10)] = "",
    end_date: Annotated[str, Query(max_length=10)] = "",
) -> HTMLResponse | RedirectResponse:
    """Abre o evento de trabalho do cabeçalho ou lista os eventos, com filtros.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        show_all (bool): Exibe a lista mesmo com um evento selecionado. Vem do
            parâmetro `all` da URL.
        state (str): UF do município do evento. Vazio não filtra.
        start_date (str): Início do período procurado (ISO). Vazio não filtra.
        end_date (str): Fim do período procurado (ISO). Vazio não filtra.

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
    try:
        summaries = EventSummary().summarize()
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar os eventos.") from error
    filters, filter_error = _parse_filters(state, start_date, end_date)
    return render_page(request, "query/event_query.html", {
        "query_type": "evento",
        "events": EventSummary.filter(summaries, filters),
        "total": len(summaries),
        "states": EventSummary.list_states(summaries),
        "filters": filters,
        "filter_chips": _filter_chips(filters),
        "filter_error": filter_error,
        "notice": request.session.pop("notice", None),
    })


@router.get("/consulta/evento/{event_id}", response_class=HTMLResponse, name="query_event_detail")
def show_event(request: Request, event_id: EventId, edit: bool = False) -> HTMLResponse:
    """Exibe um evento a qualquer usuário, editável quando solicitado e permitido.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.
        edit (bool): Pede os campos editáveis. É ignorado sem permissão.

    Returns:
        HTMLResponse: Formulário preenchido.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(event_id)
    can_edit = permissions.can_edit(event_id)
    return render_event_form(request, {
        **_event_fields(event, request.session["fiscal_id"]),
        "can_edit": can_edit,
        "can_delete": permissions.can_delete(event_id),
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
    event = _load_event(event_id)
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
            "can_delete": permissions.can_delete(event_id),
        }
        return render_event_form(
            request, context, page="query", status_code=503 if unavailable else 400
        )

    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Evento atualizado",
        "text": f"As alterações de {data.name.strip()} foram salvas.",
    }
    # Quem deixa a coordenação continua podendo consultar o evento.
    return RedirectResponse(str(event_id), status_code=303)


@router.post("/consulta/evento/{event_id}/excluir", response_model=None, name="delete_event")
def delete_event(request: Request, event_id: EventId) -> RedirectResponse:
    """Exclui um evento e sua equipe.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.

    Returns:
        RedirectResponse: Lista de eventos com o aviso de exclusão, ou o
            próprio evento com o motivo da recusa.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 sem permissão para
            excluir, 404 se o evento não existir ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(event_id)
    if not permissions.can_delete(event_id):
        raise HTTPException(403, "Seu perfil não permite excluir este evento.")

    try:
        EventRegistration().delete(event_id)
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


# --- Teste e etiquetagem ---

TestId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get("/consulta/teste-e-etiquetagem", response_class=HTMLResponse, name="query_tagging")

def show_tagging_query(request: Request) -> HTMLResponse:
    """Lista os testes do evento de trabalho, do mais recente ao mais antigo.

    Sem evento de trabalho, a página pede que o usuário escolha um.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista de testes ou escolha do evento.
    """
    context = _tagging_query_context(request, "query_tagging")
    if context["work_event"]:
        try:
            with closing(TaggingHandler()) as handler:
                tests = handler.list_tests(context["work_event"]["ID_EVENTO"])
                kinds = {row["code"]: row["label"] for row in handler.list_options()["equipment_types"]}
        except Error:
            logger.exception("Falha ao listar os testes de etiquetagem.")
            context["form_unavailable"] = True
        else:
            context["tests"] = [
                {
                    **test,
                    "equipment_type": kinds.get(test["CO_TIPO_EQUIPAMENTO"], test["CO_TIPO_EQUIPAMENTO"]),
                    "created_at": test["DH_CRIACAO"].astimezone(TIMEZONE),
                }
                for test in tests
            ]
    return render_page(request, "query/tagging_query.html", context)


@router.get(
    "/consulta/teste-e-etiquetagem/{test_id}", response_class=HTMLResponse, name="query_tagging_detail"
)
def show_tagging_test(request: Request, test_id: TestId, edit: bool = False) -> HTMLResponse:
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
    context = _tagging_query_context(request, "query_tagging")
    if not context["work_event"]:
        return render_page(request, "query/tagging_query.html", context)
    test = _load_tagging_test(test_id, context["work_event"]["ID_EVENTO"])
    return _render_tagging_test(request, context, test, _tagging_form_values(test), read_only=not edit)


@router.post("/consulta/teste-e-etiquetagem/{test_id}", response_model=None, name="save_query_tagging")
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
    context = _tagging_query_context(request, "query_tagging")
    if not context["work_event"]:
        raise HTTPException(403, "Escolha o evento de trabalho para editar o teste.")
    event_id = context["work_event"]["ID_EVENTO"]
    test = _load_tagging_test(test_id, event_id)
    form = tagging_form_data(request, event_id, data)
    if form.get("form_unavailable"):
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    team = [fiscal["ID_FISCAL"] for fiscal in form["team"]]
    try:
        TaggingRegistration().update(test_id, data, event_id, team, form["options"])
    except TaggingError as error:
        context["error"] = str(error)
        status_code = 503 if error.unavailable else 400
        return _render_tagging_test(request, context, test, data, read_only=False, status_code=status_code)
    request.session["notice"] = {
        "kind": "sucesso", "title": "Teste atualizado", "text": "As alterações do teste foram gravadas.",
    }
    # O POST fica no mesmo endereço do detalhe.
    return RedirectResponse(str(test_id), status_code=303)


def _tagging_query_context(request: Request, return_route: str) -> dict:
    """Monta o contexto comum às páginas de consulta de teste.

    Args:
        request (Request): Requisição com a sessão fiscal.
        return_route (str): Página para onde volta a escolha do evento.

    Returns:
        dict: Tipo da consulta, evento de trabalho e opções de escolha.
    """
    return {
        "query_type": "teste-e-etiquetagem",
        "return_route": return_route,
        "notice": request.session.pop("notice", None),
        **work_event_context(request),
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


def _tagging_form_values(test: DbRow) -> TaggingFormData:
    """Converte o teste gravado nos valores do formulário.

    Args:
        test (DbRow): Teste lido por TaggingHandler.get_test.

    Returns:
        TaggingFormData: Valores no formato que o formulário envia.
    """
    def number(value: Decimal) -> str:
        # 12.500 aparece como 12.5, como foi digitado.
        return f"{value.normalize():f}"

    frequencies = test["FREQUENCIAS"]
    return TaggingFormData(
        location=test["DE_LOCAL"],
        fiscal_ids=[str(fiscal) for fiscal in test["FISCAIS"]],
        entity_id=str(test["ID_ENTIDADE"]),
        equipment_type=test["DE_TIPO_EQUIPAMENTO"] or "",
        quantity=str(test["QT_EQUIPAMENTO"]),
        type_approved=str(test["IC_EQUIPAMENTO_HOMOLOGADO"]),
        license=test["CO_LICENCA"],
        permission=test["CO_PERMISSAO"],
        labels=list(test["ETIQUETAS"]),
        frequencies=[number(row["VR_FREQUENCIA_MHZ"]) for row in frequencies],
        bandwidths=[number(row["VR_LARGURA_KHZ"]) for row in frequencies],
        classifications=[row["DE_CLASSIFICACAO"] for row in frequencies],
        notes=test["TX_OBSERVACAO"] or "",
    )


def _render_tagging_test(
    request: Request, context: dict, test: DbRow, data: TaggingFormData,
    *, read_only: bool, status_code: int = 200,
) -> HTMLResponse:
    """Monta a página de detalhe do teste com o formulário compartilhado.

    Args:
        request (Request): Requisição com a sessão fiscal.
        context (dict): Contexto de _tagging_query_context, talvez com `error`.
        test (DbRow): Teste gravado, para o ID e o DH_CRIACAO.
        data (TaggingFormData): Valores a exibir.
        read_only (bool): Mostra os campos desabilitados.
        status_code (int): Status HTTP da resposta.

    Returns:
        HTMLResponse: Página de detalhe.
    """
    test_id = test["ID_TESTE_ETIQUETAGEM"]
    context.update({
        "test_id": test_id,
        "form": data,
        "read_only": read_only,
        "opened_at": test["DH_CRIACAO"].astimezone(TIMEZONE),
        **tagging_form_data(request, test["ID_EVENTO"], data),
    })
    return render_page(request, "query/tagging_query_detail.html", context, status_code=status_code)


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

@router.get("/consulta/emissao-suspeita", response_class=HTMLResponse, name="query_suspicious_emission")

def show_emission_query(request: Request) -> HTMLResponse:
    """Exibe a consulta de emissões suspeitas.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Menu de consulta com emissões suspeitas selecionado.
    """
    return render_page(request, "query/emission_query.html", {"query_type": "emissao-suspeita"})
