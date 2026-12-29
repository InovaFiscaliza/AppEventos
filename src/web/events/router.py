"""Páginas de cadastro e de consulta de evento."""

import logging
from contextlib import closing
from posixpath import dirname, relpath
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_access import EventAccess
from src.modules.events.event_filters import EventFilters
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import (
    DEFAULT_ROLE,
    MAX_NAME_LENGTH,
    EventError,
    EventFormData,
    EventSummary,
)
from src.modules.events.team_suggestion import TeamSuggestion
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.session.user_session import UserSession
from src.utils import efiscaliza_api
from src.web.common.access import fetch_permissions
from src.web.common.notices import notify
from src.web.common.parameters import OptionalQueryId, PathId, QueryId
from src.web.events.event_detail import (
    deny_event_creation,
    event_detail_context,
    event_detail_flags,
    event_query_context,
    label_batch_values,
    load_event,
)
from src.web.events.event_form import (
    event_form_context,
    event_form_data,
    recover_action,
    saved_action,
)
from src.web.events.event_overview import event_overview
from src.web.events.label_images import LabelImages
from src.web.layout.rendering import render_page

logger = logging.getLogger(__name__)
# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])


@router.get("/cadastro/evento", response_class=HTMLResponse, name="registration_event")
def choose_event_registration(request: Request) -> HTMLResponse:
    """Pergunta se o cadastro é de um evento ou de um grupo de eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Escolha do cadastro ou, para quem não pode cadastrar, a
            explicação com status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se as permissões não puderem ser lidas.
    """
    if denied := deny_event_creation(request):
        return denied
    notice = request.session.pop("notice", None)
    return render_page(
        request,
        "events/event_reg_choice.html",
        {"registration_type": "evento", "notice": notice},
    )


@router.get("/eventos/novo", response_class=HTMLResponse, name="new_event")
def new_event(request: Request) -> HTMLResponse:
    """Exibe o formulário de criação de evento.

    Args:
        request (Request): Requisição usada para renderizar o template.

    Returns:
        HTMLResponse: Formulário com os fiscais cadastrados ou, para quem não
            pode cadastrar, a explicação com status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se o banco falhar.
    """
    if denied := deny_event_creation(request):
        return denied
    form = event_form_data(with_batches=True)
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    context = _event_registration_context(request, form, {})
    return render_page(request, "events/event_reg.html", context)


@router.get("/eventos/municipio", name="lookup_municipality")
def lookup_municipality(
    latitude: float = Query(ge=-90, le=90),
    longitude: float = Query(ge=-180, le=180),
) -> dict[str, int | str] | None:
    """Consulta o município cadastrado para o ponto informado.

    Args:
        latitude (float): Latitude em graus decimais, de -90 a 90.
        longitude (float): Longitude em graus decimais, de -180 a 180.

    Returns:
        dict[str, int | str] | None: `code` (IBGE), `name` e `state` (UF) de uma
            correspondência única, ou None quando o ponto não puder ser
            associado a um município.

    Raises:
        HTTPException: Com status 503 se a consulta ao Ibama falhar.
    """
    try:
        return EventRegistration().identify_municipality(latitude, longitude)
    except RuntimeError as error:
        raise HTTPException(503, "Consulta de município indisponível.") from error


