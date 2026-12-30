"""Testes do cadastro de evento e de grupo de eventos."""

import json
from datetime import date
from decimal import Decimal
from io import BytesIO
from unittest.mock import ANY, MagicMock, Mock
from urllib.parse import urljoin

import pytest
from doubles import stub
from fastapi.testclient import TestClient
from html_page import HtmlPage
from PIL import Image
from psycopg import Connection
from psycopg.errors import ForeignKeyViolation
from psycopg.pq import DiagnosticField, TransactionStatus

from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import EventGroup, EventPermissions, SuggestedTeam
from src.modules.events.team_suggestion import TeamSuggestion
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import BatchOverlapError, LabelBatch, TaggingError
from src.utils import efiscaliza_api
from src.utils.efiscaliza_api import InspectionAction

FISCAL_ID = 42
FORM_URL = "/eventos/novo"
GROUP_URL = "/cadastro/grupo-de-eventos"
ACTION_URL = "/eventos/acao-fiscalizacao"
FISCAIS = [
    {"ID_FISCAL": 7, "NO_FISCAL": "Fiscal de teste"},
    {"ID_FISCAL": 8, "NO_FISCAL": "Fiscal da equipe"},
]
BRASILIA = {"code": 5300108, "name": "Brasília", "state": "DF"}
RECEIPT = ActionReceipt().issue(1, "ACAO_1", FISCAL_ID)
# Só os campos obrigatórios, com a ação já verificada.
FORM = {
    "name": "Evento",
    "start_date": "2027-02-06",
    "end_date": "2027-02-10",
    "latitude": "-15.7939",
    "longitude": "-47.8828",
    "responsible_fiscal_id": "7",
    "inspection_action_code": "1",
    "action_receipt": RECEIPT,
}
OTHER_EVENT = ('Esta ação já está cadastrada no evento "São João" (nº 5).', 5)
MODEL = json.dumps({"source": "design", "design": {"model": "top", "color": "#B3261E"}})
# 1 a 500 e 731 permitidas; 900 a 950 proibidas.
RANGES = {
    "label_scopes": ["event", "event", "forbidden"],
    "label_acronyms": ["RIO", "", ""],
    "label_initial_numbers": ["00001", "731", "900"],
    "label_final_numbers": ["500", "", "950"],
}
# Só as permitidas: num grupo, as proibidas são dele.
ALLOWED = {key: values[:2] for key, values in RANGES.items()}
# No grupo, as permissões se misturam na mesma lista.
GROUP_RANGES = {
    "label_scopes": ["all", "waiting", "forbidden", "all", "waiting"],
    "label_acronyms": ["RIO", "SAL", "", "", "REC"],
    "label_initial_numbers": ["00001", "1001", "900", "731", "1001"],
    "label_final_numbers": ["500", "1500", "950", "", "1500"],
    "local_identity": MODEL,
}
GROUP_FORM = {"name": "Copa", "has_labeling_test": "1"}
COPA = EventGroup(id=3, name="Copa do Mundo", has_labeling_test=True)
IN_GROUP = {"in_group": "1", "event_group_id": "3", "has_labeling_test": "1"}
# Lote do grupo que aguarda o evento da sede.
WAITING = LabelBatch(3, None, "UM_LOCAL", 1, 2000, "RIO", id=8)


@pytest.fixture
def action(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Consulta da ação no eFiscaliza, que acha a ACAO_1, sem equipe."""
    fetch = Mock(return_value=InspectionAction("ACAO_1", (), ()))
    monkeypatch.setattr(efiscaliza_api, "fetch_action", fetch)
    return fetch


@pytest.fixture
def owner(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Consulta do evento dono da ação, que a dá como livre."""
    lookup = Mock(return_value=(None, None))
    stub(monkeypatch, EventRegistration, describe_registered_action=lookup)
    return lookup


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch, sign_in, action: Mock, owner: Mock
) -> TestClient:
    """Administrador, com dois fiscais, um grupo e todo ponto em Brasília."""
    stub(monkeypatch, FiscalHandler, list_fiscais_for_event=FISCAIS)
    stub(
        monkeypatch,
        EventHandler,
        list_event_groups=[COPA],
        get_event_group=COPA,
        find_event_group=None,
    )
    stub(monkeypatch, LabelBatchHandler, list_waiting_batches=[WAITING])
    stub(monkeypatch, EventRegistration, identify_municipality=BRASILIA)
    return sign_in("admin", fiscal_id=FISCAL_ID)


