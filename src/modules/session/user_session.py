"""Sessão do usuário vinculada à identidade encaminhada pelo NGINX."""

import logging
from contextlib import closing

from fastapi import HTTPException, Request
from psycopg import Error

from src.modules.events.event_access import EventAccess
from src.modules.events.models import DEFAULT_ROLE, EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.fiscais.user_profile import UserProfile

logger = logging.getLogger(__name__)


class UserSession:
    """Sincroniza a sessão HTTP com o fiscal e consulta as permissões dele.

    `sync` é dependência de todos os roteadores, por isso recebe só a requisição.

    Args:
        None.

    Returns:
        UserSession: Operações sobre a sessão, sem estado próprio.
    """

    def sync(self, request: Request) -> None:
        """Vincula a sessão ao fiscal identificado no cabeçalho da requisição.

        Só grava na sessão quando a identidade ou o perfil mudam.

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
        current = {
            "identity": profile["email"],
            "fiscal_id": fiscal_id,
            "anatel_profile": {
                field: profile[field] for field in ("name", "job_title", "department")
            },
        }
        # Gravar na sessão reenvia o cookie inteiro. Sem mudança, uma consulta em
        # segundo plano (prévia, busca) que terminasse depois de um cadastro
        # devolveria o cookie antigo e apagaria o aviso de sucesso.
        if any(request.session.get(key) != value for key, value in current.items()):
            request.session.update(current)

    def fetch_permissions(self, request: Request) -> EventPermissions | None:
        """Coleta: consulta a autorização do fiscal da sessão, uma vez por requisição.

        O cabeçalho e a página pedem as mesmas permissões; o resultado fica em
        `request.state` e só vale para o mesmo fiscal e o mesmo modo. Quem
        chama confere antes se a sessão tem fiscal.

        Args:
            request (Request): Requisição com a sessão fiscal já sincronizada.

        Returns:
            EventPermissions | None: Eventos e modo em uso; None se o banco falhar.
        """
        key = (
            request.session["fiscal_id"],
            request.session.get("active_role", DEFAULT_ROLE),
        )
        cached = getattr(request.state, "event_permissions", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            permissions = EventAccess().fetch(*key)
        except Error:
            logger.exception("Falha ao consultar as permissões do fiscal.")
            return None
        request.state.event_permissions = (key, permissions)
        return permissions
