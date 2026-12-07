"""Determina os modos disponíveis e as permissões do usuário nos eventos."""

from contextlib import closing

from src.modules.events.event_handler import EventHandler
from src.modules.events.models import (
    DEFAULT_ROLE,
    GLOBAL_ROLES,
    ROLES,
    EventPermissions,
)


class EventAccess:
    """Consulta a autorização vigente de um fiscal sobre os eventos.

    Args:
        None.

    Returns:
        EventAccess: Consulta de permissões, sem estado próprio.
    """

    def fetch(self, fiscal_id: int, role: str) -> EventPermissions:
        """Consulta os modos disponíveis e os vínculos do fiscal com os eventos.

        O vínculo em TB_EVENTO_FISCAL dá acesso de equipe, e o indicador de
        coordenação no mesmo vínculo permite editar. Os papéis globais ativos
        em TB_FISCAL_ROLE liberam o modo elevado, o único que exclui eventos.

        Args:
            fiscal_id (int): Identificador do fiscal autenticado.
            role (str): Modo solicitado ou armazenado na sessão.

        Returns:
            EventPermissions: Permissões atuais. Um modo indisponível recua para Fiscal.

        Raises:
            psycopg.Error: Se a consulta ao banco falhar.
        """
        global_role = role if role in GLOBAL_ROLES else None
        with closing(EventHandler()) as handler:
            active_roles, linked, accessible = handler.fetch_access(
                fiscal_id, global_role
            )

        available = {DEFAULT_ROLE} | (active_roles & GLOBAL_ROLES.keys())
        if role not in available:
            role = DEFAULT_ROLE

        return EventPermissions(
            roles={key: label for key, label in ROLES.items() if key in available},
            role=role,
            team={
                int(event["ID_EVENTO"]): event["IC_COORDENACAO"] == 1
                for event in linked
            },
            events=accessible,
        )