@pytest.fixture
def insert(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Gravação do evento, que recebe (evento, equipe, lotes)."""
    mock = Mock(return_value=42)
    stub(monkeypatch, EventHandler, insert_event=mock)
    return mock


@pytest.fixture
def insert_group(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Gravação do grupo, que recebe (grupo, lotes)."""
    mock = Mock(side_effect=lambda group, batches: group)
    stub(monkeypatch, EventHandler, insert_event_group=mock)
    return mock


@pytest.fixture
def connection(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Simula a sessão PostgreSQL usada pelo DbHandler."""
    session = MagicMock(spec=Connection)
    session.closed = session.broken = False
    session.info.transaction_status = TransactionStatus.IDLE
    cursor = session.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = {"ID_EVENTO": 42}
    cursor.rowcount = 2
    stub(monkeypatch, Connection, connect=lambda *_, **__: session)
    return session


# --- Formulário ---


# --- Ação de inspeção ---


def test_action_lookup_suggests_event_and_team(
    client: TestClient, action: Mock
) -> None:
    """A consulta devolve nome, período e equipe da ação, com o comprovante."""
    action.return_value = InspectionAction(
        "ACAO_2026_00162",
        ("FISCAL DE TESTE",),
        ("Fiscal da equipe",),
        "São João" + "o" * 300,
        date(2026, 6, 1),
    )

    assert client.get(ACTION_URL, params={"code": 248368}).json() == {
        "identifier": "ACAO_2026_00162",
        "receipt": ANY,
        # O nome cabe no campo do cadastro.
        "name": "São João" + "o" * 192,
        "start_date": "2026-06-01",
        "end_date": None,
        "responsible": 7,
        "participants": [8],
        "new_responsible": None,
        "new_participants": [],
        "incomplete_team": False,
    }


@pytest.mark.parametrize(
    ("event_id", "expected"),
    [(None, OTHER_EVENT), (7, OTHER_EVENT), (5, (None, None))],
)
def test_action_belongs_to_a_single_active_event(
    monkeypatch: pytest.MonkeyPatch, event_id: int | None, expected: tuple
) -> None:
    """Identifica o evento ativo dono da ação, exceto o próprio evento em edição."""
    select = Mock(return_value=[{"ID_EVENTO": 5, "NO_EVENTO": "São João"}])
    stub(monkeypatch, EventHandler, _select_batch=select)

    found = EventRegistration().describe_registered_action(248368, event_id)

    assert found == expected
    assert select.call_args.args[1] == {"IC_ATIVO": 1, "CO_ACAO_INSPECAO": 248368}


@pytest.mark.parametrize(
    ("receipt", "code", "fiscal_id", "max_age", "identifier"),
    [
        (RECEIPT, 1, FISCAL_ID, ActionReceipt.MAX_AGE, "ACAO_1"),
        ("", 1, FISCAL_ID, ActionReceipt.MAX_AGE, None),
        ("x" + RECEIPT[1:], 1, FISCAL_ID, ActionReceipt.MAX_AGE, None),
        (RECEIPT, 111, FISCAL_ID, ActionReceipt.MAX_AGE, None),
        (RECEIPT, 1, FISCAL_ID + 1, ActionReceipt.MAX_AGE, None),
        (RECEIPT, 1, FISCAL_ID, -1, None),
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
    responsible: tuple[str, ...], participants: tuple[str, ...], expected: SuggestedTeam
) -> None:
    """Separa a equipe da ação entre fiscais cadastrados e novos."""
    homonyms = [
        {"ID_FISCAL": 9, "NO_FISCAL": "Homonimo"},
        {"ID_FISCAL": 10, "NO_FISCAL": "Homônimo"},
    ]
    action = InspectionAction("ACAO_B", responsible, participants)

    assert TeamSuggestion().suggest(action, FISCAIS + homonyms) == expected


# --- Gravação do evento ---


def test_save_builds_the_event(client: TestClient, insert: Mock) -> None:
    """O evento é gravado com o município do ponto e a ação do eFiscaliza."""
    form = {
        **FORM,
        "name": "  Carnaval 2027 ",
        # Um valor forjado não substitui o do servidor.
        "municipality": "3550308",
        "action_text": "valor do navegador",
        "fiscal_ids": ["8", "7", "8"],
        "has_labeling_test": "1",
        "notes": "Observação do evento.",
    }
    response = client.post(FORM_URL, data=form, follow_redirects=False)

    assert response.status_code == 303
    assert urljoin(FORM_URL, response.headers["location"]) == "/"
    event, team, batches, _ = insert.call_args.args
    assert (event.name, event.start_date, event.end_date) == (
        "Carnaval 2027",
        date(2027, 2, 6),
        date(2027, 2, 10),
    )
    assert (event.latitude, event.longitude) == (
        Decimal("-15.793900"),
        Decimal("-47.882800"),
    )
    assert (event.municipality_ibge_code, event.state) == (5300108, "DF")
    assert (event.inspection_action_code, event.inspection_action) == (1, "ACAO_1")
    assert (event.responsible_fiscal_id, set(team)) == (7, {7, 8})
    assert (event.has_labeling_test, event.notes, event.event_group_id) == (
        True,
        "Observação do evento.",
        None,
    )
    assert batches == []


def test_event_can_be_saved_without_action(
    client: TestClient, insert: Mock, action: Mock
) -> None:
    """Sem código, o evento é gravado sem ação e sem consultar o eFiscaliza."""
    form = {**FORM, "inspection_action_code": " ", "action_receipt": ""}
    response = client.post(FORM_URL, data=form, follow_redirects=False)

    assert response.status_code == 303
    columns = insert.call_args.args[0].columns()
    assert (columns["CO_ACAO_INSPECAO"], columns["TX_ACAO_INSPECAO"]) == (None, None)
    action.assert_not_called()


def test_event_and_team_are_written_together(
    client: TestClient, connection: MagicMock
) -> None:
    """A equipe leva o coordenador; se um vínculo falhar, o evento é desfeito."""
    cursor = connection.cursor.return_value.__enter__.return_value
    form = {**FORM, "fiscal_ids": ["8"]}

    client.post(FORM_URL, data=form)
    assert cursor.executemany.call_args.args[1] == [(42, 7, 1), (42, 8, 0)]
    connection.commit.assert_called_once_with()

    connection.reset_mock()
    cursor.executemany.side_effect = ForeignKeyViolation(
        info={DiagnosticField.CONSTRAINT_NAME: b"FK_TB_EVENTO_FISCAL_TB_FISCAL"}
    )
    response = client.post(FORM_URL, data=form)
    assert response.status_code == 400
    assert "Um dos fiscais da equipe não está mais disponível." in response.text
    connection.rollback.assert_called_once_with()
    connection.commit.assert_not_called()


def test_new_event_becomes_work_event(
    client: TestClient, insert: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O evento criado vira o de trabalho, e o aviso oferece cadastrar outro."""
    events = [{"ID_EVENTO": 42, "NO_EVENTO": "Festa <b>"}]
    access = EventPermissions({"admin": "Administrador"}, "admin", {}, events)
    stub(monkeypatch, EventAccess, fetch=access)

    page = client.post(FORM_URL, data={**FORM, "name": " Festa <b> "}).text

    assert HtmlPage(page, within="evento").fields["event_id"] == ["42"]
    notice = HtmlPage(page, within="aviso")
    assert "Festa <b> foi cadastrado com sucesso." in notice.text
    assert notice.buttons == ["Fechar", "Cadastrar outro evento"]
    assert notice.fields == {"event_id": [""], "next_route": ["new_event"]}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": "   "}, "Informe o nome do evento."),
        ({"start_date": ""}, "Informe as datas de início e de fim."),
        ({"end_date": ""}, "Informe as datas de início e de fim."),
        ({"end_date": "2027-02-01"}, "não pode ser anterior à data de início."),
        ({"latitude": "", "longitude": ""}, "Informe a latitude e a longitude."),
        ({"longitude": ""}, "Informe a latitude e a longitude."),
        ({"responsible_fiscal_id": ""}, "Selecione o fiscal responsável."),
        ({"inspection_action_code": "abc"}, "Informe um código de ação válido."),
        ({"action_receipt": ""}, "O código não corresponde à ação consultada."),
        ({"in_group": "1"}, "Selecione o grupo de eventos."),
        ({"in_group": "1", "event_group_id": "abc"}, "grupo"),
        (
            {"responsible_fiscal_id": "7", "new_responsible_name": "Fiscal Novo"},
            "Selecione um só fiscal responsável.",
        ),
        (
            {"new_fiscal_names": ["Fora da Ação"]},
            "Os fiscais ainda não cadastrados devem pertencer à equipe da ação.",
        ),
    ],
)
def test_invalid_event_is_not_saved(
    client: TestClient, insert: Mock, changes: dict, message: str
) -> None:
    """Cada regra recusa o evento e devolve o que foi digitado."""
    form = {**FORM, "fiscal_ids": ["8"], **changes}
    response = client.post(FORM_URL, data=form)

    page = HtmlPage(response.text)
    assert response.status_code == 400
    assert message in page.text
    assert page.fields["fiscal_ids"] == ["8"]
    assert page.fields.get("new_fiscal_names", []) == form.get("new_fiscal_names", [])
    # A ação volta com o texto do comprovante, não com o do navegador.
    if form["action_receipt"] and form["inspection_action_code"] == "1":
        assert page.fields["texto-acao-evento"] == ["ACAO_1"]
    insert.assert_not_called()