@router.get("/eventos/acao-fiscalizacao", name="lookup_inspection_action")
def lookup_inspection_action(
    request: Request,
    code: QueryId,
    event_id: OptionalQueryId = None,
) -> dict:
    """Valida o código da ação e sugere os dados do evento.

    Args:
        request (Request): Requisição usada para identificar o fiscal da sessão.
        code (int): Código numérico informado no formulário.
        event_id (int | None): Evento em edição, que pode manter a própria ação.

    Returns:
        dict: Identificador textual, comprovante da consulta, nome, datas, IDs
            locais sugeridos, nomes dos fiscais ainda não cadastrados e indicação
            de fiscais da ação que ficaram de fora.

    Raises:
        HTTPException: Com status 409 se a ação já pertencer a outro evento,
            com `message` e `query_url` (consulta desse evento) em `detail`;
            404 se ela não existir ou 503 se a integração ou o banco falhar.
    """
    try:
        # A ação já cadastrada é recusada sem depender do eFiscaliza.
        duplicate, duplicate_id = EventRegistration().describe_registered_action(
            code, event_id
        )
    except Error as error:
        raise HTTPException(
            503, "Não foi possível consultar a ação no banco de dados."
        ) from error
    if duplicate:
        raise HTTPException(
            409,
            {
                "message": duplicate,
                "query_url": relpath(
                    request.app.url_path_for(
                        "query_event_detail", event_id=duplicate_id
                    ),
                    start=dirname(request.scope["route"].path),
                ),
            },
        )
    try:
        action = efiscaliza_api.fetch_action(code)
        if action is None:
            raise HTTPException(
                404, "Nenhuma ação de inspeção encontrada para esse código."
            )
        with closing(FiscalHandler()) as handler:
            fiscais = handler.list_fiscais_for_event()
        team = TeamSuggestion().suggest(action, fiscais)
    except (Error, RuntimeError) as error:
        raise HTTPException(
            503, "Não foi possível consultar a ação no eFiscaliza."
        ) from error
    return {
        "identifier": action.identifier,
        "receipt": ActionReceipt().issue(
            code, action.identifier, request.session.get("fiscal_id")
        ),
        "name": action.name[:MAX_NAME_LENGTH],
        # Formato ISO, o mesmo aceito pelos campos de data do formulário.
        "start_date": action.start_date.isoformat() if action.start_date else None,
        "end_date": action.end_date.isoformat() if action.end_date else None,
        "responsible": team.responsible_id,
        "participants": list(team.participant_ids),
        # Fiscais sem cadastro local, gravados só quando o evento for salvo.
        "new_responsible": team.new_responsible,
        "new_participants": list(team.new_participants),
        # Homônimos locais e ações com vários responsáveis ficam para o usuário.
        "incomplete_team": team.is_incomplete,
    }


