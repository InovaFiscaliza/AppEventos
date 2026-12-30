"""Renderiza as páginas da aplicação com o ambiente Jinja2 compartilhado.

Todas as rotas que devolvem HTML chamam `render_page` elas mesmas; funções
auxiliares só montam o contexto. Assim o contexto do cabeçalho, o status e o
controle de cache são aplicados da mesma forma em todas as telas.
"""

from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader, PrefixLoader, select_autoescape

from src.web.layout.header import header_context_processor

# Cada pasta de src/web guarda seus templates em <pasta>/templates; o nome começa pela
# pasta ("events/event_list.html" está em src/web/events/templates/event_list.html). As
# páginas ficam na raiz de templates/ e os pedaços incluídos nelas, em partials/.
_loader = PrefixLoader(
    {
        templates_dir.parent.name: FileSystemLoader(templates_dir)
        for templates_dir in Path(__file__).resolve().parent.parent.glob("*/templates")
    }
)
# Todas as telas recebem o perfil e os eventos exibidos no cabeçalho.
_templates = Jinja2Templates(
    env=Environment(loader=_loader, autoescape=select_autoescape()),
    context_processors=[header_context_processor],
)


def render_page(
    request: Request,
    template: str,
    context: dict | None = None,
    *,
    status_code: int = 200,
) -> HTMLResponse:
    """Renderiza uma página da aplicação.

    As respostas não ficam em cache no navegador: o cabeçalho de toda página
    mostra o perfil e os eventos da sessão, que mudam a cada troca de contexto.

    Args:
        request (Request): Requisição usada para renderizar o template.
        template (str): Nome do template, prefixado pela área
            (`events/event_list.html`).
        context (dict | None): Variáveis da página, além das do cabeçalho.
        status_code (int): Código HTTP da resposta.

    Returns:
        HTMLResponse: Página renderizada.
    """
    return _templates.TemplateResponse(
        request=request,
        name=template,
        # Cópia: o Starlette grava a requisição e o cabeçalho no dicionário recebido,
        # que pode ser uma constante compartilhada entre usuários.
        context=dict(context or {}),
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )
