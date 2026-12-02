"""Página inicial da aplicação."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from src.modules.session.user_session import UserSession
from src.web.rendering import render_page

router = APIRouter(dependencies=[Depends(UserSession().sync)])


@router.get("/", response_class=HTMLResponse, name="index")
def index(request: Request) -> HTMLResponse:
    """Exibe a página inicial com o contexto da identidade do usuário.

    O aviso do último cadastro é retirado da sessão para aparecer uma única vez.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        HTMLResponse: Página inicial com o cabeçalho de eventos e perfis.
    """
    return render_page(request, "index.html", {"notice": request.session.pop("notice", None)})
