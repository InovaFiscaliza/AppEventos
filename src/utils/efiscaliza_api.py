"""Consulta ações de fiscalização na API interna do eFiscaliza.

O módulo lê uma credencial local, faz as requisições por HTTPS e extrai o
identificador textual da ação, os fiscais responsáveis e a equipe, reunida
no contexto de cada atividade de inspeção em que a ação se desdobra.
"""

import base64
import json
import os
import re
import ssl
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from http.client import HTTPException
from pathlib import Path
from typing import cast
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
# Limites das colunas de TB_FISCAL que recebem o perfil do responsável.
_MAX_NAME_LENGTH = 200
_MAX_EMAIL_LENGTH = 254
# A validação é apenas estrutural: um "@" entre dois trechos sem espaços.
_EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+")
_ACTIVITY_URL = "https://appsnet.anatel.gov.br/eFiscaliza_API/rest/servico/atividades/"


@dataclass(frozen=True)
class ResponsibleProfile:
    """Dados de cadastro do responsável pela ação, como o eFiscaliza os envia.

    Args:
        name (str): Nome do responsável.
        email (str | None): E-mail, se informado e válido.
        department (str | None): Sigla da lotação, como `GR01`, se informada.

    Returns:
        ResponsibleProfile: Perfil usado para completar o cadastro do fiscal.
    """

    name: str
    email: str | None
    department: str | None


@dataclass(frozen=True)
class InspectionAction:
    """Reúne os dados de inspeção aproveitados no cadastro de eventos.

    Args:
        identifier (str): Código textual da ação fornecido pelo eFiscaliza.
        responsible (tuple[str, ...]): Nomes selecionados como responsáveis.
            Pode ser vazia.
        participants (tuple[str, ...]): Nomes da equipe das atividades de
            inspeção, sem os responsáveis. Pode ser vazia.
        name (str): Nome da atividade de inspeção. Pode ser vazio.
        start_date (date | None): Data de início desejada, se informada.
        end_date (date | None): Data de fim desejada, se informada.
        responsible_profile (ResponsibleProfile | None): Nome, e-mail e lotação
            do responsável, quando a ação tem um só e o serviço os informa.

    Returns:
        InspectionAction: Identificador, equipe, nome e datas da ação.
    """

    identifier: str
    responsible: tuple[str, ...]
    participants: tuple[str, ...]
    name: str = ""
    start_date: date | None = None
    end_date: date | None = None
    responsible_profile: ResponsibleProfile | None = None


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


def _create_headers() -> dict[str, str]:
    """Monta os cabeçalhos da autenticação HTTP Basic com senha vazia.

    Args:
        None.

    Returns:
        dict[str, str]: Cabeçalhos `Authorization` e `Accept`.

    Raises:
        OSError: Se o arquivo de credencial não puder ser lido.
        ValueError: Se a credencial for inválida.
    """
    credential = base64.b64encode(f"{_read_user()}:".encode()).decode("ascii")
    return {"Authorization": f"Basic {credential}", "Accept": "application/json"}


def _get_json(client: OpenerDirector, url: str, headers: dict[str, str]) -> object:
    """Faz uma requisição GET e decodifica o JSON da resposta.

    Args:
        client (OpenerDirector): Cliente HTTPS criado por `_create_client`.
        url (str): Endereço consultado.
        headers (dict[str, str]): Cabeçalhos da autenticação.

    Returns:
        object: Conteúdo JSON decodificado.

    Raises:
        HTTPException: Se a resposta HTTP for malformada.
        OSError: Se a conexão ou o serviço falhar.
        ValueError: Se o conteúdo não for JSON válido.
    """
    with client.open(Request(url, headers=headers), timeout=_TIMEOUT) as response:
        return json.load(response)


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


def _read_inspection_activities(action: dict) -> tuple[str, ...]:
    """Lê os identificadores das atividades de inspeção da ação.

    Uma ação cadastrada como evento pode se desdobrar em várias atividades.

    Args:
        action (dict): Ação retornada pelo serviço.

    Returns:
        tuple[str, ...]: Identificadores numéricos de `idInspecAtividade`, sem
            duplicatas e na ordem de origem. Valores não numéricos são
            descartados, pois compõem o endereço da consulta do contexto.
    """
    activities = action.get("atividadesInspecao")
    if not isinstance(activities, list):
        return ()
    ids = (
        str(activity.get("idInspecAtividade")).strip()
        for activity in activities
        if isinstance(activity, dict)
    )
    return tuple(dict.fromkeys(i for i in ids if i.isascii() and i.isdigit()))


def _read_team(context: object) -> tuple[str, ...]:
    """Lê a equipe participante no contexto de uma atividade de inspeção.

    Args:
        context (object): Contexto da atividade, já decodificado.

    Returns:
        tuple[str, ...]: Nomes em uma linha, sem espaços repetidos. Entradas
            vazias ou que não sejam texto são descartadas.
    """
    # A equipe fica em atividade.responsaveis.equipe, ao lado do principal.
    team: object = context
    for key in ("atividade", "responsaveis", "equipe"):
        team = team.get(key) if isinstance(team, dict) else None
    if not isinstance(team, list):
        return ()
    names = (" ".join(name.split()) for name in team if isinstance(name, str))
    return tuple(name for name in names if name)


