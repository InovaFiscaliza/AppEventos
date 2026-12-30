"""Acesso, leitura e contexto comuns às páginas de evento, grupo e etiquetas."""

import logging
from contextlib import closing

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventPermissions
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch
from src.web.common.access import fetch_permissions
from src.web.events.event_form import (
    event_form_context,
    event_form_data,
    event_form_fields,
    saved_action,
)
from src.web.layout.rendering import render_page

logger = logging.getLogger(__name__)


def deny_event_creation(request: Request) -> HTMLResponse | None:
    """Coleta: confere se o usuário da sessão pode cadastrar eventos.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse | None: None se puder; senão, a página que explica a
            recusa, com 401 sem identidade ou 403 fora dos modos Administrador
            e Desenvolvedor.

    Raises:
        HTTPException: Com status 503 se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        status = 401
    elif fetch_permissions(request).can_create_event():
        return None
    else:
        status = 403
    context = {"registration_type": "evento", "creation_denied": True}
    return render_page(request, "events/event_gate.html", context, status_code=status)


def load_event(event_id: int) -> DbRow:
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


def event_detail_context(
    request: Request, event: DbRow, permissions: EventPermissions, **values: object
) -> dict:
    """Coleta e manipulação: monta a página do evento com os dados gravados.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        event (DbRow): Evento lido por load_event.
        permissions (EventPermissions): Permissões vigentes.
        **values (object): O que muda em cada página: `read_only`, `notice` ou
            o que foi digitado e recusado.

    Returns:
        dict: Contexto de events/event_detail.html.

    Raises:
        HTTPException: Com status 503 se o banco falhar.
    """
    flags = event_detail_flags(event, permissions)
    edits_labels = flags["can_manage_batches"] and not values["read_only"]
    form = event_form_data(with_batches=edits_labels)
    if form is None:
        raise HTTPException(503, "Não foi possível carregar o formulário.")
    return event_query_context(
        request,
        form,
        {
            **event_form_fields(event),
            **saved_action(event, request.session["fiscal_id"]),
            **flags,
            **label_batch_values(event),
            **values,
        },
    )


def event_query_context(request: Request, form: dict | None, values: dict) -> dict:
    """Manipulação: monta o contexto da página de detalhe do evento.

    Não lê o banco nem renderiza: recebe o que a rota já coletou.

    Args:
        request (Request): Requisição da rota, para os endereços de consulta.
        form (dict | None): Resultado de event_form_data; None numa página de
            erro em que o banco também falhou.
        values (dict): Valores dos campos, permissões e, se houver, `error`.

    Returns:
        dict: Contexto de events/event_detail.html.
    """
    return {
        "query_type": "evento",  # marca a opção ativa no menu
        **event_form_context(request, form),
        **values,
    }


def event_detail_flags(event: DbRow, permissions: EventPermissions) -> dict[str, bool]:
    """Manipulação: diz o que o usuário pode fazer no evento consultado.

    Evento desativado fica só para leitura, qualquer que seja o perfil.

    Args:
        event (DbRow): Evento lido por load_event.
        permissions (EventPermissions): Permissões vigentes.

    Returns:
        dict[str, bool]: `is_active`, `can_edit`, `can_delete`,
            `can_reactivate`, `can_manage_batches`, `has_group` e `has_action`,
            se o evento gravado é de um grupo e se tem ação de inspeção, quaisquer
            que sejam as escolhas do formulário.
    """
    event_id, is_active = event["ID_EVENTO"], event["IC_ATIVO"] == 1
    return {
        "is_active": is_active,
        "can_edit": is_active and permissions.can_edit(event_id),
        "can_delete": is_active and permissions.can_delete(event_id),
        "can_reactivate": not is_active and permissions.is_elevated,
        "can_manage_batches": is_active and permissions.can_manage_label_batches(),
        "has_group": event["ID_GRUPO_EVENTO"] is not None,
        "has_action": event["CO_ACAO_INSPECAO"] is not None,
    }


def label_batch_values(event: DbRow) -> dict[str, object]:
    """Coleta e manipulação: os lotes que valem no evento, em lista e por modelo.

    Args:
        event (DbRow): Evento lido por load_event.

    Returns:
        dict[str, object]: `label_batches` e `label_models`, None se o banco
            falhou; `own_batches`, os do grupo ligados ao evento; e
            `linked_batch_ids`, os identificadores destes, marcados na edição.
    """
    event_id = event["ID_EVENTO"]
    batches = _label_batch_data(event)
    if batches is not None:
        batches = [batch for batch in batches if batch.is_valid_in(event_id)]
    own_batches = [
        batch
        for batch in batches or []
        if batch.event_group_id is not None and batch.event_id == event_id
    ]
    return {
        "label_batches": batches,
        "label_models": None if batches is None else LabelBatch.group_by_model(batches),
        "own_batches": own_batches,
        "linked_batch_ids": [str(batch.id) for batch in own_batches],
    }


def _label_batch_data(event: DbRow) -> list[LabelBatch] | None:
    """Coleta: lê os lotes que dividem a numeração com o evento.

    Args:
        event (DbRow): Evento lido por load_event.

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
