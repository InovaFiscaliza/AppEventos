"""Rotas de evento e grupo de eventos: cadastro, consulta, lotes e arte das etiquetas."""

import logging
from base64 import b64encode
from contextlib import closing
from posixpath import dirname, relpath
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.arts.label_identity import LabelIdentity
from src.modules.arts.models import ArtError
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_access import EventAccess
from src.modules.events.event_filters import EventFilters
from src.modules.events.event_group_registration import EventGroupRegistration
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import (
    DEFAULT_ROLE,
    MAX_NAME_LENGTH,
    EventError,
    EventFormData,
    EventGroup,
    EventGroupEditData,
    EventGroupFormData,
    EventPermissions,
    EventSummary,
)
from src.modules.events.team_suggestion import TeamSuggestion
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.session.user_session import UserSession
from src.modules.tagging.label_art_registration import LabelArtRegistration
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_batch_registration import LabelBatchRegistration
from src.modules.tagging.models import (
    MAX_BATCH_CODE_LENGTH,
    LabelBatch,
    LabelBatchFormData,
    TaggingError,
)
from src.utils import efiscaliza_api
from src.web.events.event_form import (
    event_form_context,
    event_form_data,
    event_form_fields,
    recover_action,
    saved_action,
)
from src.web.events.label_images import read_label_images
from src.web.layout.rendering import render_page

logger = logging.getLogger(__name__)
# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])
# Arquivos de etiqueta enviados com os formulários, pelo nome do campo.
LabelImages = Annotated[dict[str, bytes], Depends(read_label_images)]


# --- Cadastro de evento e grupo de eventos ---

# Contexto de event_gate.html para quem não pode cadastrar.
_DENIED = {"registration_type": "evento", "creation_denied": True}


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
    if status := _event_creation_status(request):
        return render_page(
            request, "events/event_gate.html", _DENIED, status_code=status
        )
    notice = request.session.pop("notice", None)
    return render_page(
        request,
        "events/event_reg_choice.html",
        {"registration_type": "evento", "notice": notice},
    )


@router.get(
    "/cadastro/grupo-de-eventos", response_class=HTMLResponse, name="new_event_group"
)
def new_event_group(request: Request) -> HTMLResponse:
    """Exibe o formulário de criação de um grupo de eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Formulário vazio ou, para quem não pode cadastrar, a
            explicação com status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se as permissões não puderem ser lidas.
    """
    if status := _event_creation_status(request):
        return render_page(
            request, "events/event_gate.html", _DENIED, status_code=status
        )
    return render_page(
        request,
        "events/event_group_reg.html",
        {
            "registration_type": "evento",
            "form": EventGroupFormData(),
        },
    )


@router.post("/cadastro/grupo-de-eventos", response_model=None, name="save_event_group")
def save_event_group(
    request: Request,
    data: Annotated[EventGroupFormData, Form()],
    images: LabelImages,
) -> HTMLResponse | RedirectResponse:
    """Valida e grava um grupo de eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        data (EventGroupFormData): Campos enviados pelo formulário.
        images (dict[str, bytes]): Arquivos das etiquetas.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com os valores e o erro
            encontrado, ou redirecionamento à escolha do cadastro, que exibe o
            aviso de sucesso. Sem permissão, a explicação com status 401 ou 403.

    Raises:
        HTTPException: Com status 503 se as permissões não puderem ser lidas.
    """
    if status := _event_creation_status(request):
        return render_page(
            request, "events/event_gate.html", _DENIED, status_code=status
        )
    try:
        group = EventGroupRegistration().register(data, images)
    except EventError as error:
        return render_page(
            request,
            "events/event_group_reg.html",
            {
                "registration_type": "evento",
                "form": data,
                "error": str(error),
            },
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Grupo cadastrado",
        "text": f"{group.name} já pode ser escolhido no cadastro dos eventos dele.",
    }
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse("evento", status_code=303)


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
    if status := _event_creation_status(request):
        return render_page(
            request, "events/event_gate.html", _DENIED, status_code=status
        )
    form = event_form_data()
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
    code: int = Query(ge=1, le=2_147_483_647),
    event_id: int | None = Query(None, ge=1, le=2_147_483_647),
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
    if status := _event_creation_status(request):
        return render_page(
            request, "events/event_gate.html", _DENIED, status_code=status
        )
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
        context = _event_registration_context(request, event_form_data(), values)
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
        context = _event_registration_context(request, event_form_data(), values)
        return render_page(request, "events/event_reg.html", context, status_code=503)

    _select_new_event(request, fiscal_id, event_id)
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Evento cadastrado",
        "text": f"{data.name.strip()} foi cadastrado com sucesso.",
        "offer_new": True,
    }
    # /eventos/novo fica um nível abaixo da raiz pública.
    return RedirectResponse(url="../", status_code=303)


