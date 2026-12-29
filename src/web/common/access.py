"""Quem é o usuário da sessão e o que ele pode, para as rotas de vários módulos."""

from fastapi import HTTPException, Request

from src.modules.events.models import EventPermissions
from src.modules.session.user_session import UserSession


def require_fiscal(request: Request) -> None:
    """Acesso: exige um fiscal identificado (dependência de rota).

    Args:
        request (Request): Requisição com a sessão já sincronizada.

    Returns:
        None.

    Raises:
        HTTPException: Com status 401 sem identidade.
    """
    if request.session.get("fiscal_id") is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")


def fetch_permissions(request: Request) -> EventPermissions:
    """Consulta a autorização vigente do fiscal da sessão.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        EventPermissions: Eventos e perfil em uso.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    require_fiscal(request)
    permissions = UserSession().fetch_permissions(request)
    if permissions is None:
        raise HTTPException(503, "Não foi possível consultar suas permissões.")
    return permissions
