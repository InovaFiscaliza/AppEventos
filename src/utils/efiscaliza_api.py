"""Consulta ações de fiscalização na API interna do eFiscaliza.

O módulo lê uma credencial local, faz a requisição por HTTPS e extrai o
identificador textual da ação e os nomes selecionados de seus fiscais.
"""

import base64
import json
import os
import ssl
from dataclasses import dataclass
from datetime import date, datetime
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

_ACTIONS_URL = "https://appsnet.anatel.gov.br/eFiscaliza_API/rest/servico/acoes/"
_CREDENTIAL_FILE = (
    Path(__file__).resolve().parents[1] / ".secret" / ".secret_efiscaliza"
)
_TIMEOUT = 15  # Segundos.
_ACTION_NOT_FOUND = "Nenhuma ação de inspeção encontrada."


@dataclass(frozen=True)
class InspectionAction:
    """Reúne os dados de inspeção aproveitados no cadastro de eventos.

    Args:
        identifier (str): Código textual da ação fornecido pelo eFiscaliza.
        responsible (tuple[str, ...]): Nomes selecionados como responsáveis.
            Pode ser vazia.
        participants (tuple[str, ...]): Nomes da equipe, sem os responsáveis.
            Pode ser vazia.
        name (str): Nome da atividade de inspeção. Pode ser vazio.
        start_date (date | None): Data de início desejada, se informada.
        end_date (date | None): Data de fim desejada, se informada.

    Returns:
        InspectionAction: Identificador, equipe, nome e datas da ação.
    """

    identifier: str
    responsible: tuple[str, ...]
    participants: tuple[str, ...]
    name: str = ""
    start_date: date | None = None
    end_date: date | None = None


def _read_user() -> str:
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
    entry = _CREDENTIAL_FILE.read_text(encoding="utf-8-sig").strip()
    key, separator, value = entry.partition("=" if "=" in entry else ":")
    if separator and key.strip().strip("\"'") != "user":
        raise ValueError("Entrada de usuário do eFiscaliza inválida.")

    user = value if separator else key
    user = user.strip().removesuffix(",").strip().strip("\"'")
    if not user:
        raise ValueError("Usuário do eFiscaliza ausente.")
    return user


def _create_tls_context() -> ssl.SSLContext:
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
    context = ssl.create_default_context()
    configured_ca = os.environ.get("EFISCALIZA_CA_FILE")
    local_ca = _CREDENTIAL_FILE.with_name("efiscaliza-ca.pem")
    if configured_ca:
        context.load_verify_locations(cafile=configured_ca)
    elif local_ca.is_file():
        context.load_verify_locations(cafile=local_ca)
    return context


def _create_client() -> OpenerDirector:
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
    client = OpenerDirector()
    for handler in (
        ProxyHandler(),
        HTTPSHandler(context=_create_tls_context()),
        HTTPErrorProcessor(),
        HTTPDefaultErrorHandler(),
    ):
        client.add_handler(handler)
    return client


def _create_request(code: int) -> Request:
    """Monta a requisição autenticada por HTTP Basic com senha vazia.

    Args:
        code (int): Código numérico da ação de fiscalização.

    Returns:
        Request: Requisição GET da ação.

    Raises:
        OSError: Se o arquivo de credencial não puder ser lido.
        ValueError: Se a credencial for inválida.
    """
    credential = base64.b64encode(f"{_read_user()}:".encode()).decode("ascii")
    return Request(
        f"{_ACTIONS_URL}{code}",
        headers={"Authorization": f"Basic {credential}", "Accept": "application/json"},
    )


def _selected_names(field: object) -> tuple[str, ...]:
    """Extrai os nomes das opções selecionadas no eFiscaliza.

    Args:
        field (object): Lista de opções ou objeto que a contém em `value`.

    Returns:
        tuple[str, ...]: Nomes da chave `Label`, na ordem de origem e sem
            espaços nas extremidades. É vazia se não houver nomes válidos.
    """
    options = field.get("value") if isinstance(field, dict) else field
    if not isinstance(options, list):
        return ()
    labels = [option.get("Label") for option in options if isinstance(option, dict)]
    return tuple(
        label.strip() for label in labels if isinstance(label, str) and label.strip()
    )


def _read_identifier(action: dict) -> str:
    """Lê o código textual da ação.

    Args:
        action (dict): Ação retornada pelo serviço.

    Returns:
        str: Código sem espaços nas extremidades.

    Raises:
        ValueError: Se a ação não possuir código textual.
    """
    code = action.get("coInspecAcao")
    identifier = code.get("value") if isinstance(code, dict) else None
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("A ação não possui código textual.")
    return identifier.strip()