def test_dependencies_can_refuse_the_event(
    client: TestClient,
    insert: Mock,
    action: Mock,
    owner: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O ponto sem município, a ação de outro evento e a inexistente são recusados."""

    def refusal() -> str:
        response = client.post(FORM_URL, data=FORM)
        assert response.status_code == 400
        return HtmlPage(response.text).text

    action.return_value = None
    assert "Nenhuma ação de inspeção encontrada para esse código." in refusal()
    assert client.get(ACTION_URL, params={"code": 1}).status_code == 404
    owner.return_value = OTHER_EVENT
    assert OTHER_EVENT[0] in refusal()
    stub(monkeypatch, EventRegistration, identify_municipality=None)
    assert "Não foi possível identificar um município único" in refusal()
    insert.assert_not_called()


def test_new_fiscais_of_the_action_are_registered(
    client: TestClient, insert: Mock, action: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Os fiscais novos da ação são gravados e entram no evento, sem repetição."""
    action.return_value = InspectionAction(
        "ACAO_1", ("Novo Responsável",), ("Fiscal da equipe", "Fiscal Novo")
    )
    register = Mock(return_value=[50, 51])
    stub(monkeypatch, FiscalHandler, insert_minimal_fiscal=register)
    form = {
        **FORM,
        "responsible_fiscal_id": "",
        "new_responsible_name": " novo  responsável ",
        "fiscal_ids": ["8"],
        "new_fiscal_names": ["Fiscal Novo", "FISCAL NOVO", "Novo Responsável"],
    }
    client.post(FORM_URL, data=form)

    register.assert_called_once_with(["novo responsável", "Fiscal Novo"])
    event, team, *_ = insert.call_args.args
    assert (event.responsible_fiscal_id, set(team)) == (50, {8, 50, 51})


# --- Etiquetas do evento ---


@pytest.mark.parametrize(
    ("changes", "group_id", "expected"),
    [
        (
            {},
            None,
            [
                ("UM_LOCAL", 1, 500, "RIO"),
                ("UM_LOCAL", 731, 731, None),
                ("NAO_PERMITIDO", 900, 950, None),
            ],
        ),
        (
            {**IN_GROUP, **ALLOWED},
            3,
            [("UM_LOCAL", 1, 500, "RIO"), ("UM_LOCAL", 731, 731, None)],
        ),
        # Com a resposta Não, o grupo e as faixas que sobraram não valem.
        (
            {"has_labeling_test": "0", "in_group": "0", "event_group_id": "3"},
            None,
            [],
        ),
        ({key: [] for key in RANGES}, None, []),
    ],
    ids=["alone", "in_group", "without_test", "without_ranges"],
)
def test_each_range_becomes_a_batch(
    client: TestClient,
    insert: Mock,
    changes: dict,
    group_id: int | None,
    expected: list,
) -> None:
    """Cada trecho contínuo vira um lote do evento, se ele tiver teste."""
    form = {**FORM, "has_labeling_test": "1", **RANGES, **changes}
    client.post(FORM_URL, data=form)

    event, _, batches, _ = insert.call_args.args
    assert event.event_group_id == group_id
    assert batch_fields(batches) == expected


def batch_fields(batches: list[LabelBatch]) -> list[tuple]:
    """Lotes como (permissão, primeira, última, prefixo)."""
    return [
        (item.permission_code, item.initial_number, item.final_number, item.acronym)
        for item in batches
    ]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"label_initial_numbers": ["1", "x", "900"]}, "só com números"),
        (
            {"label_initial_numbers": ["1", "731", "500"]},
            "00500 está em mais de uma faixa",
        ),
        ({"label_scopes": ["event", "event", "all"]}, "onde cada faixa"),
        # Num grupo, as etiquetas proibidas são dele.
        (IN_GROUP, "onde cada faixa"),
        ({**IN_GROUP, **ALLOWED, "linked_batch_ids": ["x"]}, "etiquetas válidas"),
        ({"forbidden_identity": "{}x"}, "valor inválido"),
        ({"label_identity": '{"source": "image"}'}, "Escolha o arquivo"),
        ({**ALLOWED, "forbidden_identity": MODEL}, "ao menos uma faixa"),
    ],
)
def test_invalid_labels_block_the_event(
    client: TestClient, insert: Mock, changes: dict, message: str
) -> None:
    """A numeração inválida volta ao formulário e nada é gravado."""
    form = {**FORM, "has_labeling_test": "1", **RANGES, **changes}
    response = client.post(FORM_URL, data=form)

    assert response.status_code == 400
    assert message in response.text
    assert "RIO" in HtmlPage(response.text).fields["label_acronyms"]
    insert.assert_not_called()


