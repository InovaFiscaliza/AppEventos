"""Evento escolhido: os da página inicial e o contexto das páginas de registros.

Qualquer usuário identificado escolhe um evento e consulta os registros dele
(query_event_context). Registrar exige a equipe ou o modo elevado: as rotas de
cadastro e de gravação usam work_event_data ou can_register."""

import logging
from contextlib import closing
from datetime import date

from fastapi import Request
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventSummary
from src.modules.session.user_session import UserSession

logger = logging.getLogger(__name__)
# Ordem das situações na escolha do evento; sem datas, a situação é vazia.
_STATUS_ORDER = ("andamento", "previsto", "", "encerrado")


def work_event_data(request: Request) -> list[DbRow] | None:
    """Coleta: lê os eventos em que o fiscal da sessão pode registrar.

    É a lista das rotas de cadastro e de gravação; as de consulta usam
    query_event_context.

    Não decide o que fazer se o banco falhar: quem chama recebe None e
    escolhe a resposta.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        list[DbRow] | None: Eventos com `ID_EVENTO` e `NO_EVENTO`; vazia sem
            identidade; None se o banco falhar.
    """
    if request.session.get("fiscal_id") is None:
        return []
    permissions = UserSession().fetch_permissions(request)
    return permissions.work_events if permissions is not None else None


def work_event_context(events: list[DbRow] | None, event_id: int | None) -> dict:
    """Manipulação: escolhe o evento de trabalho entre os permitidos.

    Args:
        events (list[DbRow] | None): Resultado de work_event_data.
        event_id (int | None): Evento guardado na sessão.

    Returns:
        dict: `work_event` (o evento da sessão, se ainda permitido, ou None) e
            `work_events` (opções de escolha); com `events_unavailable` se o
            banco falhou.
    """
    if events is None:
        return {"work_event": None, "work_events": [], "events_unavailable": True}
    work_event = next(
        (event for event in events if event["ID_EVENTO"] == event_id), None
    )
    return {"work_event": work_event, "work_events": events}


def query_event_context(request: Request) -> dict:
    """Monta o contexto do evento consultado, que pode ser de outra equipe.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        dict: O de work_event_context, com todos os eventos ativos entre as
            opções, e `can_register`, que diz se o usuário também pode
            registrar no evento escolhido.
    """
    if request.session.get("fiscal_id") is None:
        return {**work_event_context([], None), "can_register": False}
    permissions = UserSession().fetch_permissions(request)
    event_id = request.session.get("event_id")
    return {
        **work_event_context(permissions and permissions.events, event_id),
        "can_register": permissions is not None and permissions.can_register(event_id),
    }


def home_events(events: list[DbRow]) -> dict:
    """Lê local, período, situação e grupo dos eventos, para a página inicial.

    São só informação: se o banco falhar, a página mostra os nomes, que já
    vieram com as permissões.

    Args:
        events (list[DbRow]): Eventos ativos, com `ID_EVENTO`.

    Returns:
        dict: `event_details`, o resumo de cada evento pelo ID, na ordem da
            tela: em andamento, previstos do mais próximo ao mais distante, sem
            datas e encerrados do mais recente ao mais antigo; `group_names`,
            o nome de cada grupo pelo ID; e `home_groups`, cada grupo com os
            eventos ativos dele, sem os grupos vazios. Vazio se o banco falhar.
    """
    ids = {event["ID_EVENTO"] for event in events}
    if not ids:
        return {}
    try:
        with closing(EventHandler()) as handler:
            rows = handler.list_summaries()
            groups = handler.list_event_groups()
    except Error:
        logger.exception("Falha ao ler os eventos da página inicial.")
        return {}
    summaries = [EventSummary.from_row(row) for row in rows if row["ID_EVENTO"] in ids]
    ordered = sorted(summaries, key=_display_order)
    by_group = {
        group: [event for event in ordered if event.group_id == group.id]
        for group in groups
    }
    return {
        "event_details": {event.id: event for event in ordered},
        "group_names": {group.id: group.name for group in groups},
        "home_groups": [(group, items) for group, items in by_group.items() if items],
    }


def _display_order(event: EventSummary) -> tuple[int, int, str]:
    """Manipulação: posição do evento na escolha da página inicial.

    Args:
        event (EventSummary): Evento ativo.

    Returns:
        tuple[int, int, str]: Situação, data e nome. A data dos encerrados é
            negativa, para o mais recente vir primeiro.
    """
    if event.status == "encerrado":
        day = -(event.end_date or date.min).toordinal()
    else:
        day = (event.start_date or date.max).toordinal()
    return _STATUS_ORDER.index(event.status), day, event.name


def can_coordinate(request: Request, event_id: int) -> bool:
    """Indica se o usuário decide pelo evento, como encerrar tickets.

    Args:
        request (Request): Requisição com a sessão fiscal.
        event_id (int): Evento de trabalho.

    Returns:
        bool: True para o coordenador do evento ou no modo elevado.
    """
    permissions = UserSession().fetch_permissions(request)
    return permissions is not None and permissions.can_edit(event_id)