def _read_name(action: dict) -> str:
    """Lê o nome da atividade de inspeção.

    Args:
        action (dict): Ação retornada pelo serviço.

    Returns:
        str: Nome em uma linha, sem espaços repetidos. Vazio quando ausente.
    """
    activity = action.get("deInspecAtividade")
    name = activity.get("value") if isinstance(activity, dict) else None
    return " ".join(name.split()) if isinstance(name, str) else ""


def _read_participants(action: dict, responsible: tuple[str, ...]) -> tuple[str, ...]:
    """Lê a equipe da ação, sem os responsáveis.

    Args:
        action (dict): Ação retornada pelo serviço.
        responsible (tuple[str, ...]): Nomes a excluir, sem distinção de caixa.

    Returns:
        tuple[str, ...]: Nomes sem duplicatas. Pode ser vazia.
    """
    # No campo do responsável, value é o selecionado e possible_values, a equipe.
    responsible_field = action.get("noFiscalResponsavel")
    team = (
        responsible_field.get("possible_values")
        if isinstance(responsible_field, dict)
        else None
    )
    if team is None:
        team = action.get("noFiscalParticipante") or action.get(
            "noFiscaisParticipantes"
        )

    excluded = {name.casefold() for name in responsible}
    names = dict.fromkeys(_selected_names(team))
    return tuple(name for name in names if name.casefold() not in excluded)


def _read_date(action: dict, field: str) -> date | None:
    """Lê uma data da ação, que o eFiscaliza envia como texto "dd/mm/aaaa".

    Args:
        action (dict): Ação retornada pelo serviço.
        field (str): Nome do campo, como `dtInicioDesejado`.

    Returns:
        date | None: Data informada, ou None quando ausente, vazia ou inválida.
    """
    entry = action.get(field)
    value = entry.get("value") if isinstance(entry, dict) else None
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%d/%m/%Y").date()
    except ValueError:
        # Uma data malformada não invalida o restante da ação.
        return None


def _parse_response(data: object) -> InspectionAction | None:
    """Interpreta a resposta de uma consulta de ação de fiscalização.

    Args:
        data (object): Conteúdo JSON já decodificado.

    Returns:
        InspectionAction | None: Ação com código textual e fiscais informados,
            ou None quando o serviço indica explicitamente que ela não existe.

    Raises:
        ValueError: Se a estrutura for inválida, se o serviço indicar falha
            ou se a ação não possuir código textual.
    """
    result = data.get("resultado") if isinstance(data, dict) else None
    actions = data.get("acaoInspecao") if isinstance(data, dict) else None
    if not isinstance(result, dict) or not isinstance(actions, list):
        # A resposta veio do serviço, não do chamador: é valor inválido, não tipo.
        raise ValueError("Resposta do eFiscaliza inválida.")  # noqa: TRY004

    success = result.get("sucesso")
    if success is False and not actions and result.get("mensagem") == _ACTION_NOT_FOUND:
        return None
    if success is not True or len(actions) != 1 or not isinstance(actions[0], dict):
        raise ValueError("Resposta do eFiscaliza inválida.")

    action = actions[0]
    responsible = _selected_names(action.get("noFiscalResponsavel"))
    return InspectionAction(
        identifier=_read_identifier(action),
        responsible=responsible,
        participants=_read_participants(action, responsible),
        name=_read_name(action),
        start_date=_read_date(action, "dtInicioDesejado"),
        end_date=_read_date(action, "dtFimDesejado"),
    )


def fetch_action(code: int) -> InspectionAction | None:
    """Consulta uma ação de fiscalização pelo código numérico.

    Args:
        code (int): Código numérico da ação de fiscalização.

    Returns:
        InspectionAction | None: Ação encontrada ou None para a resposta
            explícita de ação inexistente.

    Raises:
        RuntimeError: Se a credencial ou a CA for inválida, a conexão ou o
            serviço falhar, ou a resposta for inválida.
    """
    try:
        request = _create_request(code)
        with _create_client().open(request, timeout=_TIMEOUT) as response:
            return _parse_response(json.load(response))
    except (HTTPException, OSError, ValueError):
        # A causa é omitida para não expor detalhes da integração.
        raise RuntimeError("Não foi possível consultar o eFiscaliza.") from None
