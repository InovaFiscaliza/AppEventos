"""Cadastro de eventos e consulta de município por coordenadas."""

import logging
from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg import Error

from src.modules.eventos.cadastro_evento import (
    TAMANHO_MAXIMO_NOME,
    DadosCadastroEvento,
    ErroCadastro,
    cadastrar_evento,
)
from src.modules.eventos.comprovante_acao import emitir_comprovante
from src.modules.eventos.municipio_por_coordenadas import identificar_municipio
from src.modules.eventos.sugestao_equipe import sugerir_equipe
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.sessao import sessao_fiscal
from src.utils import api_efiscaliza
from src.web.formulario_evento import recuperar_acao, renderizar_formulario

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(sessao_fiscal.sincronizar_sessao)])


@router.get("/eventos/novo", response_class=HTMLResponse, name="novo_evento")
@router.get("/cadastro/evento", response_class=HTMLResponse, name="cadastro_evento")
def novo_evento(request: Request) -> HTMLResponse:
    """Exibe o formulário de criação de evento.

    Args:
        request (Request): Requisição usada para renderizar o template.

    Returns:
        HTMLResponse: Formulário com os fiscais cadastrados.
    """
    return renderizar_formulario(request)


@router.get("/eventos/municipio", name="consultar_municipio")
def consultar_municipio(
    latitude: float = Query(ge=-90, le=90),
    longitude: float = Query(ge=-180, le=180),
) -> dict[str, int | str] | None:
    """Consulta o município cadastrado para o ponto informado.

    Args:
        latitude (float): Latitude em graus decimais, de -90 a 90.
        longitude (float): Longitude em graus decimais, de -180 a 180.

    Returns:
        dict[str, int | str] | None: Código IBGE, nome e UF de uma correspondência
            única, ou None quando o ponto não puder ser associado a um município.

    Raises:
        HTTPException: Com status 503 se a consulta ao Ibama falhar.
    """
    try:
        return identificar_municipio(latitude, longitude)
    except RuntimeError as erro:
        raise HTTPException(503, "Consulta de município indisponível.") from erro


@router.get("/eventos/acao-fiscalizacao", name="consultar_acao_fiscalizacao")
def consultar_acao_fiscalizacao(
    request: Request,
    codigo: int = Query(ge=1, le=2_147_483_647),
) -> dict:
    """Valida o código da ação e sugere os dados do evento.

    Args:
        request (Request): Requisição usada para identificar o fiscal da sessão.
        codigo (int): Código numérico informado no formulário.

    Returns:
        dict: Identificador textual, comprovante da consulta, nome e IDs locais
            sugeridos e indicação de participantes não associados.

    Raises:
        HTTPException: Com status 404 se a ação não existir ou 503 se a
            integração ou a consulta dos fiscais falhar.
    """
    try:
        acao = api_efiscaliza.consultar_acao(codigo)
        if acao is None:
            raise HTTPException(404, "Nenhuma ação de inspeção encontrada para esse código.")
        with closing(FiscalHandler()) as handler:
            fiscais = handler.listar_fiscais_para_evento()
        responsavel, participantes = sugerir_equipe(acao, fiscais)
    except (Error, RuntimeError) as erro:
        raise HTTPException(503, "Não foi possível consultar a ação no eFiscaliza.") from erro
    return {
        "identificador": acao.identificador,
        "comprovante": emitir_comprovante(
            codigo, acao.identificador, request.session.get("id_fiscal")
        ),
        "nome": acao.nome[:TAMANHO_MAXIMO_NOME],
        "responsavel": responsavel,
        "participantes": participantes,
        "equipe_incompleta": bool(acao.responsaveis and responsavel is None)
        or len(participantes) < len(acao.participantes),
    }


@router.post("/eventos/novo", name="salvar_evento", response_model=None)
@router.post("/cadastro/evento", name="salvar_cadastro_evento", response_model=None)
def salvar_evento(
    request: Request, dados: Annotated[DadosCadastroEvento, Form()]
) -> HTMLResponse | RedirectResponse:
    """Valida e grava o evento e os vínculos da equipe de fiscalização.

    Qualquer perfil pode cadastrar, desde que o usuário esteja identificado. O
    evento e a equipe são gravados em uma única transação.

    Args:
        request (Request): Requisição usada para renderizar erros no formulário.
        dados (DadosCadastroEvento): Campos enviados pelo formulário.

    Returns:
        HTMLResponse | RedirectResponse: Formulário com os valores e o erro
            encontrado, ou redirecionamento à página inicial, que exibe o
            aviso de sucesso.
    """
    id_fiscal = request.session.get("id_fiscal")
    if id_fiscal is None:
        contexto = {**dados.model_dump(), "erro": "Sua identidade não foi reconhecida."}
        return renderizar_formulario(request, contexto, 401)
    try:
        cadastrar_evento(dados, id_fiscal)
    except ErroCadastro as erro:
        contexto = {
            **dados.model_dump(),
            **recuperar_acao(dados, id_fiscal),
            "nome": dados.nome.strip(),
            "municipio": erro.municipio,
            "erro": str(erro),
        }
        status = 503 if erro.indisponivel else 400
        return renderizar_formulario(request, contexto, status)
    except (Error, RuntimeError):
        logger.exception("Falha inesperada no cadastro de evento.")
        contexto = {
            **dados.model_dump(),
            **recuperar_acao(dados, id_fiscal),
            "erro": "Não foi possível concluir o cadastro. Tente novamente.",
        }
        return renderizar_formulario(request, contexto, 503)

    request.session["aviso"] = {
        "tipo": "sucesso",
        "titulo": "Evento cadastrado",
        "texto": f"{dados.nome.strip()} foi cadastrado com sucesso.",
        "oferecer_novo": True,
    }
    # Os dois endpoints de gravação ficam um nível abaixo da raiz pública.
    return RedirectResponse(url="../", status_code=303)