def _merge_participants(
    teams: Iterable[tuple[str, ...]], responsible: tuple[str, ...]
) -> tuple[str, ...]:
    """Une as equipes das atividades, sem repetições e sem os responsáveis.

    Args:
        teams (Iterable[tuple[str, ...]]): Equipe de cada atividade.
        responsible (tuple[str, ...]): Nomes a excluir.

    Returns:
        tuple[str, ...]: Nomes na ordem em que aparecem pela primeira vez.
            Repetições são reconhecidas sem distinção de caixa.
    """
    seen = {name.casefold() for name in responsible}
    participants = []
    for name in (name for team in teams for name in team):
        if name.casefold() not in seen:
            seen.add(name.casefold())
            participants.append(name)
    return tuple(participants)


def _read_text(entry: dict, key: str, max_length: int) -> str | None:
    """Lê um texto curto do perfil, em uma linha e sem espaços repetidos.

    Args:
        entry (dict): Objeto que contém o texto.
        key (str): Chave do texto.
        max_length (int): Tamanho máximo aceito.

    Returns:
        str | None: Texto, ou None quando ausente, vazio ou longo demais.
    """
    value = entry.get(key)
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return text if text and len(text) <= max_length else None


def _read_responsible_profile(
    user: object, responsible: tuple[str, ...]
) -> ResponsibleProfile | None:
    """Lê o perfil do responsável no bloco `usuario` da resposta da ação.

    Na consulta de uma ação, `usuario` descreve o fiscal responsável. Como o
    bloco não traz o vínculo com a ação, ele só é aceito quando o nome coincide
    com o do único responsável selecionado.

    Args:
        user (object): Bloco `usuario` da resposta.
        responsible (tuple[str, ...]): Responsáveis selecionados na ação.

    Returns:
        ResponsibleProfile | None: Perfil com e-mail e lotação válidos, ou None
            quando o bloco falta, não é do responsável ou não traz esses dados.
    """
    if not isinstance(user, dict) or len(responsible) != 1:
        return None
    name = _read_text(user, "nome", _MAX_NAME_LENGTH)
    if name is None or name.casefold() != " ".join(responsible[0].split()).casefold():
        return None
    email = _read_text(user, "email", _MAX_EMAIL_LENGTH)
    if email is not None and not _EMAIL_PATTERN.fullmatch(email):
        email = None
    department = _read_text(user, "unidade", _MAX_NAME_LENGTH)
    if email is None and department is None:
        return None
    return ResponsibleProfile(name, email, department)


def _parse_response(data: object) -> dict | None:
    """Valida a resposta de uma consulta de ação de fiscalização.

    Args:
        data (object): Conteúdo JSON já decodificado.

    Returns:
        dict | None: Ação retornada, ou None quando o serviço indica
            explicitamente que ela não existe.

    Raises:
        ValueError: Se a estrutura for inválida ou se o serviço indicar falha.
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
    return actions[0]


def _build_action(
    action: dict, teams: Iterable[tuple[str, ...]], user: object = None
) -> InspectionAction:
    """Monta a ação de inspeção a partir da ação e das equipes das atividades.

    Args:
        action (dict): Ação validada por `_parse_response`.
        teams (Iterable[tuple[str, ...]]): Equipe de cada atividade de inspeção.
        user (object): Bloco `usuario` da resposta, com o perfil do responsável.

    Returns:
        InspectionAction: Identificador, equipe, nome e datas da ação.

    Raises:
        ValueError: Se a ação não possuir código textual.
    """
    responsible = _selected_names(action.get("noFiscalResponsavel"))
    return InspectionAction(
        identifier=_read_identifier(action),
        responsible=responsible,
        participants=_merge_participants(teams, responsible),
        name=_read_name(action),
        start_date=_read_date(action, "dtInicioDesejado"),
        end_date=_read_date(action, "dtFimDesejado"),
        responsible_profile=_read_responsible_profile(user, responsible),
    )


def fetch_action(code: int) -> InspectionAction | None:
    """Consulta uma ação de fiscalização pelo código numérico.

    Depois da ação, consulta o contexto de cada uma de suas atividades de
    inspeção para reunir a equipe participante.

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
        client = _create_client()
        headers = _create_headers()
        data = _get_json(client, f"{_ACTIONS_URL}{code}", headers)
        action = _parse_response(data)
        if action is None:
            return None
        teams = [
            _read_team(
                _get_json(client, f"{_ACTIVITY_URL}{activity}/contexto", headers)
            )
            for activity in _read_inspection_activities(action)
        ]
        # _parse_response já garantiu que data é um dicionário.
        return _build_action(action, teams, cast(dict, data).get("usuario"))
    except (HTTPException, OSError, ValueError):
        # A causa é omitida para não expor detalhes da integração.
        raise RuntimeError("Não foi possível consultar o eFiscaliza.") from None
