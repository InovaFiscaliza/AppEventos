"""Rotas do menu Fiscais: diretório e troca dos perfis elevados."""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.modules.events.models import DEFAULT_ROLE, GLOBAL_ROLES, ROLES
from src.modules.fiscais.fiscal_directory import FiscalDirectory
from src.modules.fiscais.fiscal_filters import FiscalFilters
from src.modules.fiscais.models import FiscalRolesError
from src.modules.session.user_session import UserSession
from src.web.common.access import fetch_permissions
from src.web.common.notices import notify
from src.web.common.parameters import PathId
from src.web.layout.rendering import render_page

router = APIRouter(dependencies=[Depends(UserSession().sync)])

# Identificadores no caminho são inteiros positivos.

# Recusa a quem está fora dos modos Administrador e Desenvolvedor.
_DENIED = (
    "Só administradores e desenvolvedores gerenciam os perfis dos fiscais. "
    "Se você tem um desses perfis, ative-o no menu do usuário e tente de novo."
)


# --- Diretório ---


@router.get("/fiscais", response_class=HTMLResponse, name="fiscais")
def list_fiscais(
    request: Request,
    search: Annotated[str, Query(max_length=200)] = "",
    department: Annotated[str, Query(max_length=200)] = "",
    role: Annotated[str, Query(max_length=20)] = "",
) -> HTMLResponse:
    """Lista os fiscais e os perfis elevados de cada um, com filtros.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        search (str): Trecho do nome ou do e-mail. Vazio não filtra.
        department (str): Lotação. Vazio não filtra.
        role (str): "admin", "developer" ou "fiscal" (sem perfil elevado).
            Vazio não filtra.

    Returns:
        HTMLResponse: Diretório, ou a explicação da recusa com status 403
            fora do modo elevado.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    if not fetch_permissions(request).is_elevated:
        return render_page(
            request,
            "fiscais/fiscal_list.html",
            {"fiscais_page": True, "denied": _DENIED},
            status_code=403,
        )
    # Coleta
    try:
        fiscais = FiscalDirectory().list_fiscais()
    except Error as error:
        raise HTTPException(503, "Não foi possível consultar os fiscais.") from error
    # Manipulação
    filters = FiscalFilters.parse(search=search, department=department, role=role)
    # Ação: retira o aviso da sessão e renderiza.
    notice = request.session.pop("notice", None)
    return render_page(
        request,
        "fiscais/fiscal_list.html",
        {
            "fiscais_page": True,
            "fiscais": filters.apply(fiscais),
            "total": len(fiscais),
            "departments": FiscalFilters.list_departments(fiscais),
            "filters": filters,
            "role_options": {**GLOBAL_ROLES, DEFAULT_ROLE: "Sem perfil elevado"},
            "role_labels": GLOBAL_ROLES,
            "own_fiscal_id": request.session["fiscal_id"],
            "notice": notice,
        },
    )


@router.post("/fiscais/{fiscal_id}/perfis", name="save_fiscal_roles")
def save_fiscal_roles(
    request: Request,
    fiscal_id: PathId,
    roles: Annotated[list[str] | None, Form()] = None,
    search: Annotated[str, Form(max_length=200)] = "",
    department: Annotated[str, Form(max_length=200)] = "",
    role: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Grava os perfis elevados de um fiscal e volta à lista filtrada.

    Quem retira de si o perfil do modo em uso volta ao modo Fiscal, que não abre
    a lista: por isso vai para a página inicial.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        fiscal_id (int): Fiscal cujos perfis mudam.
        roles (list[str] | None): Perfis marcados; nenhum retira todos.
        search (str): Filtro da lista, devolvido no redirecionamento.
        department (str): Filtro da lista, devolvido no redirecionamento.
        role (str): Filtro da lista, devolvido no redirecionamento.

    Returns:
        RedirectResponse: A lista, ou a página inicial, com o aviso do resultado.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 fora do modo
            elevado ou 503 se o banco falhar.
    """
    permissions = fetch_permissions(request)
    if not permissions.is_elevated:
        raise HTTPException(403, _DENIED)
    chosen = roles or []
    try:
        name = FiscalDirectory().update_roles(fiscal_id, chosen)
    except FiscalRolesError as error:
        if error.unavailable:
            raise HTTPException(503, str(error)) from error
        notify(request, "Os perfis não foram alterados", str(error), kind="falha")
    else:
        labels = [ROLES[key] for key in GLOBAL_ROLES if key in chosen]
        notify(
            request,
            "Perfis atualizados",
            f"{name} agora tem: "
            f"{', '.join(labels) if labels else 'só o acesso de fiscal'}.",
        )
        is_own = fiscal_id == request.session["fiscal_id"]
        if is_own and permissions.role not in chosen:
            request.session["active_role"] = DEFAULT_ROLE
            return RedirectResponse(request.url_for("index"), status_code=303)
    filters = FiscalFilters.parse(search=search, department=department, role=role)
    query = urlencode(filters.as_query())
    target = str(request.url_for("fiscais"))
    return RedirectResponse(f"{target}?{query}" if query else target, status_code=303)
