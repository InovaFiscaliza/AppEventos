"""Valida, registra e atualiza um evento com sua equipe e seu município."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from psycopg import Error
from psycopg.errors import ForeignKeyViolation
from pydantic import BaseModel

from src.infra.db_handler import DbRow
from src.modules.eventos.comprovante_acao import ler_comprovante
from src.modules.eventos.evento_handler import EventoHandler
from src.modules.eventos.municipio_por_coordenadas import identificar_municipio
from src.utils import api_efiscaliza

TAMANHO_MAXIMO_NOME = 200
_MAIOR_INTEIRO = 2_147_483_647  # Limite do tipo INTEGER do PostgreSQL.

# Restrições violadas quando um fiscal deixa de existir antes da gravação.
_ERROS_FISCAL_REMOVIDO = {
    "FK_TB_EVENTO_TB_FISCAL_RESPONSAVEL": "O fiscal selecionado não está mais disponível.",
    "FK_TB_EVENTO_FISCAL_TB_FISCAL": "Um dos fiscais da equipe não está mais disponível.",
}


class DadosCadastroEvento(BaseModel):
    """Agrupa os valores recebidos para cadastrar o evento.

    Args:
        nome (str): Nome do evento.
        data_inicio (str): Data inicial em formato ISO ou texto vazio.
        data_fim (str): Data final em formato ISO ou texto vazio.
        latitude (str): Latitude em graus decimais ou texto vazio.
        longitude (str): Longitude em graus decimais ou texto vazio.
        id_fiscal_responsavel (str): ID do responsável ou texto vazio.
        teste_etiquetagem (str): Indicador de teste, 0 ou 1.
        observacao (str): Texto livre sobre o evento.
        ids_fiscais (list[str]): IDs dos fiscais selecionados.
        codigo_acao (str): Código numérico da ação ou texto vazio.
        comprovante_acao (str): Comprovante emitido na consulta da ação.

    Returns:
        DadosCadastroEvento: Valores ainda sujeitos às regras de validação.
    """

    nome: str = ""
    data_inicio: str = ""
    data_fim: str = ""
    latitude: str = ""
    longitude: str = ""
    id_fiscal_responsavel: str = ""
    teste_etiquetagem: str = "0"
    observacao: str = ""
    ids_fiscais: list[str] = []
    codigo_acao: str = ""
    comprovante_acao: str = ""


class ErroCadastro(ValueError):
    """Indica por que o cadastro não foi concluído.

    Args:
        mensagem (str): Motivo da falha.
        municipio (str | None): Município já identificado, se houver.
        indisponivel (bool): True quando uma dependência falhou e False quando
            o usuário pode corrigir os dados.

    Returns:
        ErroCadastro: Erro com o município para reapresentar no formulário.
    """

    def __init__(
        self, mensagem: str, municipio: str | None = None, *, indisponivel: bool = False
    ) -> None:
        super().__init__(mensagem)
        self.municipio = municipio
        self.indisponivel = indisponivel


def _converter_data(valor: str) -> date | None:
    """Converte uma data enviada pelo formulário.

    Args:
        valor (str): Data em formato ISO ou texto vazio.

    Returns:
        date | None: Data convertida ou None se o campo estiver vazio.

    Raises:
        ErroCadastro: Se o valor preenchido não for uma data válida.
    """
    try:
        return date.fromisoformat(valor) if valor else None
    except ValueError as erro:
        raise ErroCadastro("Informe datas válidas.") from erro


def _converter_coordenada(valor: str, limite: int) -> Decimal:
    """Converte uma coordenada para a precisão gravada em TB_EVENTO.

    Args:
        valor (str): Coordenada em graus decimais.
        limite (int): Maior valor absoluto permitido.

    Returns:
        Decimal: Coordenada com seis casas decimais.

    Raises:
        ErroCadastro: Se o valor não for numérico ou exceder o limite.
    """
    try:
        coordenada = Decimal(valor)
    except InvalidOperation as erro:
        raise ErroCadastro("Informe coordenadas válidas.") from erro
    if not coordenada.is_finite() or abs(coordenada) > limite:
        raise ErroCadastro("Informe coordenadas válidas.")
    return coordenada.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _converter_id(valor: str, mensagem: str) -> int:
    """Converte um identificador para o intervalo aceito pelo banco.

    Args:
        valor (str): Identificador enviado pelo formulário.
        mensagem (str): Mensagem exibida se o valor for inválido.

    Returns:
        int: Identificador positivo.

    Raises:
        ErroCadastro: Se o valor não for inteiro ou estiver fora do intervalo.
    """
    try:
        identificador = int(valor)
    except ValueError as erro:
        raise ErroCadastro(mensagem) from erro
    if not 1 <= identificador <= _MAIOR_INTEIRO:
        raise ErroCadastro(mensagem)
    return identificador


def _validar_nome(nome: str) -> str:
    """Valida o nome do evento.

    Args:
        nome (str): Nome enviado pelo formulário.

    Returns:
        str: Nome sem espaços nas extremidades.

    Raises:
        ErroCadastro: Se o nome estiver vazio ou for longo demais.
    """
    nome = nome.strip()
    if not nome:
        raise ErroCadastro("Informe o nome do evento.")
    if len(nome) > TAMANHO_MAXIMO_NOME:
        raise ErroCadastro(f"O nome do evento deve ter até {TAMANHO_MAXIMO_NOME} caracteres.")
    return nome


def _validar_periodo(inicio: str, fim: str) -> tuple[date | None, date | None]:
    """Valida as datas do evento, ambas opcionais.

    Args:
        inicio (str): Data inicial em formato ISO ou texto vazio.
        fim (str): Data final em formato ISO ou texto vazio.

    Returns:
        tuple[date | None, date | None]: Datas de início e fim.

    Raises:
        ErroCadastro: Se uma data for inválida ou o fim preceder o início.
    """
    data_inicio, data_fim = _converter_data(inicio), _converter_data(fim)
    if data_inicio and data_fim and data_fim < data_inicio:
        raise ErroCadastro("A data de fim não pode ser anterior à data de início.")
    return data_inicio, data_fim


def _validar_equipe(responsavel: str, fiscais: list[str]) -> tuple[int | None, set[int]]:
    """Valida o responsável e os fiscais do evento.

    Args:
        responsavel (str): ID do responsável ou texto vazio.
        fiscais (list[str]): IDs dos fiscais selecionados.

    Returns:
        tuple[int | None, set[int]]: Responsável, se houver, e equipe completa,
            que o inclui.

    Raises:
        ErroCadastro: Se algum identificador for inválido.
    """
    id_responsavel = None
    if responsavel:
        id_responsavel = _converter_id(responsavel, "Selecione um fiscal responsável válido.")
    equipe = {_converter_id(fiscal, "Selecione fiscais válidos para a equipe.") for fiscal in fiscais}
    if id_responsavel is not None:
        equipe.add(id_responsavel)
    return id_responsavel, equipe


def _validar_teste_etiquetagem(indicador: str) -> int:
    """Valida o indicador de teste de etiquetagem.

    Args:
        indicador (str): Valor enviado pelo formulário.

    Returns:
        int: 0 ou 1.

    Raises:
        ErroCadastro: Se o valor não for "0" nem "1".
    """
    if indicador not in ("0", "1"):
        raise ErroCadastro("Informe se o evento possui teste de etiquetagem.")
    return int(indicador)


def _localizar_evento(dados: DadosCadastroEvento, atual: DbRow | None) -> tuple[DbRow, str | None]:
    """Valida as coordenadas e identifica o município correspondente.

    Coordenadas iguais às gravadas conservam o município, sem nova consulta.

    Args:
        dados (DadosCadastroEvento): Valores recebidos do formulário.
        atual (DbRow | None): Evento gravado, ou None em um novo cadastro.

    Returns:
        tuple[DbRow, str | None]: Colunas de localização de TB_EVENTO e
            município para exibição. Os valores são None sem coordenadas.

    Raises:
        ErroCadastro: Se as coordenadas forem inválidas, se o município não
            for único ou se a consulta geográfica falhar.
        psycopg.Error: Se a leitura do cadastro de municípios falhar.
    """
    if not dados.latitude and not dados.longitude:
        return {"VR_LATITUDE": None, "VR_LONGITUDE": None, "CO_MUNICIPIO_IBGE": None}, None
    if not dados.latitude or not dados.longitude:
        raise ErroCadastro("Informe a latitude e a longitude.")

    ponto = {
        "VR_LATITUDE": _converter_coordenada(dados.latitude, 90),
        "VR_LONGITUDE": _converter_coordenada(dados.longitude, 180),
    }
    if atual and atual["MUNICIPIO"] and all(atual[coluna] == ponto[coluna] for coluna in ponto):
        return {**ponto, "CO_MUNICIPIO_IBGE": atual["CO_MUNICIPIO_IBGE"]}, str(atual["MUNICIPIO"])

    try:
        municipio = identificar_municipio(*map(float, ponto.values()))
    except RuntimeError as erro:
        mensagem = "Não foi possível consultar o município. Tente novamente."
        raise ErroCadastro(mensagem, indisponivel=True) from erro
    if municipio is None:
        raise ErroCadastro("Não foi possível identificar um município único para esse ponto.")
    nome = f"{municipio['nome']} ({municipio['uf']})"
    return {**ponto, "CO_MUNICIPIO_IBGE": municipio["codigo"]}, nome


def converter_codigo_acao(codigo: str) -> int | None:
    """Converte o código da ação enviado pelo formulário.

    Args:
        codigo (str): Código numérico.

    Returns:
        int | None: Código ou None quando não for um número aceito pelo banco.
    """
    codigo = codigo.strip()
    # int() também aceita sinais, separadores e algarismos de outros alfabetos.
    somente_digitos = codigo.isascii() and codigo.isdecimal() and len(codigo) <= 10
    return int(codigo) if somente_digitos and 1 <= int(codigo) <= _MAIOR_INTEIRO else None


def _validar_acao(
    codigo: str, comprovante: str, id_fiscal: int, municipio: str | None
) -> tuple[int | None, str | None]:
    """Confirma no eFiscaliza a ação de fiscalização, que é opcional.

    Args:
        codigo (str): Código numérico da ação ou texto vazio.
        comprovante (str): Comprovante emitido na consulta da ação.
        id_fiscal (int): Fiscal da sessão.
        municipio (str | None): Município a reapresentar em caso de erro.

    Returns:
        tuple[int | None, str | None]: Código e identificador textual da ação.
            Ambos são None quando o código não foi informado.

    Raises:
        ErroCadastro: Se o código for inválido, não corresponder à ação
            consultada pelo fiscal, a ação não existir ou a consulta ao eFiscaliza falhar.
    """
    if not codigo.strip():
        return None, None
    codigo_acao = converter_codigo_acao(codigo)
    if codigo_acao is None:
        raise ErroCadastro("Informe um código de ação válido.", municipio)
    if ler_comprovante(comprovante, codigo_acao, id_fiscal) is None:
        raise ErroCadastro(
            "O código não corresponde à ação consultada. Verifique a ação novamente.", municipio
        )

    try:
        acao = api_efiscaliza.consultar_acao(codigo_acao)
    except RuntimeError as erro:
        mensagem = "Não foi possível validar a ação no eFiscaliza."
        raise ErroCadastro(mensagem, municipio, indisponivel=True) from erro
    if acao is None:
        raise ErroCadastro("Nenhuma ação de inspeção encontrada para esse código.", municipio)
    return codigo_acao, acao.identificador


def _validar(
    dados: DadosCadastroEvento, id_fiscal: int, atual: DbRow | None
) -> tuple[DbRow, set[int], str | None]:
    """Aplica as regras comuns ao cadastro e à edição.

    Args:
        dados (DadosCadastroEvento): Valores recebidos do formulário.
        id_fiscal (int): Fiscal da sessão.
        atual (DbRow | None): Evento gravado, ou None em um novo cadastro.

    Returns:
        tuple[DbRow, set[int], str | None]: Colunas de TB_EVENTO, IDs da equipe
            e município para exibição.

    Raises:
        ErroCadastro: Se os dados forem inválidos ou uma consulta externa falhar.
        psycopg.Error: Se a leitura do cadastro de municípios falhar.
    """
    nome = _validar_nome(dados.nome)
    inicio, fim = _validar_periodo(dados.data_inicio, dados.data_fim)
    responsavel, equipe = _validar_equipe(dados.id_fiscal_responsavel, dados.ids_fiscais)
    teste_etiquetagem = _validar_teste_etiquetagem(dados.teste_etiquetagem)

    # As consultas externas só ocorrem depois que os campos locais são válidos.
    local, municipio = _localizar_evento(dados, atual)
    if atual and acao_mantida(dados, atual):
        codigo_acao, texto_acao = atual["CO_ACAO_FISCALIZACAO"], atual["TX_ACAO_FISCALIZACAO"]
    else:
        codigo_acao, texto_acao = _validar_acao(
            dados.codigo_acao, dados.comprovante_acao, id_fiscal, municipio
        )

    colunas = {
        "NO_EVENTO": nome,
        "DT_INICIO": inicio,
        "DT_FIM": fim,
        **local,
        "ID_FISCAL_RESPONSAVEL": responsavel,
        "IC_TESTE_ETIQUETAGEM": teste_etiquetagem,
        "TX_OBSERVACAO": dados.observacao or None,
        "CO_ACAO_FISCALIZACAO": codigo_acao,
        "TX_ACAO_FISCALIZACAO": texto_acao,
    }
    return colunas, equipe, municipio


def acao_mantida(dados: DadosCadastroEvento, atual: DbRow) -> bool:
    """Indica se o formulário conserva a ação já gravada, que dispensa nova verificação.

    Args:
        dados (DadosCadastroEvento): Valores recebidos do formulário.
        atual (DbRow): Evento gravado.

    Returns:
        bool: True quando o código é o mesmo. False quando o evento não tem ação.
    """
    codigo = atual["CO_ACAO_FISCALIZACAO"]
    return codigo is not None and converter_codigo_acao(dados.codigo_acao) == codigo


@contextmanager
def _traduzir_erro_de_banco(municipio: str | None) -> Iterator[None]:
    """Traduz as falhas de gravação em mensagens para o formulário.

    Args:
        municipio (str | None): Município a reapresentar em caso de erro.

    Returns:
        Iterator[None]: Contexto da gravação.

    Raises:
        ErroCadastro: Se um fiscal não existir mais ou a gravação falhar.
    """
    try:
        yield
    except Error as erro:
        fiscal_removido = None
        if isinstance(erro, ForeignKeyViolation):
            fiscal_removido = _ERROS_FISCAL_REMOVIDO.get(erro.diag.constraint_name)
        mensagem = fiscal_removido or "Não foi possível gravar o evento no banco de dados."
        raise ErroCadastro(mensagem, municipio, indisponivel=fiscal_removido is None) from erro


def cadastrar_evento(dados: DadosCadastroEvento, id_fiscal: int) -> None:
    """Valida os dados e grava o evento e a equipe em uma transação.

    Args:
        dados (DadosCadastroEvento): Valores recebidos para o cadastro.
        id_fiscal (int): Fiscal da sessão.

    Returns:
        None.

    Raises:
        ErroCadastro: Se os dados forem inválidos ou uma dependência falhar.
        psycopg.Error: Se a leitura do cadastro de municípios falhar.
        RuntimeError: Se a gravação não retornar o ID do evento.
    """
    colunas, equipe, municipio = _validar(dados, id_fiscal, None)
    with _traduzir_erro_de_banco(municipio), closing(EventoHandler()) as handler:
        handler.gravar_evento(colunas, equipe)


def atualizar_evento(atual: DbRow, dados: DadosCadastroEvento, id_fiscal: int) -> None:
    """Valida os dados e atualiza o evento e a equipe em uma transação.

    A autorização do fiscal deve ser conferida antes.

    Args:
        atual (DbRow): Evento lido por EventoHandler.buscar_evento.
        dados (DadosCadastroEvento): Valores recebidos do formulário.
        id_fiscal (int): Fiscal da sessão.

    Returns:
        None.

    Raises:
        ErroCadastro: Se os dados forem inválidos, o evento não existir mais ou
            uma dependência falhar.
        psycopg.Error: Se a leitura do cadastro de municípios falhar.
    """
    colunas, equipe, municipio = _validar(dados, id_fiscal, atual)
    with _traduzir_erro_de_banco(municipio), closing(EventoHandler()) as handler:
        encontrado = handler.atualizar_evento(int(atual["ID_EVENTO"]), colunas, equipe)
    if not encontrado:
        raise ErroCadastro("O evento não existe mais.", municipio)