@router.post("/eventos/novo", name="save_event", response_model=None)
def save_event(
    request: Request, data: Annotated[EventFormData, Form()], images: LabelImages
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o evento e os vínculos da equipe de fiscalização.

    Só o modo Administrador ou Desenvolvedor cadastra, e a permissão é conferida
    de novo aqui. O evento e a equipe são gravados em uma única transação.

    Args:
        request (Request): Requisição usada para renderizar erros no formulário.
        data (EventFormData): Campos enviados pelo formulário.
        images (dict[str, bytes]): Arquivos das etiquetas.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com os valores e o erro
            encontrado, ou redirecionamento à página inicial, que exibe o
            aviso de sucesso. O evento criado passa a ser o de trabalho quando
            o usuário puder registrar nele. Sem permissão, a explicação com
            status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se as permissões não puderem ser lidas.
    """
    if denied := deny_event_creation(request):
        return denied
    fiscal_id = request.session["fiscal_id"]
    try:
        event_id = EventRegistration().register(data, fiscal_id, images)
    except EventError as error:
        values = {
            **data.model_dump(),
            "label_data": data,
            **recover_action(data, fiscal_id),
            "name": data.name.strip(),
            "municipality": error.municipality,
            "error": str(error),
        }
        context = _event_registration_context(
            request, event_form_data(with_batches=True), values
        )
        return render_page(
            request,
            "events/event_reg.html",
            context,
            status_code=503 if error.unavailable else 400,
        )
    except (Error, RuntimeError):
        logger.exception("Falha inesperada no cadastro de evento.")
        values = {
            **data.model_dump(),
            "label_data": data,
            **recover_action(data, fiscal_id),
            "error": "Não foi possível concluir o cadastro. Tente novamente.",
        }
        context = _event_registration_context(
            request, event_form_data(with_batches=True), values
        )
        return render_page(request, "events/event_reg.html", context, status_code=503)

    _select_new_event(request, fiscal_id, event_id)
    notify(
        request,
        "Evento cadastrado",
        f"{data.name.strip()} foi cadastrado com sucesso.",
        offer_new=True,
    )
    is_chosen = request.session.get("event_id") == event_id
    # Relativo a /eventos/novo: a página do evento ou, sem poder abri-la, o Início.
    return RedirectResponse(str(event_id) if is_chosen else "../", status_code=303)


# O conversor int deixa /eventos/novo e as buscas acima fora desta rota.
@router.get("/eventos/{event_id:int}", response_model=None, name="event_page")
def show_event_page(
    request: Request, event_id: PathId
) -> HTMLResponse | RedirectResponse:
    """Exibe a página de um evento ativo, que passa a ser o escolhido.

    Quem define o evento é o endereço: o Voltar e o Avançar do navegador trocam
    a página e o evento escolhido juntos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.

    Returns:
        HTMLResponse | RedirectResponse: Página do evento ou, se ele estiver
            desativado, redirecionamento à ficha dele.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if not fetch_permissions(request).can_view(event_id):
        return RedirectResponse(f"../consulta/evento/{event_id}", status_code=303)
    if request.session.get("event_id") != event_id:
        request.session["event_id"] = event_id
    context = {
        "overview": event_overview(event_id),
        "notice": request.session.pop("notice", None),
    }
    return render_page(request, "events/event_overview.html", context)


@router.get("/consulta/evento", response_class=RedirectResponse, name="query_event")
def show_event_query() -> RedirectResponse:
    """Leva o endereço antigo da consulta à página inicial, onde o evento é escolhido.

    Args:
        None.

    Returns:
        RedirectResponse: Redirecionamento à página inicial.
    """
    # Relativo: funciona também atrás do proxy.
    return RedirectResponse("../", status_code=303)


@router.get("/consulta/evento/lista", response_model=None, name="query_event_list")
def list_events(
    request: Request,
    name: Annotated[str, Query(max_length=200)] = "",
    state: Annotated[str, Query(max_length=2)] = "",
    start_date: Annotated[str, Query(max_length=10)] = "",
    end_date: Annotated[str, Query(max_length=10)] = "",
    active: Annotated[str, Query(max_length=1)] = "",
    group: Annotated[str, Query(max_length=200)] = "",
) -> HTMLResponse:
    """Lista os eventos, com filtros, mesmo com um evento de trabalho selecionado.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        name (str): Trecho do nome do evento. Vazio não filtra.
        state (str): UF do município do evento. Vazio não filtra.
        start_date (str): Início do período procurado (ISO). Vazio não filtra.
        end_date (str): Fim do período procurado (ISO). Vazio não filtra.
        active (str): "1" só ativos, "0" só desativados. Vazio mostra os dois.
        group (str): Trecho do nome do grupo de eventos. Vazio não filtra.

    Returns:
        HTMLResponse: Lista, que pode ser vazia.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    fetch_permissions(request)
    # Coleta: ativos e excluídos numa leitura só.
    try:
        with closing(EventHandler()) as handler:
            events = [EventSummary.from_row(row) for row in handler.list_summaries()]
            groups = handler.list_event_groups()
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar os eventos.") from error
    # Manipulação: separa os grupos e aplica o mesmo filtro aos dois.
    filters, filter_error = EventFilters.parse(
        name=name,
        state=state,
        start_date=start_date,
        end_date=end_date,
        active=active,
        group=group,
    )
    group_names = {item.id: item.name for item in groups}
    active_events = [event for event in events if event.is_active]
    inactive_events = [event for event in events if not event.is_active]
    # Ação: retira o aviso da sessão e renderiza.
    notice = request.session.pop("notice", None)
    return render_page(
        request,
        "events/event_query.html",
        {
            "query_type": "evento",
            "events": filters.apply(active_events, group_names),
            "total": len(active_events),
            "inactive_events": filters.apply(inactive_events, group_names),
            "inactive_total": len(inactive_events),
            "states": EventFilters.list_states(events),
            "group_names": group_names,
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
def show_event(request: Request, event_id: PathId, edit: bool = False) -> HTMLResponse:
    """Exibe um evento a qualquer usuário, editável quando solicitado e permitido.

    Um evento desativado (IC_ATIVO = 0) abre só para leitura.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.
        edit (bool): Pede os campos editáveis. É ignorado sem permissão.

    Returns:
        HTMLResponse: Formulário preenchido.
    """
    permissions = fetch_permissions(request)
    event = load_event(event_id)
    can_edit = event["IC_ATIVO"] == 1 and permissions.can_edit(event_id)
    context = event_detail_context(
        request,
        event,
        permissions,
        read_only=not (edit and can_edit),
        notice=request.session.pop("notice", None),
    )
    return render_page(request, "events/event_query_detail.html", context)


@router.post(
    "/consulta/evento/{event_id}", response_model=None, name="save_query_event"
)
def save_event_changes(
    request: Request,
    event_id: PathId,
    data: Annotated[EventFormData, Form()],
    images: LabelImages,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de um evento.

    A permissão é conferida de novo, pois o formulário não é confiável.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.
        data (EventFormData): Campos enviados pelo formulário.
        images (dict[str, bytes]): Arquivos das etiquetas.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro encontrado, ou
            redirecionamento à consulta, que exibe o aviso de sucesso.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 sem permissão para
            editar, 404 se o evento não for acessível, 409 se estiver
            desativado ou 503 se o banco falhar.
    """
    permissions = fetch_permissions(request)
    event = load_event(event_id)
    if event["IC_ATIVO"] != 1:
        raise HTTPException(409, "O evento está desativado e não pode ser editado.")
    if not permissions.can_edit(event_id):
        raise HTTPException(403, "Seu perfil não permite editar este evento.")

    fiscal_id = request.session["fiscal_id"]
    can_manage_labels = permissions.can_manage_label_batches()
    registration = EventRegistration()
    try:
        registration.update(
            event, data, fiscal_id, images, can_manage_labels=can_manage_labels
        )
    except (EventError, Error) as error:
        if isinstance(error, EventError):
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
        labels = label_batch_values(event)
        # A etiqueta do evento que não veio no formulário, como com o teste em Não,
        # não foi desmarcada: volta marcada.
        labels["linked_batch_ids"] = data.linked_batch_ids + [
            batch_id
            for batch_id in labels["linked_batch_ids"]
            if batch_id not in data.own_batch_ids
        ]
        values = {
            **data.model_dump(),
            **action,
            **event_detail_flags(event, permissions),
            **labels,
            "label_data": data,
            "event_id": event_id,
            "municipality": municipality,
            "error": message,
        }
        form = event_form_data(with_batches=can_manage_labels)
        context = event_query_context(request, form, values)
        return render_page(
            request,
            "events/event_query_detail.html",
            context,
            status_code=503 if unavailable else 400,
        )

    notify(
        request,
        "Evento atualizado",
        f"As alterações de {data.name.strip()} foram salvas.",
    )
    # Quem deixa a coordenação continua podendo consultar o evento.
    is_chosen = request.session.get("event_id") == event_id
    # O evento escolhido tem a própria página; os demais voltam à ficha.
    url = f"../../eventos/{event_id}" if is_chosen else str(event_id)
    return RedirectResponse(url, status_code=303)


@router.post(
    "/consulta/evento/{event_id}/excluir", response_model=None, name="delete_event"
)
def delete_event(request: Request, event_id: PathId) -> RedirectResponse:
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
    permissions = fetch_permissions(request)
    event = load_event(event_id)
    if event["IC_ATIVO"] != 1:
        raise HTTPException(409, "O evento já está desativado.")
    if not permissions.can_delete(event_id):
        raise HTTPException(403, "Seu perfil não permite excluir este evento.")

    try:
        EventRegistration().deactivate(event_id)
    except EventError as error:
        notify(request, "O evento não foi excluído", str(error), kind="falha")
        return RedirectResponse(f"../{event_id}", status_code=303)
    except Error as error:
        logger.exception("Falha inesperada na exclusão de evento.")
        raise HTTPException(503, "Não foi possível excluir o evento.") from error

    if request.session.get("event_id") == event_id:
        request.session.pop("event_id")
    notify(request, "Evento excluído", f"{event['NO_EVENTO']} foi excluído.")
    return RedirectResponse("../lista", status_code=303)


@router.post(
    "/consulta/evento/{event_id}/reativar",
    response_model=None,
    name="reactivate_event",
)
def reactivate_event(request: Request, event_id: PathId) -> RedirectResponse:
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
    permissions = fetch_permissions(request)
    event = load_event(event_id)
    if event["IC_ATIVO"] == 1:
        raise HTTPException(409, "O evento já está ativo.")
    if not permissions.is_elevated:
        raise HTTPException(403, "Seu perfil não permite reativar este evento.")

    try:
        EventRegistration().reactivate(event)
    except EventError as error:
        notify(request, "O evento não foi reativado", str(error), kind="falha")
    except Error as error:
        logger.exception("Falha inesperada na reativação de evento.")
        raise HTTPException(503, "Não foi possível reativar o evento.") from error
    else:
        notify(
            request,
            "Evento reativado",
            f"{event['NO_EVENTO']} voltou a aceitar registros.",
        )
    return RedirectResponse(f"../{event_id}", status_code=303)


def _event_registration_context(
    request: Request, form: dict | None, values: dict
) -> dict:
    """Manipulação: monta o contexto da página de cadastro de evento.

    Não lê o banco nem renderiza: recebe o que a rota já coletou.

    Args:
        request (Request): Requisição da rota, para os endereços de consulta.
        form (dict | None): Resultado de event_form_data; None numa página de
            erro em que o banco também falhou.
        values (dict): Valores dos campos e `error`; vazio num formulário novo.

    Returns:
        dict: Contexto de events/event_reg.html.
    """
    return {
        "registration_type": "evento",  # marca a opção ativa no menu
        # O seletor do cabeçalho fica travado: o evento ainda não existe.
        "event_selector_label": "Novo evento",
        **event_form_context(request, form),
        **values,
    }


def _select_new_event(request: Request, fiscal_id: int, event_id: int) -> None:
    """Torna o evento recém-criado o evento de trabalho, se permitido.

    O cadastro já foi gravado, por isso uma falha na consulta apenas mantém a
    seleção anterior.

    Args:
        request (Request): Requisição com a sessão do fiscal.
        fiscal_id (int): Fiscal da sessão.
        event_id (int): Evento cadastrado.

    Returns:
        None.
    """
    try:
        permissions = EventAccess().fetch(
            fiscal_id, request.session.get("active_role", DEFAULT_ROLE)
        )
    except Error:
        logger.exception("Falha ao selecionar o evento cadastrado.")
        return
    if permissions.can_register(event_id):
        request.session["event_id"] = event_id


def _filter_chips(filters: EventFilters) -> list[dict[str, str]]:
    """Descreve os filtros aplicados, cada um com o endereço que o remove.

    Args:
        filters (EventFilters): Filtros válidos da lista.

    Returns:
        list[dict[str, str]]: `label` exibido e `query` (parâmetros da URL sem
            esse filtro), que pode ser vazio. Vazia sem filtros.
    """
    # Chaves = parâmetros da URL; "0" (só desativados) é texto, logo verdadeiro.
    values = {
        "name": filters.name,
        "state": filters.state,
        "start_date": filters.start_date.isoformat() if filters.start_date else None,
        "end_date": filters.end_date.isoformat() if filters.end_date else None,
        "active": None if filters.active is None else str(int(filters.active)),
        "group": filters.group,
    }
    labels = {
        "name": f"Nome: {filters.name}",
        "state": f"Estado: {filters.state}",
        "group": f"Grupo: {filters.group}",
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
                {other: v for other, v in values.items() if v and other != key}
            ),
        }
        for key, value in values.items()
        if value
    ]
