"""Cabeçalho exibido em todas as páginas: perfil, modos e evento escolhido."""

from fastapi import Request

from src.modules.events.models import EventPermissions
from src.modules.session.user_session import UserSession


def header_context(
    profile: dict | None, permissions: EventPermissions | None, event_id: int | None
) -> dict:
    """Manipulação: monta o contexto do cabeçalho de um fiscal identificado.

    Args:
        profile (dict | None): Nome, cargo e lotação guardados na sessão.
        permissions (EventPermissions | None): Resultado de
            UserSession.fetch_permissions; None se o banco falhou.
        event_id (int | None): Evento guardado na sessão.

    Returns:
        dict: `header_profile`, `event_permissions`, `active_event` (ID e nome
            do evento escolhido, ou None), `active_event_id` e `offers_registration`
            (se o menu Cadastro aparece: sem evento, para quem tem equipe; com
            um, só para quem registra nele). Só `header_profile` e
            `events_unavailable` se o banco falhou.
    """
    if permissions is None:
        return {"header_profile": profile, "events_unavailable": True}
    active_event = next(
        (event for event in permissions.events if event["ID_EVENTO"] == event_id), None
    )
    if active_event is None:
        offers_registration = permissions.is_elevated or bool(permissions.work_events)
    else:
        offers_registration = permissions.can_register(event_id)
    return {
        "header_profile": profile,
        "event_permissions": permissions,
        "active_event": active_event,
        "active_event_id": event_id if active_event else None,
        "offers_registration": offers_registration,
    }


def header_context_processor(request: Request) -> dict:
    """Liga o cabeçalho ao Jinja2, que chama esta função em toda página.

    Coleta da sessão e de UserSession.fetch_permissions e repassa a
    header_context. Sem fiscal identificado, o cabeçalho mostra só o perfil.

    Args:
        request (Request): Requisição da página renderizada.

    Returns:
        dict: Variáveis do cabeçalho.
    """
    profile = request.session.get("anatel_profile")
    if request.session.get("fiscal_id") is None:
        return {"header_profile": profile}
    permissions = UserSession().fetch_permissions(request)
    return header_context(profile, permissions, request.session.get("event_id"))