@router.post(
    "/cadastro/etiquetas/previa", response_class=HTMLResponse, name="preview_label"
)
def preview_label(
    request: Request,
    images: LabelImages,
    identity: Annotated[str, Form(max_length=10_000)] = "",
    code: Annotated[str, Form(max_length=MAX_BATCH_CODE_LENGTH)] = "",
    number: Annotated[str, Form(pattern=r"^[0-9]{1,10}$")] = "00001",
    is_forbidden: Annotated[bool, Form()] = False,
) -> HTMLResponse:
    """Desenha uma etiqueta com a aparência escolhida, sem gravar nada.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        images (dict[str, bytes]): Arquivo da etiqueta, em `image`.
        identity (str): Aparência em JSON (LabelIdentity).
        code (str): Prefixo da faixa.
        number (str): Número mostrado na etiqueta.
        is_forbidden (bool): Se a etiqueta é de uso não permitido.

    Returns:
        HTMLResponse: O SVG da etiqueta, com a arte enviada embutida.

    Raises:
        HTTPException: Com status 401 ou 403 para quem não cadastra etiquetas, 400
            se a aparência for recusada ou 503 se as permissões não puderem ser
            lidas.
    """
    if status := _event_creation_status(request):
        raise HTTPException(status, "Só administradores desenham etiquetas.")
    try:
        art = LabelIdentity.parse(identity).build_art(images.get("image", b""))
    except ArtError as error:
        raise HTTPException(400, str(error)) from error
    encoded = b64encode(art.content).decode() if art and art.content else ""
    return render_page(
        request,
        "events/label_preview.html",
        {
            "code": " ".join(code.split()),
            "number": number,
            "is_forbidden": is_forbidden,
            "art": art,
            "art_url": f"data:image/png;base64,{encoded}",
        },
    )


def _event_creation_status(request: Request) -> int | None:
    """Coleta: confere se o usuário da sessão pode cadastrar eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        int | None: None se puder; 401 sem identidade ou 403 fora dos modos
            Administrador e Desenvolvedor.

    Raises:
        HTTPException: Com status 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        return 401
    permissions = UserSession().fetch_permissions(request)
    if permissions is None:
        raise HTTPException(503, "Não foi possível consultar suas permissões.")
    return None if permissions.can_create_event() else 403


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


# --- Consulta de evento, lotes e arte das etiquetas ---

EventId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get("/consulta/evento", response_model=None, name="query_event")
def choose_event_query(request: Request) -> HTMLResponse | RedirectResponse:
    """Abre o evento de trabalho, ou pergunta se a consulta é de eventos ou grupos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse | RedirectResponse: Escolha da consulta, ou redirecionamento
            ao evento de trabalho do cabeçalho.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event_id = request.session.get("event_id")
    if permissions.can_register(event_id):
        return RedirectResponse(f"evento/{event_id}", status_code=303)
    return render_page(
        request,
        "events/event_query_choice.html",
        {"query_type": "evento", "notice": request.session.pop("notice", None)},
    )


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
    _fetch_permissions(request)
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
    read_only = not (edit and event["IC_ATIVO"] == 1 and permissions.can_edit(event_id))
    can_manage = permissions.can_manage_label_batches()
    values = {
        **event_form_fields(event),
        **saved_action(event, request.session["fiscal_id"]),
        **_event_detail_flags(event, permissions),
        **_label_batch_values(event, not read_only and can_manage),
        "read_only": read_only,
        "notice": request.session.pop("notice", None),
    }
    context = _event_query_context(request, form, values)
    return render_page(request, "events/event_query_detail.html", context)


@router.post(
    "/consulta/evento/{event_id}", response_model=None, name="save_query_event"
)
def save_event_changes(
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
        values = {
            **data.model_dump(),
            **action,
            **_event_detail_flags(event, permissions),
            **_label_batch_values(event, permissions.can_manage_label_batches()),
            "event_id": event_id,
            "municipality": municipality,
            "error": message,
        }
        context = _event_query_context(request, event_form_data(), values)
        return render_page(
            request,
            "events/event_query_detail.html",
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
    except EventError as error:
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
    return RedirectResponse("../lista", status_code=303)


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
    except EventError as error:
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


@router.post(
    "/consulta/evento/{event_id}/lotes", response_model=None, name="save_label_batch"
)
def save_label_batch(
    request: Request, event_id: EventId, data: Annotated[LabelBatchFormData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Cadastra um lote de etiquetas no evento ou no grupo dele.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento em que o lote é cadastrado.
        data (LabelBatchFormData): Campos do formulário Novo lote.

    Returns:
        HTMLResponse | RedirectResponse: A página do evento com o erro e os
            valores digitados, ou redirecionamento a ela com o aviso.

    Raises:
        HTTPException: As de _load_batch_event, ou 503 se o banco falhar.
    """
    permissions, event = _load_batch_event(request, event_id)
    try:
        LabelBatchRegistration().register(data, event_id, event["ID_GRUPO_EVENTO"])
    except TaggingError as error:
        form = event_form_data()
        if form is None:
            raise HTTPException(
                503, "Não foi possível carregar o formulário."
            ) from error
        values = {
            **event_form_fields(event),
            **saved_action(event, request.session["fiscal_id"]),
            **_event_detail_flags(event, permissions),
            **_label_batch_values(event, permissions.can_manage_label_batches()),
            "batch_form": data,
            "batch_error": str(error),
            # Os lotes são mudados no modo de edição do evento.
            "read_only": False,
        }
        return render_page(
            request,
            "events/event_query_detail.html",
            _event_query_context(request, form, values),
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Etiquetas cadastradas",
        "text": "A numeração foi gravada e já aparece na lista de lotes.",
    }
    # Os lotes ficam no modo de edição, para onde a página volta.
    return RedirectResponse(f"../{event_id}?edit=1", status_code=303)


@router.post(
    "/consulta/evento/{event_id}/lotes/excluir",
    response_model=None,
    name="delete_event_label_batches",
)
def delete_event_label_batches(request: Request, event_id: EventId) -> RedirectResponse:
    """Exclui todas as etiquetas do evento: artes e faixas dele.

    Os lotes gerais do grupo ficam: são excluídos na página do grupo.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento.

    Returns:
        RedirectResponse: A página do evento, com o resultado ou a recusa.

    Raises:
        HTTPException: As de _load_batch_event.
    """
    _, event = _load_batch_event(request, event_id)
    request.session["notice"] = _delete_all_batches(event_id, event["ID_GRUPO_EVENTO"])
    return RedirectResponse(f"../../{event_id}?edit=1", status_code=303)


# As rotas da arte vêm antes da de {operation}, que também casaria com "arte".


@router.get(
    "/consulta/evento/{event_id}/lotes/{batch_id}/arte",
    response_class=HTMLResponse,
    name="label_art",
)
def show_label_art(
    request: Request, event_id: EventId, batch_id: EventId
) -> HTMLResponse:
    """Mostra a arte das etiquetas de um lote, para desenhar, enviar ou ajustar.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento de cuja página partiu o pedido.
        batch_id (int): Lote.

    Returns:
        HTMLResponse: Página da arte.

    Raises:
        HTTPException: As de _load_batch_event e _load_art_batches.
    """
    _, event = _load_batch_event(request, event_id)
    batches = _load_art_batches(batch_id, event_id, event["ID_GRUPO_EVENTO"])
    return render_page(
        request, "events/label_art.html", _label_art_context(batches, event_id=event_id)
    )


@router.post(
    "/consulta/evento/{event_id}/lotes/{batch_id}/arte",
    response_model=None,
    name="save_label_art",
)
def save_label_art(
    request: Request,
    event_id: EventId,
    batch_id: EventId,
    images: Annotated[dict[str, bytes], Depends(read_label_images)],
    label_identity: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    """Grava a aparência das etiquetas do lote e dos do mesmo modelo.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento de cuja página partiu o pedido.
        batch_id (int): Lote.
        images (dict[str, bytes]): Arquivo novo em `label_image`, se enviado.
        label_identity (str): Aparência em JSON (LabelIdentity).

    Returns:
        HTMLResponse | RedirectResponse: A página com o motivo da recusa, ou
            redirecionamento à página do evento.

    Raises:
        HTTPException: As de _load_batch_event e _load_art_batches.
    """
    _, event = _load_batch_event(request, event_id)
    batches = _load_art_batches(batch_id, event_id, event["ID_GRUPO_EVENTO"])
    try:
        LabelArtRegistration().save(
            label_identity,
            images.get("label_image", b""),
            batches,
        )
    except TaggingError as error:
        return render_page(
            request,
            "events/label_art.html",
            {
                **_label_art_context(batches, event_id=event_id),
                "identity": label_identity,
                "error": str(error),
            },
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Arte atualizada",
        "text": f"As etiquetas do lote {batches[0].title} já usam a nova aparência.",
    }
    return RedirectResponse(f"../../../{event_id}?edit=1", status_code=303)


@router.get("/consulta/etiquetas/arte/{art_id}", name="label_art_image")
def show_label_art_image(request: Request, art_id: EventId) -> Response:
    """Entrega a imagem de uma arte, usada nos desenhos das etiquetas.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        art_id (int): ID_ARTE_ETIQUETA.

    Returns:
        Response: Imagem PNG. Pode ficar guardada no navegador, porque a troca
            da arte cria outro identificador.

    Raises:
        HTTPException: Com status 401 sem identidade, 404 se a arte não existir
            ou 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    try:
        with closing(LabelBatchHandler()) as handler:
            content = handler.get_art_image(art_id)
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar a arte.") from error
    if content is None:
        raise HTTPException(404, "Arte não encontrada.")
    return Response(
        content,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@router.post(
    "/consulta/evento/{event_id}/lotes/{batch_id}/{operation}",
    response_model=None,
    name="change_label_batch",
)
def change_label_batch(
    request: Request,
    event_id: EventId,
    batch_id: EventId,
    operation: Literal["ligar", "desligar", "excluir"],
) -> RedirectResponse:
    """Liga o lote de sede ao evento, desliga-o ou o exclui.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Evento de cuja página partiu o pedido.
        batch_id (int): Lote.
        operation (str): `ligar`, `desligar` ou `excluir`.

    Returns:
        RedirectResponse: A página do evento, com o resultado ou a recusa.

    Raises:
        HTTPException: As de _load_batch_event.
    """
    _, event = _load_batch_event(request, event_id)
    registration = LabelBatchRegistration()
    change, title, done = {
        "ligar": (registration.link, "Lote ligado", "já pode ser usado neste evento"),
        "desligar": (registration.unlink, "Lote desligado", "voltou a aguardar a sede"),
        "excluir": (
            lambda batch_id, event: registration.delete_model(
                batch_id, event_id, event["ID_GRUPO_EVENTO"]
            )[0],
            "Etiquetas excluídas",
            "foi excluído, com a arte e as outras faixas do mesmo modelo",
        ),
    }[operation]
    try:
        batch = change(batch_id, event)
    except TaggingError as error:
        request.session["notice"] = {
            "kind": "falha",
            "title": "O lote não foi alterado",
            "text": str(error),
        }
    else:
        request.session["notice"] = {
            "kind": "sucesso",
            "title": title,
            "text": f"O lote {batch.title} {done}.",
        }
    return RedirectResponse(f"../../../{event_id}?edit=1", status_code=303)


def _load_batch_event(
    request: Request, event_id: int
) -> tuple[EventPermissions, DbRow]:
    """Coleta: lê o evento e confere se o usuário pode mudar os lotes dele.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event_id (int): Identificador do evento.

    Returns:
        tuple[EventPermissions, DbRow]: Permissões vigentes e evento ativo.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 fora dos modos
            Administrador e Desenvolvedor, 404 se o evento não existir, 409 se
            estiver desativado ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    event = _load_event(event_id)
    if event["IC_ATIVO"] != 1:
        raise HTTPException(409, "O evento está desativado e não pode ser editado.")
    if not permissions.can_manage_label_batches():
        raise HTTPException(403, "Seu perfil não permite alterar lotes de etiquetas.")
    return permissions, event


def _load_art_batches(
    batch_id: int, event_id: int | None, group_id: int | None
) -> list[LabelBatch]:
    """Coleta: lê o lote e os outros do mesmo modelo, que dividem a arte.

    Args:
        batch_id (int): Lote.
        event_id (int | None): Evento da página; None na página do grupo.
        group_id (int | None): Grupo do evento, ou o grupo consultado.

    Returns:
        list[LabelBatch]: O lote pedido primeiro.

    Raises:
        HTTPException: Com status 404 se o lote não for deste evento nem do
            grupo, ou 503 se o banco falhar.
    """
    try:
        return LabelArtRegistration().find_models(batch_id, event_id, group_id)
    except TaggingError as error:
        raise HTTPException(503 if error.unavailable else 404, str(error)) from error


def _label_art_context(
    batches: list[LabelBatch],
    *,
    event_id: int | None = None,
    group_id: int | None = None,
) -> dict:
    """Manipulação: monta o contexto da página da arte.

    Args:
        batches (list[LabelBatch]): Lotes de _load_art_batches.
        event_id (int | None): Evento, quando a página parte dele.
        group_id (int | None): Grupo, quando a página parte da consulta dele.

    Returns:
        dict: Contexto de events/label_art.html, sem `error`.
    """
    return {
        "query_type": "evento",
        "event_id": event_id,
        "group_id": group_id,
        "batches": batches,
        "art": batches[0].art,
        "identity": LabelIdentity.from_art(batches[0].art).model_dump_json(),
    }


def _label_batch_values(event: DbRow, with_waiting: bool) -> dict[str, object]:
    """Coleta e manipulação: os lotes que valem no evento, em lista e por modelo.

    Os lotes de sede de outros eventos do grupo ficam só na página dele.

    Args:
        event (DbRow): Evento lido por _load_event.
        with_waiting (bool): Inclui os lotes de sede ainda sem evento, para quem
            pode ligá-los a este na edição.

    Returns:
        dict[str, object]: `label_batches` e `label_models`, None se o banco
            falhou.
    """
    batches = _label_batch_data(event)
    if batches is not None:
        batches = [
            batch
            for batch in batches
            if batch.is_valid_in(event["ID_EVENTO"])
            or (with_waiting and batch.is_waiting)
        ]
    return {
        "label_batches": batches,
        "label_models": None if batches is None else LabelBatch.group_by_model(batches),
    }


def _label_batch_data(event: DbRow) -> list[LabelBatch] | None:
    """Coleta: lê os lotes que dividem a numeração com o evento.

    Args:
        event (DbRow): Evento lido por _load_event.

    Returns:
        list[LabelBatch] | None: Lotes do evento ou do grupo; None se o banco
            falhar.
    """
    try:
        with closing(LabelBatchHandler()) as handler:
            return handler.list_batches(event["ID_EVENTO"], event["ID_GRUPO_EVENTO"])
    except Error:
        logger.exception("Falha ao consultar os lotes de etiquetas.")
        return None


def _event_detail_flags(event: DbRow, permissions: EventPermissions) -> dict[str, bool]:
    """Manipulação: diz o que o usuário pode fazer no evento consultado.

    Evento desativado fica só para leitura, qualquer que seja o perfil.

    Args:
        event (DbRow): Evento lido por _load_event.
        permissions (EventPermissions): Permissões vigentes.

    Returns:
        dict[str, bool]: `is_active`, `can_edit`, `can_delete`,
            `can_reactivate` e `can_manage_batches`.
    """
    event_id, is_active = event["ID_EVENTO"], event["IC_ATIVO"] == 1
    return {
        "is_active": is_active,
        "can_edit": is_active and permissions.can_edit(event_id),
        "can_delete": is_active and permissions.can_delete(event_id),
        "can_reactivate": not is_active and permissions.is_elevated,
        "can_manage_batches": is_active and permissions.can_manage_label_batches(),
    }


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


def _event_query_context(request: Request, form: dict | None, values: dict) -> dict:
    """Manipulação: monta o contexto da página de detalhe do evento.

    Não lê o banco nem renderiza: recebe o que a rota já coletou.

    Args:
        request (Request): Requisição da rota, para os endereços de consulta.
        form (dict | None): Resultado de event_form_data; None numa página de
            erro em que o banco também falhou.
        values (dict): Valores dos campos, permissões e, se houver, `error`.

    Returns:
        dict: Contexto de events/event_query_detail.html.
    """
    return {
        "query_type": "evento",  # marca a opção ativa no menu
        **event_form_context(request, form),
        **values,
    }


# --- Consulta de grupo de eventos ---

GroupId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get(
    "/consulta/grupo-de-eventos", response_class=HTMLResponse, name="query_event_group"
)
def list_event_groups(request: Request) -> HTMLResponse:
    """Lista os grupos de eventos, cada um com os eventos dele.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Lista, que pode ser vazia.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    _fetch_permissions(request)
    # Coleta: grupos e eventos numa conexão só.
    try:
        with closing(EventHandler()) as handler:
            groups = handler.list_event_groups()
            events = [EventSummary.from_row(row) for row in handler.list_summaries()]
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar os grupos.") from error
    # Manipulação: os eventos ativos de cada grupo, em ordem de nome.
    by_group: dict[int, list[EventSummary]] = {group.id: [] for group in groups}
    for event in events:
        if event.is_active and event.group_id in by_group:
            by_group[event.group_id].append(event)
    return render_page(
        request,
        "events/event_group_query.html",
        {
            "query_type": "evento",
            "groups": groups,
            "group_events": by_group,
            "notice": request.session.pop("notice", None),
        },
    )


@router.get(
    "/consulta/grupo-de-eventos/{group_id}",
    response_class=HTMLResponse,
    name="query_event_group_detail",
)
def show_event_group(
    request: Request, group_id: GroupId, edit: bool = False
) -> HTMLResponse:
    """Exibe um grupo com os eventos e os lotes dele, editável no modo elevado.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.
        edit (bool): Pede os campos editáveis. É ignorado sem permissão.

    Returns:
        HTMLResponse: Página do grupo.

    Raises:
        HTTPException: Com status 401 sem identidade, 404 se o grupo não
            existir ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    group, events, batches = _load_event_group(group_id)
    form = _event_group_form(group)
    return render_page(
        request,
        "events/event_group_query_detail.html",
        _event_group_context(
            group,
            events,
            batches,
            permissions,
            form=form,
            read_only=not (edit and permissions.is_elevated),
            notice=request.session.pop("notice", None),
        ),
    )


@router.post(
    "/consulta/grupo-de-eventos/{group_id}",
    response_model=None,
    name="save_query_event_group",
)
def save_event_group_changes(
    request: Request, group_id: GroupId, data: Annotated[EventGroupEditData, Form()]
) -> HTMLResponse | RedirectResponse:
    """Grava a edição do grupo: nome, teste, faixas, sedes e lotes novos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.
        data (EventGroupEditData): Campos do formulário.

    Returns:
        HTMLResponse | RedirectResponse: A página em edição com o erro, ou
            redirecionamento a ela com o aviso.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 fora do modo
            elevado, 404 se o grupo não existir ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    if not permissions.is_elevated:
        raise HTTPException(403, "Só administradores alteram grupos de eventos.")
    try:
        group = EventGroupRegistration().update(group_id, data)
    except EventError as error:
        current, events, batches = _load_event_group(group_id)
        return render_page(
            request,
            "events/event_group_query_detail.html",
            _event_group_context(
                current,
                events,
                batches,
                permissions,
                form=data,
                read_only=False,
                error=str(error),
                edit_rows=_group_edit_rows(data),
                batch_form=data,
            ),
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Grupo atualizado",
        "text": f"As alterações de {group.name} foram salvas.",
    }
    return RedirectResponse(f"{group_id}", status_code=303)


@router.post(
    "/consulta/grupo-de-eventos/{group_id}/lotes/{batch_id}/excluir",
    response_model=None,
    name="delete_group_label_batch",
)
def delete_group_label_batch(
    request: Request, group_id: GroupId, batch_id: GroupId
) -> RedirectResponse:
    """Exclui um modelo do grupo (arte e faixas), inclusive o de uma sede.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.
        batch_id (int): Um dos lotes do modelo.

    Returns:
        RedirectResponse: A página do grupo em edição, com o resultado ou a
            recusa.

    Raises:
        HTTPException: As de _check_group_batches.
    """
    _check_group_batches(request)
    try:
        batches = LabelBatchRegistration().delete_model(batch_id, None, group_id)
    except TaggingError as error:
        request.session["notice"] = _deletion_refused(error)
    else:
        request.session["notice"] = {
            "kind": "sucesso",
            "title": "Etiquetas excluídas",
            "text": f"A arte e as faixas de {batches[0].title} foram excluídas.",
        }
    # As lixeiras ficam no modo de edição, para onde a página volta.
    return RedirectResponse(f"../../../{group_id}?edit=1", status_code=303)


@router.post(
    "/consulta/grupo-de-eventos/{group_id}/lotes/excluir",
    response_model=None,
    name="delete_group_label_batches",
)
def delete_group_label_batches(request: Request, group_id: GroupId) -> RedirectResponse:
    """Exclui todas as etiquetas do grupo: artes e faixas de todas as sedes.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.

    Returns:
        RedirectResponse: A página do grupo em edição, com o resultado ou a
            recusa.

    Raises:
        HTTPException: As de _check_group_batches.
    """
    _check_group_batches(request)
    request.session["notice"] = _delete_all_batches(None, group_id)
    return RedirectResponse(f"../../{group_id}?edit=1", status_code=303)


@router.get(
    "/consulta/grupo-de-eventos/{group_id}/lotes/{batch_id}/arte",
    response_class=HTMLResponse,
    name="group_label_art",
)
def show_group_label_art(
    request: Request, group_id: GroupId, batch_id: GroupId
) -> HTMLResponse:
    """Mostra a arte de um lote do grupo, inclusive os ligados a uma sede.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.
        batch_id (int): Lote.

    Returns:
        HTMLResponse: Página da arte.

    Raises:
        HTTPException: As de _check_group_batches e _load_art_batches.
    """
    _check_group_batches(request)
    batches = _load_art_batches(batch_id, None, group_id)
    return render_page(
        request, "events/label_art.html", _label_art_context(batches, group_id=group_id)
    )


@router.post(
    "/consulta/grupo-de-eventos/{group_id}/lotes/{batch_id}/arte",
    response_model=None,
    name="save_group_label_art",
)
def save_group_label_art(
    request: Request,
    group_id: GroupId,
    batch_id: GroupId,
    images: Annotated[dict[str, bytes], Depends(read_label_images)],
    label_identity: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    """Grava a aparência das etiquetas de um lote do grupo e dos do mesmo modelo.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        group_id (int): ID_GRUPO_EVENTO.
        batch_id (int): Lote.
        images (dict[str, bytes]): Arquivo novo em `label_image`, se enviado.
        label_identity (str): Aparência em JSON (LabelIdentity).

    Returns:
        HTMLResponse | RedirectResponse: A página com o motivo da recusa, ou
            redirecionamento à página do grupo em edição.

    Raises:
        HTTPException: As de _check_group_batches e _load_art_batches.
    """
    _check_group_batches(request)
    batches = _load_art_batches(batch_id, None, group_id)
    try:
        LabelArtRegistration().save(
            label_identity, images.get("label_image", b""), batches
        )
    except TaggingError as error:
        return render_page(
            request,
            "events/label_art.html",
            {
                **_label_art_context(batches, group_id=group_id),
                "identity": label_identity,
                "error": str(error),
            },
            status_code=503 if error.unavailable else 400,
        )
    request.session["notice"] = {
        "kind": "sucesso",
        "title": "Arte atualizada",
        "text": f"As etiquetas do lote {batches[0].title} já usam a nova aparência.",
    }
    return RedirectResponse(f"../../../{group_id}?edit=1", status_code=303)


def _deletion_refused(error: TaggingError) -> dict[str, str]:
    """Manipulação: monta o aviso de uma exclusão de etiquetas recusada.

    Args:
        error (TaggingError): Motivo da recusa.

    Returns:
        dict[str, str]: Aviso para a sessão.
    """
    return {
        "kind": "falha",
        "title": "As etiquetas não foram excluídas",
        "text": str(error),
    }


def _delete_all_batches(event_id: int | None, group_id: int | None) -> dict[str, str]:
    """Ação: apaga todas as etiquetas da página e descreve o resultado.

    Args:
        event_id (int | None): Evento da página; None na página do grupo.
        group_id (int | None): Grupo do evento, ou o grupo da página.

    Returns:
        dict[str, str]: Aviso para a sessão.
    """
    try:
        count = LabelBatchRegistration().delete_all(event_id, group_id)
    except TaggingError as error:
        return _deletion_refused(error)
    return {
        "kind": "sucesso",
        "title": "Etiquetas excluídas",
        "text": f"{count} {'lote foi excluído' if count == 1 else 'lotes foram excluídos'}, com as artes.",
    }


def _check_group_batches(request: Request) -> EventPermissions:
    """Confere se o usuário pode mudar os lotes de um grupo.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        EventPermissions: Permissões vigentes.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 fora dos modos
            Administrador e Desenvolvedor ou 503 se o banco falhar.
    """
    permissions = _fetch_permissions(request)
    if not permissions.can_manage_label_batches():
        raise HTTPException(403, "Seu perfil não permite alterar lotes de etiquetas.")
    return permissions


def _event_group_form(group: EventGroup) -> EventGroupEditData:
    """Manipulação: preenche o formulário do grupo com os valores gravados.

    Args:
        group (EventGroup): Grupo gravado.

    Returns:
        EventGroupEditData: Nome e indicador de teste como texto.
    """
    return EventGroupEditData(
        name=group.name, has_labeling_test=str(int(group.has_labeling_test))
    )


def _group_edit_rows(data: EventGroupEditData) -> dict[int, dict[str, object]]:
    """Manipulação: guarda as faixas digitadas, para reapresentá-las com o erro.

    Args:
        data (EventGroupEditData): Valores recebidos do formulário.

    Returns:
        dict[int, dict[str, object]]: Por lote, `code`, `first`, `last`,
            `event` e `deleted`. Ignora os identificadores inválidos.
    """
    deleted = set(data.deleted_batch_ids)
    rows = {}
    for batch_id, code, first, last, event in zip(
        data.batch_ids,
        data.batch_acronyms,
        data.batch_initial_numbers,
        data.batch_final_numbers,
        data.batch_event_ids,
        strict=False,
    ):
        if batch_id.isdigit():
            rows[int(batch_id)] = {
                "code": code,
                "first": first,
                "last": last,
                "event": event,
                "deleted": batch_id in deleted,
            }
    return rows


def _load_event_group(
    group_id: int,
) -> tuple[EventGroup, list[EventSummary], list[LabelBatch] | None]:
    """Coleta: lê o grupo, os eventos dele e os lotes de etiquetas.

    Args:
        group_id (int): ID_GRUPO_EVENTO.

    Returns:
        tuple: Grupo; eventos do grupo, ativos e desativados, por nome; lotes,
            ou None se só eles falharem.

    Raises:
        HTTPException: Com status 404 se o grupo não existir ou 503 se o banco
            falhar.
    """
    try:
        with closing(EventHandler()) as handler:
            group = handler.get_event_group(group_id)
            rows = handler.list_summaries() if group else []
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar o grupo.") from error
    if group is None:
        raise HTTPException(404, "Grupo de eventos não encontrado.")
    events = [
        EventSummary.from_row(row) for row in rows if row["ID_GRUPO_EVENTO"] == group_id
    ]
    try:
        with closing(LabelBatchHandler()) as handler:
            batches = handler.list_batches(None, group_id)
    except Error:
        logger.exception("Falha ao consultar os lotes do grupo.")
        batches = None
    return group, events, batches


def _event_group_context(
    group: EventGroup,
    events: list[EventSummary],
    batches: list[LabelBatch] | None,
    permissions: EventPermissions,
    **values: object,
) -> dict:
    """Manipulação: monta o contexto da página do grupo.

    Args:
        group (EventGroup): Grupo gravado.
        events (list[EventSummary]): Eventos do grupo.
        batches (list[LabelBatch] | None): Lotes do grupo; None se falharam.
        permissions (EventPermissions): Permissões vigentes.
        **values (object): `form`, `read_only` e, se houver, `error`,
            `notice`, `edit_rows` (faixas digitadas) e `batch_form` (Novo lote).

    Returns:
        dict: Contexto de events/event_group_query_detail.html.
    """
    return {
        "query_type": "evento",
        "group": group,
        "events": [event for event in events if event.is_active],
        "inactive_events": [event for event in events if not event.is_active],
        "label_models": None if batches is None else LabelBatch.group_by_model(batches),
        "can_edit": permissions.is_elevated,
        "can_manage_batches": permissions.can_manage_label_batches(),
        **values,
    }
