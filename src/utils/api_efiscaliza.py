"""Consulta ações de fiscalização na API interna do eFiscaliza.

O módulo lê uma credencial local, faz a requisição por HTTPS e extrai o
identificador textual da ação e os nomes selecionados de seus fiscais.
"""

import base64
import json
import os
import ssl
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.request import (
    HTTPDefaultErrorHandler,
    HTTPErrorProcessor,
    HTTPSHandler,
    OpenerDirector,
    ProxyHandler,
    Request,
)

_URL_ACOES = "https://appsnet.anatel.gov.br/eFiscaliza_API/rest/servico/acoes/"
_ARQUIVO_CREDENCIAL = Path(__file__).resolve().parents[1] / ".secret" / ".secret_efiscaliza"
_TEMPO_LIMITE = 15  # Segundos.
_ACAO_INEXISTENTE = "Nenhuma ação de inspeção encontrada."


@dataclass(frozen=True)
class AcaoFiscalizacao:
    """Reúne os dados de inspeção aproveitados no cadastro de eventos.

    Args:
        identificador (str): Código textual da ação fornecido pelo eFiscaliza.
        responsaveis (tuple[str, ...]): Nomes selecionados como responsáveis.
            Pode ser vazia.
        participantes (tuple[str, ...]): Nomes da equipe, sem os responsáveis.
            Pode ser vazia.
        nome (str): Nome da atividade de inspeção. Pode ser vazio.

    Returns:
        AcaoFiscalizacao: Identificador, equipe e nome da ação.
    """

    identificador: str
    responsaveis: tuple[str, ...]
    participantes: tuple[str, ...]
    nome: str = ""


def _ler_usuario() -> str:
    """Lê o usuário da integração no arquivo de credencial.

    O arquivo contém só o usuário ou uma entrada `user` separada por `=` ou `:`.

    Args:
        None.

    Returns:
        str: Nome do usuário.

    Raises:
        OSError: Se o arquivo não puder ser lido.
        ValueError: Se a entrada for inválida ou o usuário estiver ausente.
    """
    registro = _ARQUIVO_CREDENCIAL.read_text(encoding="utf-8-sig").strip()
    chave, separador, valor = registro.partition("=" if "=" in registro else ":")
    if separador and chave.strip().strip("\"'") != "user":
        raise ValueError("Entrada de usuário do eFiscaliza inválida.")

    usuario = valor if separador else chave
    usuario = usuario.strip().removesuffix(",").strip().strip("\"'")
    if not usuario:
        raise ValueError("Usuário do eFiscaliza ausente.")
    return usuario


def _criar_contexto_tls() -> ssl.SSLContext:
    """Cria o contexto TLS que reconhece a CA interna.

    A CA vem de `EFISCALIZA_CA_FILE` ou, sem a variável, do arquivo
    `efiscaliza-ca.pem` ao lado da credencial, quando existir.

    Args:
        None.

    Returns:
        ssl.SSLContext: Contexto com a verificação padrão e a CA adicional.

    Raises:
        OSError: Se o arquivo da CA não puder ser carregado.
    """
    contexto = ssl.create_default_context()
    ca_configurada = os.environ.get("EFISCALIZA_CA_FILE")
    ca_local = _ARQUIVO_CREDENCIAL.with_name("efiscaliza-ca.pem")
    if ca_configurada:
        contexto.load_verify_locations(cafile=ca_configurada)
    elif ca_local.is_file():
        contexto.load_verify_locations(cafile=ca_local)
    return contexto


def _criar_cliente() -> OpenerDirector:
    """Cria o cliente HTTPS, que trata redirecionamentos como erro.

    O cliente padrão do urllib segue redirecionamentos e reenvia o cabeçalho
    de autenticação ao destino, mesmo em outro servidor. Por isso os
    componentes são escolhidos aqui, sem o tratador de redirecionamento.

    Args:
        None.

    Returns:
        OpenerDirector: Cliente com suporte a proxy e à CA interna.

    Raises:
        OSError: Se o arquivo da CA não puder ser carregado.
    """
    cliente = OpenerDirector()
    for componente in (
        ProxyHandler(),
        HTTPSHandler(context=_criar_contexto_tls()),
        HTTPErrorProcessor(),
        HTTPDefaultErrorHandler(),
    ):
        cliente.add_handler(componente)
    return cliente


def _criar_pedido(codigo: int) -> Request:
    """Monta a requisição autenticada por HTTP Basic com senha vazia.

    Args:
        codigo (int): Código numérico da ação de fiscalização.

    Returns:
        Request: Requisição GET da ação.

    Raises:
        OSError: Se o arquivo de credencial não puder ser lido.
        ValueError: Se a credencial for inválida.
    """
    credencial = base64.b64encode(f"{_ler_usuario()}:".encode()).decode("ascii")
    return Request(
        f"{_URL_ACOES}{codigo}",
        headers={"Authorization": f"Basic {credencial}", "Accept": "application/json"},
    )