def test_waiting_group_labels_are_linked_to_the_event(
    client: TestClient, insert: Mock
) -> None:
    """O cadastro oferece as etiquetas do grupo sem evento e liga as marcadas."""
    page = HtmlPage(client.get(FORM_URL).text)
    assert "00001 a 02000" in page.options["linked_batch_ids"]["8"]

    client.post(FORM_URL, data={**FORM, **IN_GROUP, "linked_batch_ids": ["8", "8"]})
    assert insert.call_args.args[2:] == ([], [8])
    # Fora de um grupo, a escolha que sobrou não vale.
    form = {**FORM, "has_labeling_test": "1", "linked_batch_ids": ["8"]}
    client.post(FORM_URL, data=form)
    assert insert.call_args.args[2:] == ([], [])


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (BatchOverlapError(WAITING, WAITING), "marque-a na lista em vez de digitá-la"),
        (TaggingError("já é de outro evento"), "já é de outro evento"),
    ],
)
def test_group_labels_refused_by_the_database(
    client: TestClient, insert: Mock, failure: Exception, message: str
) -> None:
    """A recusa volta ao formulário com as etiquetas ainda marcadas."""
    insert.side_effect = failure
    form = {**FORM, **IN_GROUP, "linked_batch_ids": ["8"]}
    response = client.post(FORM_URL, data=form)

    assert response.status_code == 400 and message in response.text
    assert "checked" in response.text.split('name="linked_batch_ids"')[1].split(">")[0]


