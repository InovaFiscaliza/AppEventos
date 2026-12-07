"""Sessão do usuário vinculada à identidade encaminhada pelo NGINX."""

from contextlib import closing

from fastapi import HTTPException, Request
from psycopg import Error

from src.modules.events.event_access import EventAccess
from src.modules.events.models import DEFAULT_ROLE
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.fiscais.user_profile import UserProfile


class UserSession:
    """Sincroniza a sessão HTTP com o fiscal e monta o contexto do cabeçalho.

    `sync` é dependência de todos os roteadores, e `header_context` é processador
    de contexto do Jinja2, por isso ambos recebem só a requisição.

    Args:
        None.

    Returns:
        UserSession: Operações sobre a sessão, sem estado próprio.
    """

    def sync(self, request: Request) -> None:
        """Vincula a sessão ao fiscal identificado no cabeçalho da requisição.

        Args:
            request (Request): Requisição encaminhada pelo NGINX.

        Returns:
            None.

        Raises:
            HTTPException: Com status 503 quando o cadastro do fiscal falhar.
        """
        profile = UserProfile().read(request.headers)
        if profile is None:
            request.session.clear()
            return

        try:
            with closing(FiscalHandler()) as handler:
                fiscal_id = handler.sync_fiscal(profile)
        except Error as error:
            request.session.clear()
            raise HTTPException(
                503, "Não foi possível sincronizar o fiscal."
            ) from error

        if request.session.get("identity") != profile["email"] or (
            request.session.get("fiscal_id") != fiscal_id
        ):
            request.session.clear()
        request.session["identity"] = profile["email"]
        request.session["fiscal_id"] = fiscal_id
        request.session["anatel_profile"] = {
            field: profile[field] for field in ("name", "job_title", "department")
        }

    def header_context(self, request: Request) -> dict:
        """Monta o cabeçalho com perfil, modos e eventos de trabalho da sessão.

        Args:
            request (Request): Requisição usada para ler a sessão do fiscal.

        Returns:
            dict: Perfil visível, permissões e evento de trabalho. O evento
                guardado na sessão é descartado se deixou de ser de trabalho.
        """
        profile = request.session.get("anatel_profile")
        context = {"header_profile": profile}
        fiscal_id = request.session.get("fiscal_id")
        if fiscal_id is None:
            return context
        try:
            permissions = EventAccess().fetch(
                fiscal_id, request.session.get("active_role", DEFAULT_ROLE)
            )
        except Error:
            return {**context, "events_unavailable": True}

        event_id = request.session.get("event_id")
        if not permissions.can_register(event_id):
            event_id = None
        return {
            **context,
            "event_permissions": permissions,
            "active_event_id": event_id,
        }
