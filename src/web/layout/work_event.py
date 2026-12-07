"""Evento de trabalho exibido nas páginas de registros feitos dentro de um evento."""

from fastapi import Request
from psycopg import Error

from src.modules.events.event_access import EventAccess
from src.modules.events.models import DEFAULT_ROLE


def work_event_context(request: Request) -> dict:
    """Informa o evento de trabalho e as opções para escolher outro.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        dict: `work_event` (ID e nome, ou None) e `work_events` com os eventos
            em que o usuário pode registrar. Ambos vazios sem identidade ou
            se o banco falhar.
    """
    fiscal_id = request.session.get("fiscal_id")
    if fiscal_id is None:
        return {"work_event": None, "work_events": []}
    try:
        permissions = EventAccess().fetch(
            fiscal_id, request.session.get("active_role", DEFAULT_ROLE)
        )
    except Error:
        return {"work_event": None, "work_events": [], "events_unavailable": True}
    event_id = request.session.get("event_id")
    work_event = next(
        (event for event in permissions.events if event["ID_EVENTO"] == event_id), None
    )
    return {"work_event": work_event, "work_events": permissions.events}
