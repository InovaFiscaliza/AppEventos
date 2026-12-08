"""Cabeçalho exibido em todas as páginas: perfil, modos e evento de trabalho."""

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
        dict: `header_profile`, `event_permissions` e `active_event_id` (None
            se o evento da sessão deixou de ser de trabalho); só
            `header_profile` e `events_unavailable` se o banco falhou.
    """
    if permissions is None:
        return {"header_profile": profile, "events_unavailable": True}
    return {
        "header_profile": profile,
        "event_permissions": permissions,
        "active_event_id": event_id if permissions.can_register(event_id) else None,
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
