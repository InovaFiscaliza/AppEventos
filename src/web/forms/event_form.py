"""Renderiza o formulário de evento usado no cadastro e na consulta."""

from contextlib import closing
from posixpath import dirname, relpath
from typing import Literal

from fastapi import Request
from fastapi.responses import HTMLResponse
from psycopg import Error

from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import EventFormData
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.web.rendering import render_page

# Tela que inclui o formulário e variáveis que marcam o módulo no menu.
_FORM_PAGES = {
    # No cadastro, o seletor do cabeçalho fica travado: o evento ainda não existe.
    "registration": (
        "registration/event_reg.html",
        {"registration_type": "evento", "event_selector_label": "Novo evento"},
    ),
    "query": ("query/event_query_detail.html", {"query_type": "evento"}),
}


def render_event_form(
    request: Request,
    context: dict | None = None,
    *,
    page: Literal["registration", "query"] = "registration",
    status_code: int = 200,
) -> HTMLResponse:
    """Renderiza a tela de cadastro ou de consulta com o formulário de evento.

    Args:
        request (Request): Requisição usada para renderizar o template.
        context (dict | None): Valores dos campos e opções da tela.
        page (Literal["registration", "query"]): Tela que inclui o formulário.
        status_code (int): Código HTTP da resposta.

    Returns:
        HTMLResponse: Tela com os fiscais cadastrados.

    Raises:
        psycopg.Error: Se a lista de fiscais falhar em uma resposta diferente de 503.
    """
    try:
        with closing(FiscalHandler()) as handler:
            fiscais = handler.list_fiscais_for_event()
    except Error:
        if status_code != 503:
            raise
        fiscais = []

    # O navegador resolve o caminho relativo mesmo quando o proxy remove
    # o prefixo público antes de encaminhar a requisição ao FastAPI.
    origin = dirname(request.scope["route"].path)
    url_path_for = request.app.url_path_for
    template, page_context = _FORM_PAGES[page]
    return render_page(
        request,
        template,
        {
            **page_context,
            "fiscais": fiscais,
            "municipality_lookup_url": relpath(url_path_for("lookup_municipality"), start=origin),
            "action_lookup_url": relpath(url_path_for("lookup_inspection_action"), start=origin),
            **(context or {}),
        },
        status_code=status_code,
    )


def recover_action(data: EventFormData, fiscal_id: int) -> dict[str, str]:
    """Recupera a ação já consultada para reapresentá-la no formulário.

    Args:
        data (EventFormData): Campos enviados pelo formulário.
        fiscal_id (int): Fiscal da sessão.

    Returns:
        dict[str, str]: Comprovante e texto da ação. Ambos são vazios quando o
            comprovante não corresponde ao código.
    """
    code = EventRegistration.parse_action_code(data.action_code)
    text = ActionReceipt().read(data.action_receipt, code, fiscal_id) if code else None
    return {
        "action_receipt": data.action_receipt if text else "",
        "action_text": text or "",
    }
