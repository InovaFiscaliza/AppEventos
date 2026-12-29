"""Páginas de cadastro e de consulta de grupo de eventos."""

import logging
from contextlib import closing
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.modules.events.event_group_registration import EventGroupRegistration
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import (
    EventError,
    EventGroup,
    EventGroupEditData,
    EventGroupFormData,
    EventPermissions,
    EventSummary,
)
from src.modules.session.user_session import UserSession
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import (
    LabelBatch,
)
from src.web.common.access import fetch_permissions
from src.web.common.notices import notify
from src.web.common.parameters import PathId
from src.web.common.record_form import TIMEZONE
from src.web.events.event_detail import (
    deny_event_creation,
)
from src.web.events.event_overview import group_summary
from src.web.events.label_images import LabelImages
from src.web.layout.rendering import render_page

logger = logging.getLogger(__name__)
# Depends(...) roda antes de toda rota deste roteador: confere a identidade
# enviada pelo NGINX e atualiza a sessão (fiscal_id, perfil, etc.).
router = APIRouter(dependencies=[Depends(UserSession().sync)])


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
    if denied := deny_event_creation(request):
        return denied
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
    if denied := deny_event_creation(request):
        return denied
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
    notify(
        request,
        "Grupo cadastrado",
        f"{group.name} já pode ser escolhido no cadastro dos eventos dele.",
    )
    # Relativo ao endereço do POST: funciona também atrás do proxy.
    return RedirectResponse("evento", status_code=303)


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
    fetch_permissions(request)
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
    request: Request, group_id: PathId, edit: bool = False
) -> HTMLResponse:
    """Exibe a página de um grupo ou, no modo elevado, o formulário de edição.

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
    permissions = fetch_permissions(request)
    group, events, batches = _load_event_group(group_id)
    context = _event_group_context(
        group,
        events,
        batches,
        permissions,
        notice=request.session.pop("notice", None),
    )
    if edit and permissions.is_elevated:
        context["form"] = _event_group_form(group)
        return render_page(request, "events/event_group_query_detail.html", context)
    context["summary"] = group_summary(context["events"], datetime.now(TIMEZONE).date())
    return render_page(request, "events/event_group_overview.html", context)


@router.post(
    "/consulta/grupo-de-eventos/{group_id}",
    response_model=None,
    name="save_query_event_group",
)
def save_event_group_changes(
    request: Request, group_id: PathId, data: Annotated[EventGroupEditData, Form()]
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
    permissions = fetch_permissions(request)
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
    notify(request, "Grupo atualizado", f"As alterações de {group.name} foram salvas.")
    return RedirectResponse(f"{group_id}", status_code=303)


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
        **values (object): `form`, na edição, e, se houver, `error`, `notice`,
            `edit_rows` (faixas digitadas) e `batch_form` (faixas novas).

    Returns:
        dict: Contexto da página do grupo, de leitura ou de edição.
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
