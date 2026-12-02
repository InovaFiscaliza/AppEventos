"""Determina os perfis disponíveis e os eventos acessíveis ao fiscal."""

from contextlib import closing

from src.modules.events.event_handler import EventHandler
from src.modules.events.models import (
    DEFAULT_ROLE,
    EVENT_ROLES,
    GLOBAL_ROLES,
    EventPermissions,
)

# A ordem define a apresentação no menu do usuário.
_ROLES = EVENT_ROLES | GLOBAL_ROLES


class EventAccess:
    """Consulta a autorização vigente de um fiscal para navegar pelos eventos.

    Args:
        None.

    Returns:
        EventAccess: Consulta de permissões, sem estado próprio.
    """

    def fetch(self, fiscal_id: int, role: str) -> EventPermissions:
        """Consulta os perfis e os eventos acessíveis ao fiscal.

        O vínculo no evento dá acesso como Fiscal. A coordenação exige o indicador
        no mesmo vínculo. Papéis globais ativos dão acesso à lista completa.

        Args:
            fiscal_id (int): Identificador do fiscal autenticado.
            role (str): Perfil solicitado ou armazenado na sessão.

        Returns:
            EventPermissions: Opções atuais. Um perfil indisponível recua para Fiscal.

        Raises:
            psycopg.Error: Se a consulta ao banco falhar.
        """
        global_role = role if role in GLOBAL_ROLES else None
        with closing(EventHandler()) as handler:
            active_roles, linked, accessible = handler.fetch_access(fiscal_id, global_role)
        coordinated = [event for event in linked if event["IC_COORDENACAO"] == 1]

        available = {DEFAULT_ROLE} | (active_roles & GLOBAL_ROLES.keys())
        if coordinated:
            available.add("coordinator")
        if role not in available:
            role = DEFAULT_ROLE

        return EventPermissions(
            roles={key: label for key, label in _ROLES.items() if key in available},
            role=role,
            events=coordinated if role == "coordinator" else accessible,
        )
