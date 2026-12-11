"""Verifica a consulta e a interpretação do retorno do eFiscaliza."""

import base64
import io
import json
from datetime import date
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from src.utils import efiscaliza_api


@pytest.mark.parametrize(
    "entry", ["fiscal-teste", " user = fiscal-teste ", '"user": "fiscal-teste"']
)
def test_fetch_action_uses_basic_auth_and_reads_responsible_and_participants(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, entry: str
) -> None:
    """Consulta por GET e reúne a equipe dos contextos das atividades.

    A equipe de todas as atividades é unida sem nomes vazios, sem repetições
    e sem o responsável.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui o cliente HTTP e a credencial.
        tmp_path (Path): Pasta para armazenar o usuário fictício.
        entry (str): Conteúdo do arquivo de credencial em um formato aceito.

    Returns:
        None.
    """
    credential = tmp_path / "credencial"
    credential.write_text(entry + "\n", encoding="utf-8-sig")
    monkeypatch.setattr(efiscaliza_api, "_CREDENTIAL_FILE", credential)
    monkeypatch.delenv("EFISCALIZA_CA_FILE", raising=False)
    payload = {
        "resultado": {"sucesso": True},
        "usuario": {
            "nome": "Responsável  selecionado",
            "email": "responsavel@example.test",
            "unidade": "GR01",
        },
        "acaoInspecao": [
            {
                "coInspecAcao": {"value": "ACAO_2026_00162"},
                "deInspecAtividade": {"value": " São João\n de Natal "},
                "dtInicioDesejado": {"type": "Data", "value": "01/04/2026"},
                "dtFimDesejado": {"type": "Data", "value": "30/09/2026"},
                "noFiscalResponsavel": {
                    "value": [{"Id": "71", "Label": "Responsável selecionado"}],
                    "possible_values": [
                        {"Id": "71", "Label": "Responsável selecionado"},
                        {"Id": "72", "Label": "Fora da equipe"},
                    ],
                },
                "atividadesInspecao": [
                    {"idInspecAtividade": "10099"},
                    {"idInspecAtividade": "10100"},
                    {"idInspecAtividade": "../10101"},
                ],
            }
        ],
    }
    responses = {
        "/acoes/248368": payload,
        "/atividades/10099/contexto": {
            "atividade": {
                "responsaveis": {
                    "principal": "Responsável selecionado",
                    "equipe": ["Responsável selecionado", "Fiscal A", "", "  "],
                }
            }
        },
        "/atividades/10100/contexto": {
            "atividade": {"responsaveis": {"equipe": ["fiscal a", " Fiscal  B ", ""]}}
        },
    }

    def respond(request: Request, timeout: int) -> io.BytesIO:
        path = next(key for key in responses if request.full_url.endswith(key))
        return io.BytesIO(json.dumps(responses[path]).encode())

    client = Mock()
    client.open.side_effect = respond
    monkeypatch.setattr(efiscaliza_api, "_create_client", Mock(return_value=client))

    action = efiscaliza_api.fetch_action(248368)

    requests = [call.args[0] for call in client.open.call_args_list]
    assert [request.full_url.rsplit("/rest/servico", 1)[1] for request in requests] == [
        "/acoes/248368",
        "/atividades/10099/contexto",
        "/atividades/10100/contexto",
    ]
    for request in requests:
        assert request.get_method() == "GET"
        scheme, value = request.get_header("Authorization").split()
        assert scheme == "Basic"
        assert base64.b64decode(value) == b"fiscal-teste:"
    assert action == efiscaliza_api.InspectionAction(
        "ACAO_2026_00162",
        ("Responsável selecionado",),
        ("Fiscal A", "Fiscal B"),
        "São João de Natal",
        date(2026, 4, 1),
        date(2026, 9, 30),
        efiscaliza_api.ResponsibleProfile(
            "Responsável selecionado", "responsavel@example.test", "GR01"
        ),
    )


@pytest.mark.parametrize(
    "value", [None, "", "  ", "2026-04-01", "31/02/2026", 20260401]
)
def test_missing_or_invalid_date_becomes_none(value: object) -> None:
    """Aceita só datas reais em "dd/mm/aaaa", sem invalidar o restante da ação.

    Args:
        value (object): Conteúdo do campo `value` enviado pelo eFiscaliza.

    Returns:
        None.
    """
    assert (
        efiscaliza_api._read_date(
            {"dtInicioDesejado": {"value": value}}, "dtInicioDesejado"
        )
        is None
    )
    assert efiscaliza_api._read_date({}, "dtInicioDesejado") is None


@pytest.mark.parametrize(
    ("user", "responsible", "expected"),
    [
        (
            {"nome": "Fiscal", "email": "Sem arroba", "unidade": " GR01 "},
            ("fiscal",),
            efiscaliza_api.ResponsibleProfile("Fiscal", None, "GR01"),
        ),
        ({"nome": "Outro", "email": "a@b", "unidade": "GR01"}, ("Fiscal",), None),
        ({"nome": "Fiscal", "email": "a@b", "unidade": "GR01"}, ("Fiscal", "B"), None),
        ({"nome": "Fiscal", "email": "", "unidade": None}, ("Fiscal",), None),
        (None, ("Fiscal",), None),
    ],
)
def test_responsible_profile_comes_only_from_the_responsible(
    user: object,
    responsible: tuple[str, ...],
    expected: efiscaliza_api.ResponsibleProfile | None,
) -> None:
    """Aceita o bloco `usuario` só quando é do único responsável da ação.

    Args:
        user (object): Bloco `usuario` da resposta.
        responsible (tuple[str, ...]): Responsáveis selecionados na ação.
        expected (ResponsibleProfile | None): Perfil esperado.

    Returns:
        None.
    """
    assert efiscaliza_api._read_responsible_profile(user, responsible) == expected


def test_explicit_action_not_found_response() -> None:
    """Distingue a ação inexistente de um código textual encontrado.

    Args:
        None.

    Returns:
        None.
    """
    assert (
        efiscaliza_api._parse_response(
            {
                "acaoInspecao": [],
                "resultado": {
                    "sucesso": False,
                    "mensagem": "Nenhuma ação de inspeção encontrada.",
                },
            }
        )
        is None
    )


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_client_refuses_redirects(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    """Verifica que o cliente não leva a credencial ao destino de um redirecionamento.

    Args:
        monkeypatch (pytest.MonkeyPatch): Remove a CA configurada no ambiente.
        status (int): Código HTTP do redirecionamento.

    Returns:
        None.
    """
    monkeypatch.delenv("EFISCALIZA_CA_FILE", raising=False)
    request = Request(
        "https://origem.example.test/", headers={"Authorization": "Basic x"}
    )
    headers = {"location": "https://destino.example.test/"}

    with pytest.raises(HTTPError) as error:
        efiscaliza_api._create_client().error(
            "http", request, io.BytesIO(), status, "Redirecionado", headers
        )

    assert error.value.code == status
