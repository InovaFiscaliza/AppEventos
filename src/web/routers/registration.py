"""Exibe a navegação de cadastro e as páginas dos formulários em preparação."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from src.modules.session.user_session import UserSession
from src.web.rendering import render_page

router = APIRouter(dependencies=[Depends(UserSession().sync)])


@router.get("/cadastro", response_class=HTMLResponse, name="registration")
@router.get("/cadastro/teste-e-etiquetagem", response_class=HTMLResponse, name="registration_labeling_test")
@router.get("/cadastro/incidente", response_class=HTMLResponse, name="registration_incident")
@router.get("/cadastro/emissao-suspeita", response_class=HTMLResponse, name="registration_suspicious_emission")

def show_registration(request: Request) -> HTMLResponse:
    """Exibe o menu e indica o tipo selecionado, quando houver.

    Args:
        request (Request): Requisição da página inicial ou de um tipo de cadastro.

    Returns:
        HTMLResponse: Menu de cadastro com a página selecionada.
    """
    route = request.scope["route"].path
    registration_type = route.removeprefix("/cadastro").lstrip("/")
    return render_page(request, "cadastro/base.html", {"registration_type": registration_type})
