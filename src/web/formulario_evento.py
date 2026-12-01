"""Monta o formulário de evento usado no cadastro e na consulta."""

from contextlib import closing
from posixpath import dirname, relpath

from fastapi import Request
from fastapi.responses import HTMLResponse
from psycopg import Error

from src.modules.eventos.cadastro_evento import DadosCadastroEvento, converter_codigo_acao
from src.modules.eventos.comprovante_acao import ler_comprovante
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.web.renderizacao import templates


def renderizar_formulario(
    request: Request,
    dados: dict | None = None,
    status_code: int = 200,
    *,
    template: str = "cadastro/evento_novo.html",
) -> HTMLResponse:
    """Renderiza uma tela que contém o formulário de evento.

    Args:
        request (Request): Requisição usada para renderizar o template.
        dados (dict | None): Valores dos campos e opções da tela.
        status_code (int): Código HTTP da resposta.
        template (str): Tela que inclui o formulário.

    Returns:
        HTMLResponse: Tela com os fiscais cadastrados.

    Raises:
        psycopg.Error: Se a lista de fiscais falhar em uma resposta diferente de 503.
    """
    try:
        with closing(FiscalHandler()) as handler:
            fiscais = handler.listar_fiscais_para_evento()
    except Error:
        if status_code != 503:
            raise
        fiscais = []

    # O navegador resolve o caminho relativo mesmo quando o proxy remove
    # o prefixo público antes de encaminhar a requisição ao FastAPI.
    origem = dirname(request.scope["route"].path)
    rotas = request.app.url_path_for
    contexto = {
        "fiscais": fiscais,
        "consulta_municipio_url": relpath(rotas("consultar_municipio"), start=origem),
        "consulta_acao_url": relpath(rotas("consultar_acao_fiscalizacao"), start=origem),
        **(dados or {}),
    }
    if template.startswith("cadastro/"):
        contexto["tipo_cadastro"] = "evento"
    return templates.TemplateResponse(
        request=request, name=template, context=contexto, status_code=status_code
    )


def recuperar_acao(dados: DadosCadastroEvento, id_fiscal: int) -> dict[str, str]:
    """Recupera a ação já consultada para reapresentá-la no formulário.

    Args:
        dados (DadosCadastroEvento): Campos enviados pelo formulário.
        id_fiscal (int): Fiscal da sessão.

    Returns:
        dict[str, str]: Comprovante e texto da ação. Ambos são vazios quando o
            comprovante não corresponde ao código.
    """
    codigo = converter_codigo_acao(dados.codigo_acao)
    texto = ler_comprovante(dados.comprovante_acao, codigo, id_fiscal) if codigo else None
    return {
        "comprovante_acao": dados.comprovante_acao if texto else "",
        "texto_acao": texto or "",
    }
