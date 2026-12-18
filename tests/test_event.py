"""Testes do cadastro de eventos."""

import json
from datetime import date
from decimal import Decimal
from io import BytesIO
from unittest.mock import ANY, MagicMock, Mock, call
from urllib.parse import urljoin

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from PIL import Image
from psycopg import Connection, OperationalError
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from psycopg.pq import DiagnosticField, TransactionStatus

from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import (
    EventGroup,
    EventPermissions,
    SuggestedTeam,
)
from src.modules.events.team_suggestion import TeamSuggestion
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.models import BatchOverlapError, LabelBatch
from src.web.events import router as events_router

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
def client(monkeypatch: pytest.MonkeyPatch, sign_in) -> TestClient:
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
    # Só o modo elevado cadastra eventos.
    return sign_in("admin", fiscal_id=FISCAL_ID)


@pytest.fixture
def connection(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Simula a sessão PostgreSQL usada pelo DbHandler."""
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
    """Identifica Brasília em qualquer ponto, salvo nos testes que mudam a resposta."""
    identify = Mock(return_value=MUNICIPALITY)
    monkeypatch.setattr(EventRegistration, "identify_municipality", identify)
    return identify


@pytest.fixture(autouse=True)
def free_action(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Considera livre toda ação, salvo nos testes que simulam outro evento."""
    lookup = Mock(return_value=(None, None))
    monkeypatch.setattr(EventRegistration, "describe_registered_action", lookup)
    return lookup


@pytest.fixture
def action(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Fornece os campos de uma ação já verificada, obrigatória no cadastro."""
    found = events_router.efiscaliza_api.InspectionAction("ACAO_2026_00001", (), ())
    monkeypatch.setattr(
        events_router.efiscaliza_api, "fetch_action", Mock(return_value=found)
    )
    return {
        "inspection_action_code": "1",
        "action_receipt": ActionReceipt().issue(1, "ACAO_2026_00001", FISCAL_ID),
    }


def test_new_event_form(client: TestClient) -> None:
    """O formulário deve exibir os campos do evento."""
    response = client.get("/eventos/novo")

    page = HtmlPage(response.text)
    assert response.status_code == 200
    # A ação de inspeção é obrigatória em todo evento.
    required = {"name", "start_date", "end_date", "inspection_action_code"}
    assert required | {"responsible_fiscal_id"} <= page.required
    assert page.options["responsible_fiscal_id"] == {
        "": "Selecione um fiscal",
        "7": "Fiscal de teste",
        "8": "Fiscal da equipe",
    }
    assert "/eventos/novo" in page.forms
    assert page.link_targets["Cancelar"] == "/"


@pytest.mark.parametrize("path", ["/eventos/novo"])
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


def test_new_event_becomes_work_event(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    action: dict,
) -> None:
    """O evento criado vira o evento de trabalho de quem o cadastrou."""
    events = [{"ID_EVENTO": 42, "NO_EVENTO": "Evento novo"}]
    access = EventPermissions({"admin": "Administrador"}, "admin", {}, events)
    monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)

    client.post("/eventos/novo", data={**REQUIRED, "name": "Evento novo", **action})

    selector = HtmlPage(client.get("/").text, within="evento")
    assert selector.fields["event_id"] == ["42"]


def test_save_event_links_municipality_and_fiscal(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    action: dict,
) -> None:
    """Verifica a gravação do município calculado e do vínculo de coordenação."""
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
            "has_labeling_test": "1",
            "notes": "Observação do evento.",
            **action,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    identify.assert_called_once_with(-15.7939, -47.8828)
    cursor = connection.cursor.return_value.__enter__.return_value
    # SG_UF vem do município identificado, junto com CO_MUNICIPIO_IBGE.
    assert cursor.execute.call_args.args[1][3:10] == (
        Decimal("-15.793900"),
        Decimal("-47.882800"),
        5300108,
        "DF",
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
    """
    response = client.post(
        "/eventos/novo",
        data={**REQUIRED, "name": "Evento", "fiscal_ids": ["8"], **missing, **action},
    )

    assert response.status_code == 400
    assert message in response.text
    assert HtmlPage(response.text).fields["fiscal_ids"] == ["8"]
    municipality.assert_not_called()
    connection.cursor.assert_not_called()


def test_event_with_coordinates_but_no_municipality_is_not_saved(
    client: TestClient, connection: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica que um ponto sem município volta ao formulário para correção."""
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
    assert HtmlPage(response.text).fields["fiscal_ids"] == ["8"]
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
    """Verifica o rollback quando um fiscal da equipe não existe."""
    cursor = connection.cursor.return_value.__enter__.return_value
    error = ForeignKeyViolation(
        info={DiagnosticField.CONSTRAINT_NAME: b"FK_TB_EVENTO_FISCAL_TB_FISCAL"}
    )
    cursor.executemany.side_effect = error

    response = client.post(
        "/eventos/novo",
        data={**REQUIRED, "name": "Evento", "fiscal_ids": "7", **action},
    )

    assert response.status_code == 400
    assert "Um dos fiscais da equipe não está mais disponível." in response.text
    cursor.execute.assert_called_once()
    connection.rollback.assert_called_once_with()
    connection.commit.assert_not_called()
    connection.close.assert_called_once_with()


@pytest.mark.parametrize("path", ["/eventos/novo"])
def test_municipality_lookup_keeps_public_prefix(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Verifica o endereço da consulta quando o proxy retira o prefixo público."""
    municipality = {"code": 5300108, "name": "Brasília", "state": "DF"}
    identify = Mock(return_value=municipality)
    monkeypatch.setattr(EventRegistration, "identify_municipality", identify)
    form_page = client.get(path)
    assert form_page.status_code == 200
    (lookup_url,) = HtmlPage(form_page.text).data_values("data-consulta-url")
    prefix = "https://example.test/prefixo/eventos"
    public_url = urljoin(prefix + path, lookup_url)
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
    """Valida a ação, sugere a equipe e persiste os códigos confirmados."""
    fetch_action = Mock(
        return_value=events_router.efiscaliza_api.InspectionAction(
            "ACAO_2026_00162",
            ("FISCAL DE TESTE",),
            ("Fiscal da equipe",),
            "São João de Natal",
            date(2026, 6, 1),
        )
    )
    monkeypatch.setattr(events_router.efiscaliza_api, "fetch_action", fetch_action)

    form_page = client.get("/eventos/novo")
    assert HtmlPage(form_page.text).data_values("data-acao-url") == [
        "acao-fiscalizacao"
    ]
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
        "/eventos/novo",
        data={
            **REQUIRED,
            "name": "Evento com ação",
            "inspection_action_code": "248368",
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
    """Fornece uma ação verificada cuja equipe tem fiscais sem cadastro local."""
    found = events_router.efiscaliza_api.InspectionAction(
        "ACAO_2026_00001", ("Novo Responsável",), ("Fiscal da equipe", "Fiscal Novo")
    )
    monkeypatch.setattr(
        events_router.efiscaliza_api, "fetch_action", Mock(return_value=found)
    )
    return {
        "inspection_action_code": "1",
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
    """
    insert = Mock(return_value=[50, 51])
    monkeypatch.setattr(FiscalHandler, "insert_minimal_fiscal", insert)

    response = client.post(
        "/eventos/novo",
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
    ("fields", "message", "kept"),
    [
        (
            {"new_fiscal_names": ["Fiscal Novo", "Fora da Ação"]},
            "Os fiscais ainda não cadastrados devem pertencer à equipe da ação.",
            {"new_fiscal_names": ["Fiscal Novo", "Fora da Ação"]},
        ),
        (
            {"responsible_fiscal_id": "7", "new_responsible_name": "Fiscal Novo"},
            "Selecione um só fiscal responsável.",
            {"responsible_fiscal_id": ["novo:Fiscal Novo"]},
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
    kept: dict,
) -> None:
    """Recusa fiscais novos fora da ação ou um segundo responsável, sem gravar.

    O formulário devolvido conserva os fiscais novos.
    """
    insert = Mock()
    monkeypatch.setattr(FiscalHandler, "insert_minimal_fiscal", insert)

    response = client.post(
        "/eventos/novo", data={**REQUIRED, "name": "Evento", **fields, **team_action}
    )

    assert response.status_code == 400
    assert message in response.text
    shown = HtmlPage(response.text).fields
    assert {name: shown.get(name) for name in kept} == kept
    insert.assert_not_called()
    connection.cursor.assert_not_called()


def test_unknown_action_blocks_save(
    client: TestClient, connection: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mantém o formulário preenchido quando a ação informada não existe."""
    monkeypatch.setattr(
        events_router.efiscaliza_api, "fetch_action", Mock(return_value=None)
    )

    assert (
        client.get("/eventos/acao-fiscalizacao", params={"code": 999}).status_code
        == 404
    )
    response = client.post(
        "/eventos/novo",
        data={
            **REQUIRED,
            "name": "Evento de teste",
            "inspection_action_code": "999",
            "action_receipt": ActionReceipt().issue(999, "ACAO_REMOVIDA", FISCAL_ID),
        },
    )

    assert response.status_code == 400
    assert HtmlPage(response.text).fields["inspection_action_code"] == ["999"]
    assert "Nenhuma ação de inspeção encontrada para esse código." in response.text
    connection.cursor.assert_not_called()


# O comprovante emitido na consulta da ação 222 pelo fiscal da sessão.
VALID_RECEIPT = ActionReceipt().issue(222, "ACAO_B", FISCAL_ID)


@pytest.mark.parametrize(
    ("receipt", "code", "fiscal_id", "max_age", "identifier"),
    [
        (VALID_RECEIPT, 222, FISCAL_ID, ActionReceipt.MAX_AGE, "ACAO_B"),
        ("", 222, FISCAL_ID, ActionReceipt.MAX_AGE, None),
        ("x" + VALID_RECEIPT[1:], 222, FISCAL_ID, ActionReceipt.MAX_AGE, None),
        # Outra ação, outro fiscal ou comprovante vencido.
        (VALID_RECEIPT, 111, FISCAL_ID, ActionReceipt.MAX_AGE, None),
        (VALID_RECEIPT, 222, FISCAL_ID + 1, ActionReceipt.MAX_AGE, None),
        (VALID_RECEIPT, 222, FISCAL_ID, -1, None),
    ],
    ids=["valid", "empty", "tampered", "other_action", "other_fiscal", "expired"],
)
def test_receipt_proves_the_looked_up_action(
    monkeypatch: pytest.MonkeyPatch,
    receipt: str,
    code: int,
    fiscal_id: int,
    max_age: int,
    identifier: str | None,
) -> None:
    """O comprovante vale só para a ação e o fiscal da consulta, por um tempo."""
    monkeypatch.setattr(ActionReceipt, "MAX_AGE", max_age)

    assert ActionReceipt().read(receipt, code, fiscal_id) == identifier


def test_code_without_receipt_blocks_save(
    client: TestClient, connection: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recusa o código que não vem com o comprovante da consulta."""
    fetch_action = Mock()
    monkeypatch.setattr(events_router.efiscaliza_api, "fetch_action", fetch_action)

    response = client.post(
        "/eventos/novo",
        data={**REQUIRED, "name": "Evento", "inspection_action_code": "222"},
    )

    assert response.status_code == 400
    assert "O código não corresponde à ação consultada." in response.text
    fetch_action.assert_not_called()
    connection.cursor.assert_not_called()


def test_error_in_other_field_keeps_looked_up_action(
    client: TestClient, connection: MagicMock
) -> None:
    """Reapresenta o texto assinado da ação, e não o enviado pelo navegador."""
    receipt = ActionReceipt().issue(222, "ACAO_B", FISCAL_ID)

    response = client.post(
        "/eventos/novo",
        data={
            **REQUIRED,
            "name": " ",
            "inspection_action_code": "222",
            "action_receipt": receipt,
            "action_text": "valor do navegador",
        },
    )

    assert response.status_code == 400
    fields = HtmlPage(response.text).fields
    assert fields["action_receipt"] == [receipt]
    assert fields["texto-acao-evento"] == ["ACAO_B"]
    assert "valor do navegador" not in response.text
    connection.cursor.assert_not_called()


def test_suggested_name_respects_field_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Limita o nome sugerido ao tamanho aceito no cadastro."""
    action = events_router.efiscaliza_api.InspectionAction("ACAO_B", (), (), "x" * 300)
    monkeypatch.setattr(
        events_router.efiscaliza_api, "fetch_action", Mock(return_value=action)
    )

    response = client.get("/eventos/acao-fiscalizacao", params={"code": 222})

    assert response.json()["name"] == "x" * 200


# Fiscais cadastrados, com dois homônimos.
LOCAL_FISCAIS = [
    {"ID_FISCAL": 7, "NO_FISCAL": "Fiscal de teste"},
    {"ID_FISCAL": 8, "NO_FISCAL": "Fiscal da equipe"},
    {"ID_FISCAL": 9, "NO_FISCAL": "Homonimo"},
    {"ID_FISCAL": 10, "NO_FISCAL": "Homônimo"},
]


@pytest.mark.parametrize(
    ("responsible", "participants", "expected"),
    [
        # Acentos, caixa e espaços não distinguem nomes, nem os repetem.
        (
            ("Novo  Responsável",),
            (
                "FÍSCAL DA EQUIPE",
                " Fiscal   Novo ",
                "fiscal novo",
                "novo responsavel",
                "",
            ),
            SuggestedTeam(None, "Novo Responsável", (8,), ("Fiscal Novo",), False),
        ),
        # Vários responsáveis e homônimos ficam para o usuário escolher.
        (
            ("Fiscal de teste", "Fiscal da equipe"),
            (),
            SuggestedTeam(None, None, (), (), True),
        ),
        ((), ("Homônimo", "Outro"), SuggestedTeam(None, None, (), ("Outro",), True)),
    ],
)
def test_suggested_team(
    responsible: tuple[str, ...], participants: tuple[str, ...], expected
) -> None:
    """Separa a equipe da ação entre fiscais cadastrados e novos."""
    action = events_router.efiscaliza_api.InspectionAction(
        "ACAO_B", responsible, participants
    )

    assert TeamSuggestion().suggest(action, LOCAL_FISCAIS) == expected


def test_success_notice_offers_new_event(
    client: TestClient, connection: MagicMock, action: dict
) -> None:
    """Exibe o resultado na página inicial, com o nome escapado e um só botão."""
    page = client.post(
        "/eventos/novo", data={**REQUIRED, "name": " Festa <b> ", **action}
    )

    notice = HtmlPage(page.text, within="aviso")
    assert page.status_code == 200
    assert "Evento cadastrado" in notice.text
    assert "Festa <b> foi cadastrado com sucesso." in notice.text
    # Além do X, um único botão, que limpa o evento de trabalho.
    assert notice.buttons == ["Fechar", "Cadastrar outro evento"]
    assert notice.forms == {"/contexto"}
    assert notice.fields == {"event_id": [""], "next_route": ["new_event"]}


@pytest.mark.parametrize("failure", ["municipality", "missing_id"])
def test_unexpected_failure_shows_notice_and_keeps_data(
    client: TestClient,
    connection: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    action: dict,
    failure: str,
) -> None:
    """Reapresenta o formulário quando o banco falha fora da gravação prevista."""
    monkeypatch.setattr(
        EventRegistration,
        "identify_municipality",
        Mock(side_effect=OperationalError("detalhe interno"))
        if failure == "municipality"
        else Mock(return_value={"code": 1, "name": "M", "state": "DF"}),
    )
    connection.cursor.return_value.__enter__.return_value.fetchone.return_value = None

    page = client.post(
        "/eventos/novo",
        data={
            **REQUIRED,
            "name": "Evento",
            "latitude": "-15",
            "longitude": "-47",
            **action,
        },
    )

    assert page.status_code == 503
    assert "O evento não foi cadastrado" in HtmlPage(page.text, within="aviso").text
    assert HtmlPage(page.text).fields["name"] == ["Evento"]
    assert "detalhe interno" not in page.text
    connection.commit.assert_not_called()


def test_event_without_action_is_not_saved(
    client: TestClient, connection: MagicMock
) -> None:
    """Exige a ação de inspeção em todo evento."""
    response = client.post(
        "/eventos/novo",
        data={**REQUIRED, "name": "Evento", "inspection_action_code": " "},
    )

    assert response.status_code == 400
    assert "Informe o código da ação de inspeção." in response.text
    connection.cursor.assert_not_called()


def test_action_from_other_event_is_rejected_on_lookup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, free_action: Mock
) -> None:
    """Indica o evento que já usa a ação, sem consultar o eFiscaliza."""
    fetch_action = Mock()
    monkeypatch.setattr(events_router.efiscaliza_api, "fetch_action", fetch_action)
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
    """Recusa o envio com uma ação que outro evento passou a usar."""
    free_action.return_value = (
        'Esta ação já está cadastrada no evento "São João" (nº 5).',
        5,
    )

    response = client.post(
        "/eventos/novo", data={**REQUIRED, "name": "Evento", **action}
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
    """Traduz a violação do índice único quando outro cadastro grava a ação antes."""
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.execute.side_effect = UniqueViolation(
        info={DiagnosticField.CONSTRAINT_NAME: b"IX_TB_EVENTO_03"}
    )

    response = client.post(
        "/eventos/novo", data={**REQUIRED, "name": "Evento", **action}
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
    """Identifica o evento ativo dono da ação, exceto o próprio evento em edição."""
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
    response = client.get("/eventos/novo")

    assert response.status_code == 503
    assert "Não foi possível carregar o formulário" in response.text


def test_form_offers_event_groups(client: TestClient) -> None:
    """O formulário começa com a lista de grupos oculta."""
    page = HtmlPage(client.get("/eventos/novo").text)

    assert "Possui grupo de eventos?" in page.text
    assert page.fields["in_group"] == ["0"]
    assert "event_group_id" in page.hidden_fields
    assert page.options["event_group_id"] == {
        "": "Selecione o grupo",
        "3": "Copa do Mundo",
    }


def test_save_event_in_group(
    client: TestClient, connection: MagicMock, action: dict
) -> None:
    """O evento marcado como parte de um grupo grava o grupo escolhido."""
    response = client.post(
        "/eventos/novo",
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
        "/eventos/novo",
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
        "/eventos/novo",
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


# --- Numeração das etiquetas ---


MODEL = {"source": "design", "design": {"model": "top", "color": "#B3261E"}}
# 1 a 500 e 731 permitidas; 900 a 950 de uso não permitido.
RANGES = {
    "label_acronyms": ["RIO", ""],
    "label_initial_numbers": ["00001", "731"],
    "label_final_numbers": ["500", ""],
    "forbidden_acronyms": [""],
    "forbidden_initial_numbers": ["900"],
    "forbidden_final_numbers": ["950"],
}


@pytest.fixture
def saved_batches(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Substitui a gravação dos lotes, que tem testes próprios."""
    mock = Mock()
    monkeypatch.setattr(EventHandler, "_add_label_batches", mock)
    return mock


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        (
            {},
            [
                LabelBatch(None, 42, "UM_LOCAL", 1, 500, "RIO"),
                LabelBatch(None, 42, "UM_LOCAL", 731, 731),
                LabelBatch(None, 42, "NAO_PERMITIDO", 900, 950),
            ],
        ),
        # Num grupo, as etiquetas de uso não permitido são do grupo.
        (
            {"in_group": "1", "event_group_id": "3"},
            [
                LabelBatch(3, 42, "UM_LOCAL", 1, 500, "RIO"),
                LabelBatch(3, 42, "UM_LOCAL", 731, 731),
            ],
        ),
        ({"has_labeling_test": "0"}, []),
        ({key: [] for key in RANGES}, []),
    ],
)
def test_save_event_with_label_numbers(
    client: TestClient,
    connection: MagicMock,
    action: dict,
    saved_batches: Mock,
    changes: dict,
    expected: list,
) -> None:
    """Cada trecho contínuo vira um lote do evento, se ele tiver teste."""
    data = {
        **REQUIRED,
        "name": "Evento",
        "has_labeling_test": "1",
        **RANGES,
        **action,
        **changes,
    }
    response = client.post("/eventos/novo", data=data, follow_redirects=False)

    assert response.status_code == 303
    saved_batches.assert_called_once_with(expected)


def test_label_model_waits_for_a_range(
    client: TestClient, connection: MagicMock, action: dict
) -> None:
    """Sem faixa, o modelo da etiqueta fica escondido e não é enviado; com faixa, volta."""
    page = HtmlPage(client.get("/eventos/novo").text)
    identities = {"label_identity", "forbidden_identity"}
    assert identities <= page.disabled_fields & page.hidden_fields
    assert "Adicione uma faixa para escolher o modelo." in page.text
    assert "Etiquetas permitidas (opcional)" in page.text

    ranges = {
        "label_acronyms": ["RIO"],
        "label_initial_numbers": ["1"],
        "label_final_numbers": ["10"],
    }
    data = {**REQUIRED, "name": " ", "has_labeling_test": "1", **ranges, **action}
    page = HtmlPage(client.post("/eventos/novo", data=data).text)
    assert "label_identity" not in page.disabled_fields | page.hidden_fields
    assert "forbidden_identity" in page.disabled_fields


@pytest.mark.parametrize(
    ("numbers", "message"),
    [
        ({"label_initial_numbers": ["1", "x"]}, "só com números"),
        ({"forbidden_initial_numbers": ["500"]}, "00500 está em mais de uma faixa"),
        ({"forbidden_identity": "{}x"}, "valor inválido"),
        ({"label_identity": '{"source": "image"}'}, "Escolha o arquivo"),
        (
            {
                "forbidden_identity": json.dumps(MODEL),
                "forbidden_acronyms": [],
                "forbidden_initial_numbers": [],
                "forbidden_final_numbers": [],
            },
            "ao menos uma faixa",
        ),
    ],
)
def test_invalid_label_numbers_block_event(
    client: TestClient,
    connection: MagicMock,
    action: dict,
    numbers: dict,
    message: str,
) -> None:
    """A numeração inválida volta ao formulário e nada é gravado."""
    response = client.post(
        "/eventos/novo",
        data={
            **REQUIRED,
            "name": "Evento",
            "has_labeling_test": "1",
            **RANGES,
            **numbers,
            **action,
        },
    )

    assert response.status_code == 400
    assert message in response.text
    assert "RIO" in HtmlPage(response.text).fields["label_acronyms"]
    connection.commit.assert_not_called()


def test_occupied_label_numbers_undo_event(
    client: TestClient, connection: MagicMock, action: dict, saved_batches: Mock
) -> None:
    """Faixa já usada no grupo desfaz também a gravação do evento."""
    batch = LabelBatch(3, 42, "UM_LOCAL", 1, 500)
    saved_batches.side_effect = BatchOverlapError(batch, batch)

    response = client.post(
        "/eventos/novo", data={**REQUIRED, "name": "Evento", **action}
    )

    assert response.status_code == 400
    assert "se sobrepõe à do lote" in response.text
    connection.commit.assert_not_called()


# --- Escolha do cadastro e grupo de eventos ---

GROUP_URL = "/cadastro/grupo-de-eventos"


def test_save_event_group(client: TestClient, connection: MagicMock) -> None:
    """O grupo é gravado com o nome sem espaços sobrando e volta à escolha."""
    assert "name" in HtmlPage(client.get(GROUP_URL).text).required
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = {
        "ID_GRUPO_EVENTO": 9,
        "NO_GRUPO_EVENTO": "Jogos <Olímpicos>",
        "IC_TESTE_ETIQUETAGEM": 1,
    }

    response = client.post(
        GROUP_URL, data={"name": "  Jogos   <Olímpicos> ", "has_labeling_test": "1"}
    )

    query, params = cursor.execute.call_args.args
    assert "INSERT INTO" in query.as_string()
    assert params == ("Jogos <Olímpicos>", 1)
    assert str(response.url).endswith("/cadastro/evento")
    assert "Jogos <Olímpicos> já pode ser escolhido" in HtmlPage(response.text).text
    assert "Grupo cadastrado" not in client.get("/cadastro/evento").text


def test_save_group_with_label_numbers(
    client: TestClient, connection: MagicMock, saved_batches: Mock
) -> None:
    """Os lotes do grupo valem em todos os eventos ou são de uso não permitido."""
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = {
        "ID_GRUPO_EVENTO": 9,
        "NO_GRUPO_EVENTO": "Copa",
        "IC_TESTE_ETIQUETAGEM": 1,
    }
    data = {
        "name": "Copa",
        "has_labeling_test": "1",
        **RANGES,
        "label_identity": '{"source": "image"}',
        "forbidden_identity": json.dumps(MODEL),
    }
    buffer = BytesIO()
    Image.new("RGB", (300, 100), "red").save(buffer, "PNG")
    image = {"label_image": ("a.png", buffer.getvalue())}
    client.post(GROUP_URL, data=data, files=image)
    (batches,) = saved_batches.call_args.args
    assert [
        (
            b.event_group_id,
            b.permission_code,
            b.initial_number,
            b.final_number,
            b.acronym,
        )
        for b in batches
    ] == [
        (9, "TODOS", 1, 500, "RIO"),
        (9, "TODOS", 731, 731, None),
        (9, "NAO_PERMITIDO", 900, 950, None),
    ]
    assert batches[0].art is batches[1].art
    assert batches[0].art.content.startswith(b"\x89PNG")
    assert (batches[0].art.width, batches[0].art.height) == (300, 100)
    assert batches[2].art.design is not None and batches[2].art.content is None

    # Com erro, as faixas e o desenho voltam; o arquivo precisa ser escolhido de novo.
    response = client.post(GROUP_URL, data=data)
    assert response.status_code == 400
    assert "Escolha o arquivo" in response.text
    fields = HtmlPage(response.text).fields
    assert fields["label_acronyms"] == ["RIO", ""]
    assert json.loads(fields["forbidden_identity"][0])["source"] == "design"


LOCAL = {
    "local_acronyms": ["SAL", "REC"],
    "local_initial_numbers": ["1001", "1001"],
    "local_final_numbers": ["1500", "1500"],
    "local_identity": json.dumps(
        {"source": "design", "design": {"model": "side", "color": "#F47B20"}}
    ),
}


def test_group_registration_has_local_labels(client: TestClient) -> None:
    """O cadastro do grupo tem o bloco das etiquetas locais, por sede."""
    page = HtmlPage(client.get(GROUP_URL).text)
    assert "Etiquetas locais, por sede (opcional)" in page.text
    assert "local_identity" in page.fields
    assert "local_identity" not in HtmlPage(client.get("/eventos/novo").text).fields


def test_save_group_with_local_labels(
    client: TestClient, connection: MagicMock, saved_batches: Mock
) -> None:
    """Cada faixa local aguarda a sede; sedes diferentes repetem números."""
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = {
        "ID_GRUPO_EVENTO": 9,
        "NO_GRUPO_EVENTO": "Copa",
        "IC_TESTE_ETIQUETAGEM": 1,
    }
    client.post(GROUP_URL, data={"name": "Copa", "has_labeling_test": "1", **LOCAL})

    (batches,) = saved_batches.call_args.args
    assert [
        (b.event_id, b.permission_code, b.initial_number, b.acronym) for b in batches
    ] == [
        (None, "UM_LOCAL", 1001, "SAL"),
        (None, "UM_LOCAL", 1001, "REC"),
    ]
    # Uma arte por modelo: a mesma escolha, mas cada sede muda a sua depois.
    assert batches[0].art is batches[1].art and batches[0].art.design is not None


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"local_acronyms": ["", "REC"]}, "Informe o prefixo da sede"),
        ({"local_initial_numbers": ["400", "1001"]}, "está em mais de uma faixa"),
    ],
)
def test_invalid_local_labels(
    client: TestClient, saved_batches: Mock, changes: dict, message: str
) -> None:
    """Faixa local sem sede, ou que repete uma faixa geral, é recusada."""
    data = {"name": "Copa", "has_labeling_test": "1", **RANGES, **LOCAL, **changes}

    response = client.post(GROUP_URL, data=data)

    assert response.status_code == 400 and message in response.text
    saved_batches.assert_not_called()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"name": "   "}, "Informe o nome"),
        ({"name": "x" * 201}, "até 200 caracteres"),
        ({"name": "Copa", "has_labeling_test": "2"}, "Informe se o grupo possui teste"),
    ],
)
def test_invalid_group_is_not_saved(
    client: TestClient, connection: MagicMock, data: dict, message: str
) -> None:
    """Um campo inválido é recusado antes do banco."""
    response = client.post(GROUP_URL, data=data)

    assert response.status_code == 400
    assert message in response.text
    connection.cursor.assert_not_called()


def test_repeated_group_name_is_not_saved(
    client: TestClient, connection: MagicMock
) -> None:
    """O nome repetido é recusado mesmo com outras maiúsculas, e os valores voltam."""
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [
        {
            "ID_GRUPO_EVENTO": 3,
            "NO_GRUPO_EVENTO": "Copa do Mundo",
            "IC_TESTE_ETIQUETAGEM": 1,
        }
    ]

    response = client.post(
        GROUP_URL, data={"name": "COPA DO MUNDO", "has_labeling_test": "1"}
    )

    assert response.status_code == 400
    page = HtmlPage(response.text)
    assert 'Já existe o grupo "Copa do Mundo".' in page.text
    assert page.fields["name"] == ["COPA DO MUNDO"]
    assert page.fields["has_labeling_test"] == ["1"]
    queries = [item.args[0].as_string() for item in cursor.execute.call_args_list]
    assert not any("INSERT" in query for query in queries)


@pytest.mark.parametrize(
    ("failure", "status"), [(UniqueViolation(), 400), (OperationalError(), 503)]
)
def test_group_write_failure(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    status: int,
) -> None:
    """Cadastro simultâneo do mesmo nome é recusa; banco fora do ar, falha."""
    monkeypatch.setattr(EventHandler, "find_event_group", lambda *_: None)
    monkeypatch.setattr(EventHandler, "insert_event_group", Mock(side_effect=failure))

    assert client.post(GROUP_URL, data={"name": "Copa"}).status_code == status