def test_event_follows_the_labeling_test_of_its_group(
    client: TestClient, insert: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem teste no grupo, o evento dele também não tem."""
    stub(monkeypatch, EventHandler, get_event_group=EventGroup(3, "Copa", False))
    response = client.post(FORM_URL, data={**FORM, **IN_GROUP})

    assert response.status_code == 400
    assert "não tem teste de etiquetagem, por isso" in HtmlPage(response.text).text
    insert.assert_not_called()
    client.post(FORM_URL, data={**FORM, **IN_GROUP, "has_labeling_test": "0"})
    assert insert.call_args.args[0].event_group_id == 3


# --- Grupo de eventos ---


def test_save_group(client: TestClient, insert_group: Mock) -> None:
    """O grupo é gravado sem espaços sobrando e volta à escolha, com um só aviso."""
    form = {**GROUP_FORM, "name": "  Jogos   <Olímpicos> "}
    response = client.post(GROUP_URL, data=form)

    group, batches = insert_group.call_args.args
    assert (group, batches) == (EventGroup(None, "Jogos <Olímpicos>", True), [])
    assert response.url.path == "/cadastro/evento"
    assert "Jogos <Olímpicos> já pode ser escolhido" in HtmlPage(response.text).text
    assert "Grupo cadastrado" not in client.get("/cadastro/evento").text


def test_group_batches_carry_the_art(client: TestClient, insert_group: Mock) -> None:
    """As faixas valem em todos os eventos, são proibidas ou aguardam a sede."""
    buffer = BytesIO()
    Image.new("RGB", (300, 100), "red").save(buffer, "PNG")
    form = {
        **GROUP_FORM,
        **GROUP_RANGES,
        "label_identity": '{"source": "image"}',
        "forbidden_identity": MODEL,
    }
    image = {"label_image": ("a.png", buffer.getvalue())}
    client.post(GROUP_URL, data=form, files=image)

    _, batches = insert_group.call_args.args
    assert batch_fields(batches) == [
        ("TODOS", 1, 500, "RIO"),
        # Sedes diferentes repetem números.
        ("UM_LOCAL", 1001, 1500, "SAL"),
        ("NAO_PERMITIDO", 900, 950, None),
        ("TODOS", 731, 731, None),
        ("UM_LOCAL", 1001, 1500, "REC"),
    ]
    assert {batch.event_id for batch in batches} == {None}
    # Uma arte por modelo: o arquivo nas gerais, e o desenho nas outras.
    allowed, seat, forbidden, same, _ = (batch.art for batch in batches)
    assert allowed is same and (allowed.width, allowed.height) == (300, 100)
    assert allowed.content.startswith(b"\x89PNG")
    assert seat.design is not None and forbidden.content is None

    # Com erro, as faixas e o desenho voltam; o arquivo é escolhido de novo.
    response = client.post(GROUP_URL, data=form)
    assert response.status_code == 400 and "Escolha o arquivo" in response.text
    fields = HtmlPage(response.text).fields
    assert fields["label_scopes"] == GROUP_RANGES["label_scopes"]
    assert fields["label_acronyms"] == GROUP_RANGES["label_acronyms"]
    assert json.loads(fields["forbidden_identity"][0])["source"] == "design"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": "   "}, "Informe o nome"),
        ({"name": "x" * 201}, "até 200 caracteres"),
        ({"has_labeling_test": "2"}, "Informe se o grupo possui teste"),
        ({"label_acronyms": ["RIO", "", "", "", "REC"]}, "Informe o prefixo da sede"),
        (
            {"label_initial_numbers": ["1", "400", "900", "731", "1001"]},
            "está em mais de uma faixa",
        ),
        ({"label_scopes": ["all"]}, "onde cada faixa"),
    ],
)
def test_invalid_group_is_not_saved(
    client: TestClient, insert_group: Mock, changes: dict, message: str
) -> None:
    """Nome, resposta ou faixa inválida é recusada antes do banco."""
    form = {**GROUP_FORM, **GROUP_RANGES, **changes}
    response = client.post(GROUP_URL, data=form)

    assert response.status_code == 400
    assert message in response.text
    insert_group.assert_not_called()


def test_repeated_group_name_is_not_saved(
    client: TestClient, insert_group: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O nome repetido é recusado com o do grupo gravado, e os valores voltam."""
    copa = EventGroup(3, "Copa do Mundo")
    stub(monkeypatch, EventHandler, find_event_group=copa)
    response = client.post(GROUP_URL, data={**GROUP_FORM, "name": "COPA DO MUNDO"})

    assert response.status_code == 400
    page = HtmlPage(response.text)
    assert 'Já existe o grupo "Copa do Mundo".' in page.text
    assert page.fields["name"] == ["COPA DO MUNDO"]
    assert page.fields["has_labeling_test"] == ["1"]
    insert_group.assert_not_called()