def _nomes_selecionados(campo: object) -> tuple[str, ...]:
    """Extrai os nomes das opções selecionadas no eFiscaliza.

    Args:
        campo (object): Lista de opções ou objeto que a contém em `value`.

    Returns:
        tuple[str, ...]: Nomes da chave `Label`, na ordem de origem e sem
            espaços nas extremidades. É vazia se não houver nomes válidos.
    """
    opcoes = campo.get("value") if isinstance(campo, dict) else campo
    if not isinstance(opcoes, list):
        return ()
    rotulos = [opcao.get("Label") for opcao in opcoes if isinstance(opcao, dict)]
    return tuple(
        rotulo.strip() for rotulo in rotulos if isinstance(rotulo, str) and rotulo.strip()
    )


def _ler_identificador(acao: dict) -> str:
    """Lê o código textual da ação.

    Args:
        acao (dict): Ação retornada pelo serviço.

    Returns:
        str: Código sem espaços nas extremidades.

    Raises:
        ValueError: Se a ação não possuir código textual.
    """
    codigo = acao.get("coInspecAcao")
    identificador = codigo.get("value") if isinstance(codigo, dict) else None
    if not isinstance(identificador, str) or not identificador.strip():
        raise ValueError("A ação não possui código textual.")
    return identificador.strip()


def _ler_nome(acao: dict) -> str:
    """Lê o nome da atividade de inspeção.

    Args:
        acao (dict): Ação retornada pelo serviço.

    Returns:
        str: Nome em uma linha, sem espaços repetidos. Vazio quando ausente.
    """
    atividade = acao.get("deInspecAtividade")
    nome = atividade.get("value") if isinstance(atividade, dict) else None
    return " ".join(nome.split()) if isinstance(nome, str) else ""


def _ler_participantes(acao: dict, responsaveis: tuple[str, ...]) -> tuple[str, ...]:
    """Lê a equipe da ação, sem os responsáveis.

    Args:
        acao (dict): Ação retornada pelo serviço.
        responsaveis (tuple[str, ...]): Nomes a excluir, sem distinção de caixa.

    Returns:
        tuple[str, ...]: Nomes sem duplicatas. Pode ser vazia.
    """
    # No campo do responsável, value é o selecionado e possible_values, a equipe.
    responsavel = acao.get("noFiscalResponsavel")
    equipe = responsavel.get("possible_values") if isinstance(responsavel, dict) else None
    if equipe is None:
        equipe = acao.get("noFiscalParticipante") or acao.get("noFiscaisParticipantes")

    excluidos = {nome.casefold() for nome in responsaveis}
    nomes = dict.fromkeys(_nomes_selecionados(equipe))
    return tuple(nome for nome in nomes if nome.casefold() not in excluidos)


def _interpretar_resposta(dados: object) -> AcaoFiscalizacao | None:
    """Interpreta a resposta de uma consulta de ação de fiscalização.

    Args:
        dados (object): Conteúdo JSON já decodificado.

    Returns:
        AcaoFiscalizacao | None: Ação com código textual e fiscais informados,
            ou None quando o serviço indica explicitamente que ela não existe.

    Raises:
        ValueError: Se a estrutura for inválida, se o serviço indicar falha
            ou se a ação não possuir código textual.
    """
    resultado = dados.get("resultado") if isinstance(dados, dict) else None
    acoes = dados.get("acaoInspecao") if isinstance(dados, dict) else None
    if not isinstance(resultado, dict) or not isinstance(acoes, list):
        raise ValueError("Resposta do eFiscaliza inválida.")

    sucesso = resultado.get("sucesso")
    if sucesso is False and not acoes and resultado.get("mensagem") == _ACAO_INEXISTENTE:
        return None
    if sucesso is not True or len(acoes) != 1 or not isinstance(acoes[0], dict):
        raise ValueError("Resposta do eFiscaliza inválida.")

    acao = acoes[0]
    responsaveis = _nomes_selecionados(acao.get("noFiscalResponsavel"))
    return AcaoFiscalizacao(
        identificador=_ler_identificador(acao),
        responsaveis=responsaveis,
        participantes=_ler_participantes(acao, responsaveis),
        nome=_ler_nome(acao),
    )


def consultar_acao(codigo: int) -> AcaoFiscalizacao | None:
    """Consulta uma ação de fiscalização pelo código numérico.

    Args:
        codigo (int): Código numérico da ação de fiscalização.

    Returns:
        AcaoFiscalizacao | None: Ação encontrada ou None para a resposta
            explícita de ação inexistente.

    Raises:
        RuntimeError: Se a credencial ou a CA for inválida, a conexão ou o
            serviço falhar, ou a resposta for inválida.
    """
    try:
        pedido = _criar_pedido(codigo)
        with _criar_cliente().open(pedido, timeout=_TEMPO_LIMITE) as resposta:
            return _interpretar_resposta(json.load(resposta))
    except (HTTPException, OSError, ValueError):
        # A causa é omitida para não expor detalhes da integração.
        raise RuntimeError("Não foi possível consultar o eFiscaliza.") from None
