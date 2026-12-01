"""Consulta e edição de eventos já cadastrados."""

import logging
from contextlib import closing
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.eventos.acesso_eventos import AcessoEventos, consultar_acesso_eventos
from src.modules.eventos.cadastro_evento import (
    DadosCadastroEvento,
    ErroCadastro,
    acao_mantida,
    atualizar_evento,
)
from src.modules.eventos.comprovante_acao import emitir_comprovante
from src.modules.eventos.evento_handler import EventoHandler
from src.modules.eventos.resumo_evento import resumir_eventos
from src.modules.sessao import sessao_fiscal
from src.web.formulario_evento import recuperar_acao, renderizar_formulario
from src.web.renderizacao import templates

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(sessao_fiscal.sincronizar_sessao)])

IdEvento = Annotated[int, Path(ge=1, le=2_147_483_647)]


def _consultar_acesso(request: Request) -> AcessoEventos:
    """Consulta a autorização vigente do fiscal da sessão.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.

    Returns:
        AcessoEventos: Eventos e perfil em uso.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    id_fiscal = request.session.get("id_fiscal")
    if id_fiscal is None:
        raise HTTPException(401, "Sua identidade não foi reconhecida.")
    try:
        return consultar_acesso_eventos(id_fiscal, request.session.get("perfil_ativo", "fiscal"))
    except Error as erro:
        raise HTTPException(503, "Não foi possível consultar o acesso aos eventos.") from erro


def _carregar_evento(acesso: AcessoEventos, id_evento: int) -> DbRow:
    """Lê um evento acessível ao fiscal.

    Args:
        acesso (AcessoEventos): Autorização vigente.
        id_evento (int): Identificador do evento.

    Returns:
        DbRow: Evento com município e equipe.

    Raises:
        HTTPException: Com status 404 se o evento não existir ou não for
            acessível, sem distinguir os casos, ou 503 se o banco falhar.
    """
    evento = None
    if acesso.pode_consultar(id_evento):
        try:
            with closing(EventoHandler()) as handler:
                evento = handler.buscar_evento(id_evento)
        except Error as erro:
            raise HTTPException(503, "Não foi possível consultar o evento.") from erro
    if evento is None:
        raise HTTPException(404, "Evento não encontrado neste perfil.")
    return evento


def _acao_gravada(evento: DbRow, id_fiscal: int) -> dict[str, str]:
    """Apresenta a ação gravada no evento como já verificada.

    Args:
        evento (DbRow): Evento gravado.
        id_fiscal (int): Fiscal da sessão.

    Returns:
        dict[str, str]: Comprovante e texto da ação. Ambos são vazios quando o
            evento não tem ação.
    """
    codigo = evento["CO_ACAO_FISCALIZACAO"]
    if codigo is None:
        return {"comprovante_acao": "", "texto_acao": ""}
    texto = str(evento["TX_ACAO_FISCALIZACAO"] or codigo)
    return {"comprovante_acao": emitir_comprovante(int(codigo), texto, id_fiscal), "texto_acao": texto}


def _campos_do_evento(evento: DbRow, id_fiscal: int) -> dict[str, object]:
    """Converte o evento gravado nos valores dos campos do formulário.

    Args:
        evento (DbRow): Evento gravado.
        id_fiscal (int): Fiscal da sessão.

    Returns:
        dict[str, object]: Valores dos campos. Colunas nulas viram texto vazio.
    """
    def texto(coluna: str) -> str:
        valor = evento[coluna]
        # str() usa notação científica em decimais pequenos, como 0E-6.
        return "" if valor is None else f"{valor:f}" if isinstance(valor, Decimal) else str(valor)

    return {
        "nome": texto("NO_EVENTO"),
        "data_inicio": texto("DT_INICIO"),
        "data_fim": texto("DT_FIM"),
        "latitude": texto("VR_LATITUDE"),
        "longitude": texto("VR_LONGITUDE"),
        "municipio": evento["MUNICIPIO"],
        "id_fiscal_responsavel": texto("ID_FISCAL_RESPONSAVEL"),
        "teste_etiquetagem": texto("IC_TESTE_ETIQUETAGEM"),
        "observacao": texto("TX_OBSERVACAO"),
        "ids_fiscais": [str(fiscal) for fiscal in evento["EQUIPE"]],
        "codigo_acao": texto("CO_ACAO_FISCALIZACAO"),
        **_acao_gravada(evento, id_fiscal),
    }


def _renderizar_evento(
    request: Request, evento: DbRow, opcoes: dict, status_code: int = 200
) -> HTMLResponse:
    resposta = renderizar_formulario(
        request,
        {"tipo_consulta": "evento", "id_evento": evento["ID_EVENTO"], **opcoes},
        status_code,
        template="consulta/evento_consulta.html",
    )
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@router.get("/consulta", response_class=HTMLResponse, name="consulta")
@router.get(
    "/consulta/teste-e-etiquetagem", response_class=HTMLResponse, name="consulta_teste_etiquetagem"
)
@router.get("/consulta/incidente", response_class=HTMLResponse, name="consulta_incidente")
@router.get("/consulta/emissao-suspeita", response_class=HTMLResponse, name="consulta_emissao_suspeita")
def exibir_consulta(request: Request) -> HTMLResponse:
    """Exibe o menu de consulta e indica o tipo selecionado, quando houver.

    Args:
        request (Request): Requisição da página inicial ou de um tipo de consulta.

    Returns:
        HTMLResponse: Menu de consulta com a página selecionada.
    """
    tipo = request.scope["route"].path.removeprefix("/consulta").lstrip("/")
    return templates.TemplateResponse(
        request=request, name="consulta/base.html", context={"tipo_consulta": tipo}
    )


@router.get("/consulta/evento", response_model=None, name="consulta_evento")
def listar_eventos(request: Request, todos: bool = False) -> HTMLResponse | RedirectResponse:
    """Abre o evento selecionado no cabeçalho ou lista os eventos acessíveis.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        todos (bool): Exibe a lista mesmo com um evento selecionado.

    Returns:
        HTMLResponse | RedirectResponse: Redirecionamento ao evento ativo ou
            lista, que pode ser vazia.

    Raises:
        HTTPException: Com status 401 sem identidade ou 503 se o banco falhar.
    """
    acesso = _consultar_acesso(request)
    id_evento = request.session.get("id_evento")
    if not todos and id_evento is not None and acesso.pode_consultar(id_evento):
        return RedirectResponse(f"evento/{id_evento}", status_code=303)
    try:
        eventos = resumir_eventos(int(evento["ID_EVENTO"]) for evento in acesso.eventos)
    except Error as erro:
        raise HTTPException(503, "Não foi possível consultar os eventos.") from erro
    return templates.TemplateResponse(
        request=request,
        name="consulta/eventos.html",
        context={"tipo_consulta": "evento", "eventos": eventos},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/consulta/evento/{id_evento}", response_class=HTMLResponse, name="consulta_evento_detalhe")
def consultar_evento(request: Request, id_evento: IdEvento, editar: bool = False) -> HTMLResponse:
    """Exibe um evento, editável quando solicitado e permitido.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        id_evento (int): Identificador do evento.
        editar (bool): Pede os campos editáveis. É ignorado sem permissão.

    Returns:
        HTMLResponse: Formulário preenchido.
    """
    acesso = _consultar_acesso(request)
    evento = _carregar_evento(acesso, id_evento)
    pode_editar = acesso.pode_editar(id_evento)
    return _renderizar_evento(request, evento, {
        **_campos_do_evento(evento, request.session["id_fiscal"]),
        "pode_editar": pode_editar,
        "somente_leitura": not (editar and pode_editar),
        "aviso": request.session.pop("aviso", None),
    })


@router.post("/consulta/evento/{id_evento}", response_model=None, name="salvar_consulta_evento")
def salvar_evento(
    request: Request, id_evento: IdEvento, dados: Annotated[DadosCadastroEvento, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava as alterações de um evento.

    A permissão é conferida de novo, pois o formulário não é confiável.

    Args:
        request (Request): Requisição com a sessão fiscal já sincronizada.
        id_evento (int): Identificador do evento.
        dados (DadosCadastroEvento): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com o erro encontrado, ou
            redirecionamento à consulta, que exibe o aviso de sucesso.

    Raises:
        HTTPException: Com status 401 sem identidade, 403 sem permissão para
            editar, 404 se o evento não for acessível ou 503 se o banco falhar.
    """
    acesso = _consultar_acesso(request)
    evento = _carregar_evento(acesso, id_evento)
    if not acesso.pode_editar(id_evento):
        raise HTTPException(403, "Seu perfil não permite editar este evento.")

    id_fiscal = request.session["id_fiscal"]
    try:
        atualizar_evento(evento, dados, id_fiscal)
    except (ErroCadastro, Error) as erro:
        if isinstance(erro, ErroCadastro):
            mensagem, municipio, indisponivel = str(erro), erro.municipio, erro.indisponivel
        else:
            logger.exception("Falha inesperada na edição de evento.")
            mensagem = "Não foi possível salvar as alterações. Tente novamente."
            municipio, indisponivel = None, True
        mantida = acao_mantida(dados, evento)
        acao = _acao_gravada(evento, id_fiscal) if mantida else recuperar_acao(dados, id_fiscal)
        opcoes = {
            **dados.model_dump(), **acao, "municipio": municipio, "erro": mensagem, "pode_editar": True,
        }
        return _renderizar_evento(request, evento, opcoes, 503 if indisponivel else 400)

    request.session["aviso"] = {
        "tipo": "sucesso",
        "titulo": "Evento atualizado",
        "texto": f"As alterações de {dados.nome.strip()} foram salvas.",
    }
    # Quem sai da equipe ou da coordenação pode perder o acesso ao próprio evento.
    try:
        acessivel = _consultar_acesso(request).pode_consultar(id_evento)
    except HTTPException:
        acessivel = False
    return RedirectResponse(str(id_evento) if acessivel else "../../", status_code=303)
