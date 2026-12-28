"""Evento de trabalho exibido nas páginas de registros feitos dentro de um evento."""

from fastapi import Request

from src.infra.db_handler import DbRow
from src.modules.session.user_session import UserSession


def work_event_data(request: Request) -> list[DbRow] | None:
    """Coleta: lê os eventos em que o fiscal da sessão pode registrar.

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
    return permissions.events if permissions is not None else None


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
