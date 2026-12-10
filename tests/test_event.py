"""Testes do cadastro de eventos."""

import re
from datetime import date
from decimal import Decimal
from unittest.mock import ANY, MagicMock, Mock, call
from urllib.parse import urljoin

import pytest
from fastapi.testclient import TestClient
from psycopg import Connection, OperationalError
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from psycopg.pq import DiagnosticField, TransactionStatus

from src.main import app
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import EventGroup, EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.web.registration import router as registration

FISCAL_ID = 42
# Campos obrigatórios do formulário: período, local e responsável.
REQUIRED = {
    "start_date": "2027-02-06",
    "end_date": "2027-02-10",
    "latitude": "-15.7939",
    "longitude": "-47.8828",
    "responsible_fiscal_id": "7",
}
MUNICIPALITY = {"code": 5300108, "name": "Brasília", "state": "DF"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Cria um cliente HTTP para os testes."""
    monkeypatch.setattr(
        FiscalHandler,
        "list_fiscais_for_event",
        lambda self: [
            {"ID_FISCAL": 7, "NO_FISCAL": "Fiscal de teste"},
            {"ID_FISCAL": 8, "NO_FISCAL": "Fiscal da equipe"},
        ],
    )
    monkeypatch.setattr(
        EventHandler,
        "list_event_groups",
        lambda self: [EventGroup(id=3, name="Copa do Mundo")],
    )
    monkeypatch.setattr(FiscalHandler, "sync_fiscal", lambda self, profile: FISCAL_ID)
    access = EventPermissions({"fiscal": "Fiscal"}, "fiscal", {}, [])
    monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)
    identity = {"X-User-Name": "Fiscal de teste", "X-User-Email": "fiscal@example.test"}
    return TestClient(app, headers=identity)


@pytest.fixture
def connection(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Simula a sessão PostgreSQL usada pelo DbHandler.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui a abertura da sessão real.

    Returns:
        MagicMock: Sessão simulada com cursor que devolve o ID do evento.
    """
    session = MagicMock(spec=Connection)
    session.closed = session.broken = False
    session.info.transaction_status = TransactionStatus.IDLE
    cursor = session.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = {"ID_EVENTO": 42}
    cursor.rowcount = 2
    monkeypatch.setattr(Connection, "connect", Mock(return_value=session))
    return session


@pytest.fixture(autouse=True)
def municipality(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Identifica Brasília em qualquer ponto, salvo nos testes que mudam a resposta.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui a consulta geográfica.

    Returns:
        Mock: Consulta simulada.
    """
    identify = Mock(return_value=MUNICIPALITY)
    monkeypatch.setattr(EventRegistration, "identify_municipality", identify)
    return identify


@pytest.fixture(autouse=True)
def free_action(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Considera livre toda ação, salvo nos testes que simulam outro evento.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui a busca no banco.

    Returns:
        Mock: Busca simulada, que pode receber outra resposta no teste.
    """
    lookup = Mock(return_value=(None, None))
    monkeypatch.setattr(EventRegistration, "describe_registered_action", lookup)
    return lookup


@pytest.fixture
def action(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Fornece os campos de uma ação já verificada, obrigatória no cadastro.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui a integração externa.

    Returns:
        dict[str, str]: Código e comprovante para o formulário.
    """
    found = registration.efiscaliza_api.InspectionAction("ACAO_2026_00001", (), ())
    monkeypatch.setattr(
        registration.efiscaliza_api, "fetch_action", Mock(return_value=found)
    )
    return {
        "action_code": "1",
        "action_receipt": ActionReceipt().issue(1, "ACAO_2026_00001", FISCAL_ID),
    }


def test_create_event_is_in_registration_menu(client: TestClient) -> None:
    """A criação fica no menu Cadastro, não no seletor do evento de trabalho."""
    assert "Criar Evento" not in client.get("/").text
    menu = client.get("/cadastro").text
    assert 'href="http://testserver/cadastro/evento"' in menu


def test_new_event_form(client: TestClient) -> None:
    """O formulário deve exibir os campos do evento."""
    response = client.get("/cadastro/evento")

    assert response.status_code == 200
    assert 'id="name-event"' in response.text
    assert 'id="start_date"' in response.text
    assert 'id="end_date"' in response.text
    assert '<option value="7">' in response.text
    assert "Fiscal de teste" in response.text
    assert 'action="http://testserver/cadastro/evento"' in response.text
    assert 'id="buscar-fiscal-evento"' in response.text
    assert 'id="confirmacao-evento"' in response.text
    assert '<p id="equipe-novos-aviso" class="equipe-novos-aviso" hidden>' in (
        response.text
    )


def test_registration_module_navigates_between_options(client: TestClient) -> None:
    """Verifica as opções, a ordem e o estado ativo da navegação de cadastro.

    Args:
        client (TestClient): Cliente HTTP da aplicação.

    Returns:
        None.
    """
    options = ("evento", "teste-e-etiquetagem", "incidente", "emissao-suspeita")
    home = client.get("/cadastro")
    assert home.status_code == 200
    assert 'aria-label="Início"' in home.text
    assert 'id="formulario-evento"' not in home.text
    icons = [f"icone-{option}" for option in options]
    positions = [home.text.index(icon) for icon in icons]
    assert positions == sorted(positions)

    for option in options:
        page = client.get(f"/cadastro/{option}")
        assert page.status_code == 200
        assert ('id="name-event"' in page.text) == (option == "evento")
    # Sem evento selecionado no topo, só Evento é link; os demais ficam bloqueados.
    page = " ".join(client.get("/cadastro/evento").text.split())
    assert 'href="http://testserver/cadastro/evento" aria-current="page"' in page

    assert client.get("/cadastro/desconhecido").status_code == 404


@pytest.mark.parametrize("path", ["/cadastro/evento", "/eventos/novo"])
def test_save_event_writes_and_redirects(
    client: TestClient, connection: MagicMock, action: dict, path: str
) -> None:
    """Um evento válido deve ser gravado e voltar à página inicial."""
    response = client.post(
        path,
        data={
            **REQUIRED,
            "name": "  Carnaval 2027 ",
            "start_date": "2027-02-06",
            "end_date": "2027-02-08",
            **action,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    target = response.headers["location"]
    assert urljoin("https://example.test" + path, target) == "https://example.test/"
    public_base = "https://example.test/prefixo/eventos"
    assert urljoin(public_base + path, target) == public_base + "/"
    cursor = connection.cursor.return_value.__enter__.return_value
    query, params = cursor.execute.call_args.args
    assert query.as_string().endswith('RETURNING "ID_EVENTO"')
    assert params[0] == "Carnaval 2027"
    assert str(params[1]) == "2027-02-06"
    assert str(params[2]) == "2027-02-08"
    connection.commit.assert_called_once_with()


@pytest.mark.parametrize("in_team", [True, False])
def test_new_event_becomes_work_event_for_its_team(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    action: dict,
    in_team: bool,
) -> None:
    """O evento criado vira o evento de trabalho de quem integra a equipe.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que devolve o ID 42.
        monkeypatch (pytest.MonkeyPatch): Define as permissões após o cadastro.
        action (dict): Código e comprovante válidos.
        in_team (bool): Se o usuário integra a equipe do evento criado.

    Returns:
        None.
    """
    events = [{"ID_EVENTO": 42, "NO_EVENTO": "Evento novo"}] if in_team else []
    access = EventPermissions(
        {"fiscal": "Fiscal"}, "fiscal", {42: True} if in_team else {}, events
    )
    monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)

    client.post("/cadastro/evento", data={**REQUIRED, "name": "Evento novo", **action})

    assert ('value="42" selected' in client.get("/").text) == in_team


def test_save_event_links_municipality_and_fiscal(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    action: dict,
) -> None:
    """Verifica a gravação do município calculado e do vínculo de coordenação.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra as inserções.
        monkeypatch (pytest.MonkeyPatch): Substitui a consulta geográfica.
        action (dict): Código e comprovante válidos.

    Returns:
        None.
    """
    identify = Mock(return_value={"code": 5300108, "name": "Brasília", "state": "DF"})
    monkeypatch.setattr(EventRegistration, "identify_municipality", identify)

    response = client.post(
        "/eventos/novo",
        data={
            **REQUIRED,
            "name": "Evento de teste",
            "latitude": "-15.7939",
            "longitude": "-47.8828",
            "municipality": "3550308",
            "responsible_fiscal_id": "7",
            "fiscal_ids": ["8", "7", "8"],
            "labeling_test": "1",
            "notes": "Observação do evento.",
            **action,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    identify.assert_called_once_with(-15.7939, -47.8828)
    cursor = connection.cursor.return_value.__enter__.return_value
    assert cursor.execute.call_args.args[1][3:9] == (
        Decimal("-15.793900"),
        Decimal("-47.882800"),
        5300108,
        7,
        1,
        "Observação do evento.",
    )
    query, links = cursor.executemany.call_args.args
    assert links == [(42, 7, 1), (42, 8, 0)]
    assert connection.mock_calls.index(
        call.cursor().__enter__().executemany(query, links)
    ) < (connection.mock_calls.index(call.commit()))
    connection.commit.assert_called_once_with()


@pytest.mark.parametrize(
    ("missing", "message"),
    [
        ({"start_date": ""}, "Informe as datas de início e de fim."),
        ({"end_date": ""}, "Informe as datas de início e de fim."),
        ({"latitude": "", "longitude": ""}, "Informe a latitude e a longitude."),
        ({"longitude": ""}, "Informe a latitude e a longitude."),
        ({"responsible_fiscal_id": ""}, "Selecione o fiscal responsável."),
    ],
)
def test_incomplete_event_is_not_saved(
    client: TestClient,
    connection: MagicMock,
    municipality: Mock,
    action: dict,
    missing: dict,
    message: str,
) -> None:
    """Recusa o evento sem período, local ou responsável, antes de consultas e
    gravações.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.
        municipality (Mock): Consulta geográfica simulada.
        action (dict): Código e comprovante válidos.
        missing (dict): Campos enviados vazios.
        message (str): Erro esperado.

    Returns:
        None.
    """
    response = client.post(
        "/cadastro/evento",
        data={**REQUIRED, "name": "Evento", "fiscal_ids": ["8"], **missing, **action},
    )

    assert response.status_code == 400
    assert message in response.text
    assert 'name="fiscal_ids" value="8"' in response.text
    municipality.assert_not_called()
    connection.cursor.assert_not_called()


def test_event_with_coordinates_but_no_municipality_is_not_saved(
    client: TestClient, connection: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica que um ponto sem município volta ao formulário para correção.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra as inserções.
        monkeypatch (pytest.MonkeyPatch): Faz a consulta geográfica retornar None.

    Returns:
        None.
    """
    monkeypatch.setattr(
        EventRegistration, "identify_municipality", Mock(return_value=None)
    )

    response = client.post(
        "/eventos/novo",
        data={
            **REQUIRED,
            "name": "Evento de teste",
            "latitude": "0",
            "longitude": "0",
            "fiscal_ids": "8",
        },
    )

    assert response.status_code == 400
    assert "Não foi possível identificar um município único" in response.text
    assert 'id="evento-form-erro"' in response.text
    assert 'name="fiscal_ids" value="8"' in response.text
    connection.cursor.assert_not_called()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"name": "   "}, "Informe o nome do evento."),
        (
            {"name": "Moto GP", "start_date": "2027-03-10", "end_date": "2027-03-01"},
            "A data de fim não pode ser anterior à data de início.",
        ),
    ],
)
def test_invalid_event_is_not_saved(
    client: TestClient, connection: MagicMock, data: dict, message: str
) -> None:
    """Dados inválidos devem voltar ao formulário sem gravar."""
    response = client.post("/eventos/novo", data=data)

    assert response.status_code == 400
    assert message in response.text
    connection.cursor.assert_not_called()


def test_link_failure_rolls_back_event(
    client: TestClient, connection: MagicMock, action: dict
) -> None:
    """Verifica o rollback quando um fiscal da equipe não existe.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra a transação.
        action (dict): Código e comprovante válidos.

    Returns:
        None.
    """
    cursor = connection.cursor.return_value.__enter__.return_value
    error = ForeignKeyViolation(
        info={DiagnosticField.CONSTRAINT_NAME: b"FK_TB_EVENTO_FISCAL_TB_FISCAL"}
    )
    cursor.executemany.side_effect = error

    response = client.post(
        "/cadastro/evento",
        data={**REQUIRED, "name": "Evento", "fiscal_ids": "7", **action},
    )

    assert response.status_code == 400
    assert "Um dos fiscais da equipe não está mais disponível." in response.text
    cursor.execute.assert_called_once()
    connection.rollback.assert_called_once_with()
    connection.commit.assert_not_called()
    connection.close.assert_called_once_with()


@pytest.mark.parametrize("path", ["/cadastro/evento", "/eventos/novo"])
def test_municipality_lookup_keeps_public_prefix(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Verifica o endereço da consulta quando o proxy retira o prefixo público.

    Args:
        client (TestClient): Cliente que recebe o formulário do FastAPI.
        monkeypatch (pytest.MonkeyPatch): Substitui a consulta geográfica.
        path (str): Rota interna que renderiza o formulário.

    Returns:
        None.
    """
    municipality = {"code": 5300108, "name": "Brasília", "state": "DF"}
    identify = Mock(return_value=municipality)
    monkeypatch.setattr(EventRegistration, "identify_municipality", identify)
    form_page = client.get(path)
    assert form_page.status_code == 200
    lookup_url = re.search(r'data-consulta-url="([^"]+)"', form_page.text)
    assert lookup_url is not None
    prefix = "https://example.test/prefixo/eventos"
    public_url = urljoin(prefix + path, lookup_url[1])
    assert public_url == prefix + "/eventos/municipio"

    response = client.get(
        public_url.removeprefix(prefix),
        params={"latitude": -15.7939, "longitude": -47.8828},
    )
    assert response.status_code == 200
    assert response.json() == municipality
    identify.assert_called_once_with(-15.7939, -47.8828)


def test_lookup_and_save_validated_action(
    client: TestClient, connection: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valida a ação, sugere a equipe e persiste os códigos confirmados.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que captura a gravação.
        monkeypatch (pytest.MonkeyPatch): Substitui a integração externa.

    Returns:
        None.
    """
    fetch_action = Mock(
        return_value=registration.efiscaliza_api.InspectionAction(
            "ACAO_2026_00162",
            ("FISCAL DE TESTE",),
            ("Fiscal da equipe",),
            "São João de Natal",
            date(2026, 6, 1),
        )
    )
    monkeypatch.setattr(registration.efiscaliza_api, "fetch_action", fetch_action)

    form_page = client.get("/cadastro/evento")
    assert 'data-acao-url="../eventos/acao-fiscalizacao"' in form_page.text
    response = client.get("/eventos/acao-fiscalizacao", params={"code": 248368})
    assert response.json() == {
        "identifier": "ACAO_2026_00162",
        "receipt": ANY,
        "name": "São João de Natal",
        "start_date": "2026-06-01",
        "end_date": None,
        "responsible": 7,
        "participants": [8],
        "new_responsible": None,
        "new_participants": [],
        "incomplete_team": False,
    }

    response = client.post(
        "/cadastro/evento",
        data={
            **REQUIRED,
            "name": "Evento com ação",
            "action_code": "248368",
            "action_receipt": response.json()["receipt"],
            "responsible_fiscal_id": "7",
            "fiscal_ids": ["8"],
            "TX_ACAO_INSPECAO": "valor enviado pelo navegador",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert fetch_action.call_args_list == [call(248368), call(248368)]
    cursor = connection.cursor.return_value.__enter__.return_value
    assert cursor.execute.call_args.args[1][-3:-1] == (248368, "ACAO_2026_00162")
    assert cursor.executemany.call_args.args[1] == [(42, 7, 1), (42, 8, 0)]


@pytest.fixture
def team_action(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Fornece uma ação verificada cuja equipe tem fiscais sem cadastro local.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui a integração externa.

    Returns:
        dict[str, str]: Código e comprovante para o formulário.
    """
    found = registration.efiscaliza_api.InspectionAction(
        "ACAO_2026_00001", ("Novo Responsável",), ("Fiscal da equipe", "Fiscal Novo")
    )
    monkeypatch.setattr(
        registration.efiscaliza_api, "fetch_action", Mock(return_value=found)
    )
    return {
        "action_code": "1",
        "action_receipt": ActionReceipt().issue(1, "ACAO_2026_00001", FISCAL_ID),
    }


def test_save_inserts_new_fiscais_from_action(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    team_action: dict[str, str],
) -> None:
    """Grava os fiscais novos da ação e os inclui no evento, inclusive o
    responsável.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que captura a gravação.
        monkeypatch (pytest.MonkeyPatch): Substitui a gravação dos fiscais.
        team_action (dict[str, str]): Ação verificada com fiscais novos.

    Returns:
        None.
    """
    insert = Mock(return_value=[50, 51])
    monkeypatch.setattr(FiscalHandler, "insert_minimal_fiscal", insert)

    response = client.post(
        "/cadastro/evento",
        data={
            **REQUIRED,
            "name": "Evento com fiscais novos",
            "responsible_fiscal_id": "",
            "new_responsible_name": " novo  responsável ",
            "fiscal_ids": ["8"],
            "new_fiscal_names": ["Fiscal Novo", "FISCAL NOVO", "Novo Responsável"],
            **team_action,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    insert.assert_called_once_with(["novo responsável", "Fiscal Novo"])
    cursor = connection.cursor.return_value.__enter__.return_value
    assert cursor.executemany.call_args.args[1] == [
        (42, 8, 0),
        (42, 50, 1),
        (42, 51, 0),
    ]


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        (
            {"new_fiscal_names": ["Fiscal Novo", "Fora da Ação"]},
            "Os fiscais ainda não cadastrados devem pertencer à equipe da ação.",
        ),
        (
            {"responsible_fiscal_id": "7", "new_responsible_name": "Fiscal Novo"},
            "Selecione um só fiscal responsável.",
        ),
    ],
)
def test_invalid_new_fiscais_block_save(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    team_action: dict[str, str],
    fields: dict,
    message: str,
) -> None:
    """Recusa fiscais novos fora da ação ou um segundo responsável, sem gravar.

    O formulário devolvido conserva os fiscais novos.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.
        monkeypatch (pytest.MonkeyPatch): Substitui a gravação dos fiscais.
        team_action (dict[str, str]): Ação verificada com fiscais novos.
        fields (dict): Campos da equipe enviados.
        message (str): Erro esperado.

    Returns:
        None.
    """
    insert = Mock()
    monkeypatch.setattr(FiscalHandler, "insert_minimal_fiscal", insert)

    response = client.post(
        "/cadastro/evento", data={**REQUIRED, "name": "Evento", **fields, **team_action}
    )

    assert response.status_code == 400
    assert message in response.text
    for name in fields.get("new_fiscal_names", []):
        assert f'name="new_fiscal_names" value="{name}"' in response.text
    if "new_responsible_name" in fields:
        assert 'value="novo:Fiscal Novo" data-novo selected' in response.text
    insert.assert_not_called()
    connection.cursor.assert_not_called()


def test_unknown_action_blocks_save(
    client: TestClient, connection: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mantém o formulário preenchido quando a ação informada não existe.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.
        monkeypatch (pytest.MonkeyPatch): Simula ação inexistente no eFiscaliza.

    Returns:
        None.
    """
    monkeypatch.setattr(
        registration.efiscaliza_api, "fetch_action", Mock(return_value=None)
    )

    assert (
        client.get("/eventos/acao-fiscalizacao", params={"code": 999}).status_code
        == 404
    )
    response = client.post(
        "/cadastro/evento",
        data={
            **REQUIRED,
            "name": "Evento de teste",
            "action_code": "999",
            "action_receipt": ActionReceipt().issue(999, "ACAO_REMOVIDA", FISCAL_ID),
        },
    )

    assert response.status_code == 400
    assert 'value="999"' in response.text
    assert "Nenhuma ação de inspeção encontrada para esse código." in response.text
    connection.cursor.assert_not_called()


@pytest.mark.parametrize(
    "case", ["missing", "tampered", "other_action", "other_fiscal", "expired"]
)
def test_code_different_from_looked_up_action_blocks_save(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """Recusa um código válido que não é o da ação consultada pelo fiscal.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.
        monkeypatch (pytest.MonkeyPatch): Substitui a integração externa.
        case (str): Forma como o comprovante deixa de corresponder.

    Returns:
        None.
    """
    fetch_action = Mock(
        return_value=registration.efiscaliza_api.InspectionAction("ACAO_B", (), ())
    )
    monkeypatch.setattr(registration.efiscaliza_api, "fetch_action", fetch_action)
    valid = ActionReceipt().issue(222, "ACAO_B", FISCAL_ID)
    receipt = {
        "missing": "",
        "tampered": ("A" if valid[0] != "A" else "B") + valid[1:],
        "other_action": ActionReceipt().issue(111, "ACAO_A", FISCAL_ID),
        "other_fiscal": ActionReceipt().issue(222, "ACAO_B", FISCAL_ID + 1),
        "expired": valid,
    }[case]
    if case == "expired":
        monkeypatch.setattr(ActionReceipt, "MAX_AGE", -1)

    response = client.post(
        "/cadastro/evento",
        data={
            **REQUIRED,
            "name": "Evento",
            "action_code": "222",
            "action_receipt": receipt,
        },
    )

    assert response.status_code == 400
    assert "O código não corresponde à ação consultada." in response.text
    assert 'name="action_receipt" type="hidden" value=""' in " ".join(
        response.text.split()
    )
    assert "ACAO_" not in response.text
    fetch_action.assert_not_called()
    connection.cursor.assert_not_called()


def test_error_in_other_field_keeps_looked_up_action(
    client: TestClient, connection: MagicMock
) -> None:
    """Reapresenta o texto assinado da ação, e não o enviado pelo navegador.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.

    Returns:
        None.
    """
    receipt = ActionReceipt().issue(222, "ACAO_B", FISCAL_ID)

    response = client.post(
        "/cadastro/evento",
        data={
            **REQUIRED,
            "name": " ",
            "action_code": "222",
            "action_receipt": receipt,
            "action_text": "valor do navegador",
        },
    )

    assert response.status_code == 400
    assert f'value="{receipt}"' in response.text
    assert 'value="ACAO_B"' in response.text
    assert "valor do navegador" not in response.text
    connection.cursor.assert_not_called()


def test_suggested_name_respects_field_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Limita o nome sugerido ao tamanho aceito no cadastro.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        monkeypatch (pytest.MonkeyPatch): Substitui a integração externa.

    Returns:
        None.
    """
    action = registration.efiscaliza_api.InspectionAction("ACAO_B", (), (), "x" * 300)
    monkeypatch.setattr(
        registration.efiscaliza_api, "fetch_action", Mock(return_value=action)
    )

    response = client.get("/eventos/acao-fiscalizacao", params={"code": 222})

    assert response.json()["name"] == "x" * 200


def test_action_team_separates_new_fiscais(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Separa os fiscais da ação entre cadastrados e novos, sem repeti-los.

    Nomes sem fiscal local voltam como novos, com os espaços extras removidos.
    Acentos, caixa e espaços não distinguem nomes.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        monkeypatch (pytest.MonkeyPatch): Substitui a integração externa.

    Returns:
        None.
    """
    action = registration.efiscaliza_api.InspectionAction(
        "ACAO_B",
        ("Novo  Responsável",),
        (
            "FÍSCAL DA EQUIPE",
            " Fiscal   Novo ",
            "fiscal novo",
            "novo responsavel",
            "",
        ),
    )
    monkeypatch.setattr(
        registration.efiscaliza_api, "fetch_action", Mock(return_value=action)
    )

    response = client.get("/eventos/acao-fiscalizacao", params={"code": 222})

    assert response.json() | {"receipt": ANY} == {
        "identifier": "ACAO_B",
        "receipt": ANY,
        "name": "",
        "start_date": None,
        "end_date": None,
        "responsible": None,
        "participants": [8],
        "new_responsible": "Novo Responsável",
        "new_participants": ["Fiscal Novo"],
        "incomplete_team": False,
    }


@pytest.mark.parametrize(
    ("responsible", "participants", "expected"),
    [
        (("Fiscal de teste", "Fiscal da equipe"), (), (None, None, [], [])),
        ((), ("Homônimo", "Outro"), (None, None, [], ["Outro"])),
    ],
)
def test_action_team_leaves_ambiguous_fiscais_to_user(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    responsible: tuple[str, ...],
    participants: tuple[str, ...],
    expected: tuple,
) -> None:
    """Omite vários responsáveis e homônimos locais e avisa que a equipe ficou
    incompleta.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        monkeypatch (pytest.MonkeyPatch): Substitui a integração e o cadastro.
        responsible (tuple[str, ...]): Responsáveis informados pela ação.
        participants (tuple[str, ...]): Participantes informados pela ação.
        expected (tuple): Responsável, responsável novo, participantes e
            participantes novos esperados.

    Returns:
        None.
    """
    monkeypatch.setattr(
        FiscalHandler,
        "list_fiscais_for_event",
        lambda self: [
            {"ID_FISCAL": 7, "NO_FISCAL": "Fiscal de teste"},
            {"ID_FISCAL": 8, "NO_FISCAL": "Fiscal da equipe"},
            {"ID_FISCAL": 9, "NO_FISCAL": "Homonimo"},
            {"ID_FISCAL": 10, "NO_FISCAL": "Homônimo"},
        ],
    )
    action = registration.efiscaliza_api.InspectionAction(
        "ACAO_B", responsible, participants
    )
    monkeypatch.setattr(
        registration.efiscaliza_api, "fetch_action", Mock(return_value=action)
    )

    team = client.get("/eventos/acao-fiscalizacao", params={"code": 222}).json()

    assert (
        team["responsible"],
        team["new_responsible"],
        team["participants"],
        team["new_participants"],
    ) == expected
    assert team["incomplete_team"] is True


@pytest.mark.parametrize("path", ["/cadastro/evento", "/eventos/novo"])
def test_anonymous_cannot_register_event(
    client: TestClient, connection: MagicMock, path: str
) -> None:
    """Recusa o cadastro sem identidade e preserva o que foi preenchido.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.
        path (str): Rota de gravação.

    Returns:
        None.
    """
    del client.headers["X-User-Email"]

    form_page = client.get(path)
    assert 'class="btn btn-primary" disabled>Salvar evento' in form_page.text
    response = client.post(
        path, data={"name": "Evento anônimo"}, follow_redirects=False
    )

    assert response.status_code == 401
    assert "Sua identidade não foi reconhecida." in response.text
    assert 'value="Evento anônimo"' in response.text
    connection.cursor.assert_not_called()


@pytest.mark.parametrize("role", ["fiscal", "admin", "developer"])
def test_every_role_can_register_event(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    action: dict,
    role: str,
) -> None:
    """Verifica que o perfil ativo não restringe o cadastro.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra a gravação.
        monkeypatch (pytest.MonkeyPatch): Define o perfil ativo.
        action (dict): Código e comprovante válidos.
        role (str): Perfil em uso.

    Returns:
        None.
    """
    access = EventPermissions({role: role}, role, {}, [])
    monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)
    assert client.post("/contexto", data={"role": role}).status_code == 200

    assert "disabled>Salvar evento" not in client.get("/cadastro/evento").text
    response = client.post(
        "/cadastro/evento",
        data={**REQUIRED, "name": "Evento", **action},
        follow_redirects=False,
    )

    assert response.status_code == 303
    connection.commit.assert_called_once_with()


def test_success_notice_appears_only_once(
    client: TestClient, connection: MagicMock, action: dict
) -> None:
    """Exibe o resultado na página inicial, com o nome escapado, e não o repete.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que aceita a gravação.
        action (dict): Código e comprovante válidos.

    Returns:
        None.
    """
    assert 'id="aviso"' not in client.get("/").text

    page = client.post(
        "/cadastro/evento", data={**REQUIRED, "name": " Festa <b> ", **action}
    )

    assert page.status_code == 200
    assert "aviso-sucesso" in page.text
    assert "Festa &lt;b&gt; foi cadastrado com sucesso." in page.text
    # Um único botão de ação, que limpa o evento de trabalho, e o X no canto.
    assert 'class="aviso-fechar" aria-label="Fechar"' in page.text
    assert re.search(
        r'<form method="post" action="http://testserver/contexto" '
        r'class="aviso-acoes acoes">\s*'
        r'<input type="hidden" name="event_id" value="">\s*'
        r'<input type="hidden" name="next_route" value="registration_event">',
        page.text,
    )
    assert page.text.count('class="btn ') == 1
    assert 'id="aviso"' not in client.get("/").text


def test_failure_notice_comes_with_the_form(
    client: TestClient, connection: MagicMock
) -> None:
    """Exibe o motivo no aviso e não deixa um aviso de sucesso pendente.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.

    Returns:
        None.
    """
    assert 'id="aviso"' not in client.get("/cadastro/evento").text

    page = client.post("/cadastro/evento", data={**REQUIRED, "name": " "})

    assert page.status_code == 400
    assert "aviso-falha" in page.text
    assert '<p id="aviso-texto">Informe o nome do evento.</p>' in page.text
    assert 'id="aviso"' not in client.get("/").text


@pytest.mark.parametrize("failure", ["municipality", "missing_id"])
def test_unexpected_failure_shows_notice_and_keeps_data(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    action: dict,
    failure: str,
) -> None:
    """Reapresenta o formulário quando o banco falha fora da gravação prevista.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada.
        monkeypatch (pytest.MonkeyPatch): Provoca a falha.
        action (dict): Código e comprovante válidos.
        failure (str): Ponto do cadastro que falha.

    Returns:
        None.
    """
    monkeypatch.setattr(
        EventRegistration,
        "identify_municipality",
        Mock(side_effect=OperationalError("detalhe interno"))
        if failure == "municipality"
        else Mock(return_value={"code": 1, "name": "M", "state": "DF"}),
    )
    connection.cursor.return_value.__enter__.return_value.fetchone.return_value = None

    page = client.post(
        "/cadastro/evento",
        data={
            **REQUIRED,
            "name": "Evento",
            "latitude": "-15",
            "longitude": "-47",
            **action,
        },
    )

    assert page.status_code == 503
    assert "aviso-falha" in page.text
    assert 'value="Evento"' in page.text
    assert "detalhe interno" not in page.text
    connection.commit.assert_not_called()


def test_event_without_action_is_not_saved(
    client: TestClient, connection: MagicMock
) -> None:
    """Exige a ação de inspeção em todo evento.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.

    Returns:
        None.
    """
    form_page = client.get("/cadastro/evento").text
    field = re.search(r'<input id="codigo-acao-evento"[^>]*>', form_page)
    assert field is not None and " required" in field[0]
    assert "data-id-evento" not in form_page

    response = client.post(
        "/cadastro/evento", data={**REQUIRED, "name": "Evento", "action_code": " "}
    )

    assert response.status_code == 400
    assert "Informe o código da ação de inspeção." in response.text
    connection.cursor.assert_not_called()


def test_action_from_other_event_is_rejected_on_lookup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, free_action: Mock
) -> None:
    """Indica o evento que já usa a ação, sem consultar o eFiscaliza.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        monkeypatch (pytest.MonkeyPatch): Substitui a integração externa.
        free_action (Mock): Busca simulada do evento que usa a ação.

    Returns:
        None.
    """
    fetch_action = Mock()
    monkeypatch.setattr(registration.efiscaliza_api, "fetch_action", fetch_action)
    free_action.return_value = (
        'Esta ação já está cadastrada no evento "São João" (nº 5).',
        5,
    )

    response = client.get(
        "/eventos/acao-fiscalizacao", params={"code": 248368, "event_id": 9}
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": {
            "message": free_action.return_value[0],
            "query_url": "../consulta/evento/5",
        }
    }
    free_action.assert_called_once_with(248368, 9)
    fetch_action.assert_not_called()


def test_action_from_other_event_blocks_save(
    client: TestClient, connection: MagicMock, action: dict, free_action: Mock
) -> None:
    """Recusa o envio com uma ação que outro evento passou a usar.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que registra tentativas de gravação.
        action (dict): Código e comprovante válidos.
        free_action (Mock): Busca simulada do evento que usa a ação.

    Returns:
        None.
    """
    free_action.return_value = (
        'Esta ação já está cadastrada no evento "São João" (nº 5).',
        5,
    )

    response = client.post(
        "/cadastro/evento", data={**REQUIRED, "name": "Evento", **action}
    )

    assert response.status_code == 400
    assert (
        "Esta ação já está cadastrada no evento &#34;São João&#34; (nº 5)."
        in response.text
    )
    free_action.assert_called_once_with(1, None)
    connection.cursor.assert_not_called()


def test_concurrent_registration_of_same_action(
    client: TestClient, connection: MagicMock, action: dict
) -> None:
    """Traduz a violação do índice único quando outro cadastro grava a ação antes.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        connection (MagicMock): Sessão simulada que rejeita a inserção.
        action (dict): Código e comprovante válidos.

    Returns:
        None.
    """
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.execute.side_effect = UniqueViolation(
        info={DiagnosticField.CONSTRAINT_NAME: b"IX_TB_EVENTO_03"}
    )

    response = client.post(
        "/cadastro/evento", data={**REQUIRED, "name": "Evento", **action}
    )

    assert response.status_code == 400
    assert "Esta ação já foi cadastrada em outro evento." in response.text
    connection.rollback.assert_called_once_with()
    connection.commit.assert_not_called()


@pytest.mark.parametrize(
    ("event_id", "is_free"), [(None, False), (7, False), (5, True)]
)
def test_describe_registered_action(
    monkeypatch: pytest.MonkeyPatch,
    connection: MagicMock,
    event_id: int | None,
    is_free: bool,
) -> None:
    """Identifica o evento ativo dono da ação, exceto o próprio evento em edição.

    Args:
        monkeypatch (pytest.MonkeyPatch): Restaura a função real, substituída pela
            fixture.
        connection (MagicMock): Sessão simulada que devolve o evento dono da ação.
        event_id (int | None): Evento em edição.
        is_free (bool): Se a ação deve ser considerada livre.

    Returns:
        None.
    """
    monkeypatch.undo()
    monkeypatch.setattr(Connection, "connect", Mock(return_value=connection))
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [{"ID_EVENTO": 5, "NO_EVENTO": "São João"}]

    result = EventRegistration().describe_registered_action(248368, event_id)

    assert result == (
        (None, None)
        if is_free
        else ('Esta ação já está cadastrada no evento "São João" (nº 5).', 5)
    )
    query, params = cursor.execute.call_args.args
    assert 'WHERE "IC_ATIVO" = %s AND "CO_ACAO_INSPECAO" = %s' in query.as_string()
    assert params == (1, 248368, 1)


def test_form_reports_fiscais_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem a lista de fiscais, o formulário novo responde 503 em vez de quebrar."""

    def fail(self):
        raise OperationalError("indisponível")

    monkeypatch.setattr(FiscalHandler, "list_fiscais_for_event", fail)
    response = client.get("/cadastro/evento")

    assert response.status_code == 503
    assert "Não foi possível carregar o formulário" in response.text


def test_form_offers_event_groups(client: TestClient) -> None:
    """O formulário começa com a lista de grupos oculta."""
    page = " ".join(client.get("/cadastro/evento").text.split())

    assert '<label for="in_group">Possui grupo de eventos?</label>' in page
    assert '<select class="form-control" id="in_group" name="in_group">' in page
    assert (
        '<div id="campo-grupo-evento" class="form-field form-campo-largo evento-grupo" hidden>'
        in page
    )
    assert '<option value="3">Copa do Mundo</option>' in page


def test_save_event_in_group(
    client: TestClient, connection: MagicMock, action: dict
) -> None:
    """O evento marcado como parte de um grupo grava o grupo escolhido."""
    response = client.post(
        "/cadastro/evento",
        data={
            **REQUIRED,
            "name": "Copa do Mundo - Rio",
            "in_group": "1",
            "event_group_id": "3",
            **action,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    cursor = connection.cursor.return_value.__enter__.return_value
    query, params = cursor.execute.call_args.args
    assert '"ID_GRUPO_EVENTO"' in query.as_string()
    assert params[-1] == 3


@pytest.mark.parametrize(
    ("group", "message"),
    [
        ({"in_group": "1"}, "Selecione o grupo de eventos."),
        ({"in_group": "1", "event_group_id": "abc"}, "grupo"),
    ],
)
def test_group_is_required_when_event_is_in_group(
    client: TestClient,
    connection: MagicMock,
    action: dict,
    group: dict,
    message: str,
) -> None:
    """Responder Sim sem escolher um grupo válido não grava o evento."""
    response = client.post(
        "/cadastro/evento",
        data={**REQUIRED, "name": "Evento", **group, **action},
    )

    assert response.status_code == 400
    assert message in response.text
    assert (
        '<div id="campo-grupo-evento" class="form-field form-campo-largo evento-grupo">'
        in " ".join(response.text.split())
    )
    connection.cursor.assert_not_called()


def test_event_outside_group_ignores_selected_group(
    client: TestClient, connection: MagicMock, action: dict
) -> None:
    """Com a resposta Não, um grupo que ficou selecionado não é gravado."""
    response = client.post(
        "/cadastro/evento",
        data={
            **REQUIRED,
            "name": "Evento",
            "in_group": "0",
            "event_group_id": "3",
            **action,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    cursor = connection.cursor.return_value.__enter__.return_value
    assert cursor.execute.call_args.args[1][-1] is None
