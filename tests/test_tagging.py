"""Testes do que é próprio do teste de etiquetagem; o resto, em test_records.py."""

from decimal import Decimal

import pytest
from doubles import EVENT, TAGGING_FORM, FakeRecords, stub
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

from src.modules.common.models import EmittedFrequency
from src.modules.events.event_access import EventAccess
from src.modules.events.models import EventPermissions
from src.modules.tagging.models import TaggingFiscal, TaggingLabel
from src.modules.tagging.tagging_handler import TaggingHandler
from src.web.tagging.tagging_pages import label_ranges

FORM_URL = "/cadastro/teste-e-etiquetagem"


# --- Formulário ---


def test_permissions_are_read_once_and_failure_is_reported(
    team_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cabeçalho e página dividem a leitura das permissões; a falha dela é avisada."""
    calls: list = []
    access = EventPermissions({"fiscal": "Fiscal"}, "fiscal", {5: False}, [EVENT])
    stub(monkeypatch, EventAccess, fetch=lambda *args: calls.append(args) or access)
    assert FORM_URL in HtmlPage(team_client.get(FORM_URL).text).forms
    assert len(calls) == 1

    stub(monkeypatch, EventAccess, fetch=OperationalError())
    page = team_client.get(FORM_URL).text
    assert "Não foi possível consultar os eventos" in page
    assert FORM_URL not in HtmlPage(page).forms


# --- Gravação ---


def test_save_builds_the_test(team_client: TestClient, records: FakeRecords) -> None:
    """Grava o teste normalizado e volta ao formulário com a mesma entidade."""
    response = team_client.post(FORM_URL, data=TAGGING_FORM, follow_redirects=False)

    assert response.headers["location"] == "teste-e-etiquetagem?entity_id=55"
    (test,) = records.inserted
    assert test.fiscais == (TaggingFiscal(42),)
    # Etiquetas como impressas, sem repetição, ligadas ao lote da permissão.
    assert test.labels == (TaggingLabel("00001", 1), TaggingLabel("00002", 1))
    assert test.permission_code == "TODOS"
    assert test.frequencies == (
        EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),
    )
    assert (test.equipment_quantity, test.is_equipment_approved) == (2, True)


@pytest.mark.parametrize(
    ("changes", "notes"),
    [
        # O número de homologação fica separado do texto livre.
        (
            {},
            {"codHomologacao": "01234-20-01234", "textObservacao": "Rádio reserva"},
        ),
        (
            {"equipment_type_code": "OUTROS", "equipment_type_other": " Drone "},
            {
                "codHomologacao": "01234-20-01234",
                "tpEquipamento": "Drone",
                "textObservacao": "Rádio reserva",
            },
        ),
        # O texto de "Outros" que sobrou de outra escolha não é gravado.
        (
            {"equipment_type_other": "Drone", "notes": ""},
            {"codHomologacao": "01234-20-01234"},
        ),
        # Sem homologação, o número enviado é descartado.
        ({"is_equipment_approved": "0", "notes": ""}, None),
    ],
    ids=["approved", "other_type", "listed_type", "not_approved"],
)
def test_notes_keep_what_has_no_column(
    team_client: TestClient, records: FakeRecords, changes: dict, notes: dict | None
) -> None:
    """TX_OBSERVACAO é JSONB: leva a homologação, o tipo "Outros" e o texto."""
    team_client.post(FORM_URL, data={**TAGGING_FORM, **changes})

    observation = records.inserted[0].observation()
    assert (observation and observation.obj) == notes


@pytest.mark.parametrize(
    ("license_code", "ute_id", "expected"),
    [("UTE", "9", 9), ("UTE", "", None), ("OUTORGADO", "9", None)],
    ids=["informed", "pending", "other_license"],
)
def test_save_links_the_ute_only_to_its_license(
    team_client: TestClient,
    records: FakeRecords,
    license_code: str,
    ute_id: str,
    expected: int | None,
) -> None:
    """A UTE é opcional e só acompanha a licença UTE."""
    form = {**TAGGING_FORM, "license_code": license_code, "ute_id": ute_id}
    team_client.post(FORM_URL, data=form)

    assert records.inserted[0].columns(3)["ID_UTE"] == expected


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"license_code": "INVENTADA"}, "Escolha a licença"),
        ({"license_code": "UTE", "ute_id": "10"}, "não vale neste evento"),
        ({"approval_number": " "}, "Informe o número de homologação"),
        ({"equipment_type_code": "INVENTADO"}, "Escolha o tipo de equipamento"),
        ({"equipment_type_code": "OUTROS"}, "Informe qual é o tipo de equipamento"),
        (
            {"equipment_quantity": "3"},
            "Informe 3 etiquetas, uma por equipamento. Foram informadas 2.",
        ),
        ({"label_codes": []}, "Foram informadas 0"),
        ({"label_codes": ["00001", "2A"]}, "deve ter só números"),
        ({"label_codes": ["00001", "05000"]}, "não pertence a nenhum lote"),
        ({"permission_code": ""}, "Escolha a permissão"),
        ({"permission_code": "UM_LOCAL"}, "Escolha a permissão"),
        (
            {"label_codes": ["00001", "21001"]},
            "21001 é de um lote Não permitido, e o teste está como Permitido em todos",
        ),
    ],
)
def test_save_rejects_invalid_data(
    team_client: TestClient, records: FakeRecords, changes: dict, message: str
) -> None:
    """As recusas próprias do teste: licença, equipamento e etiquetas."""
    response = team_client.post(FORM_URL, data={**TAGGING_FORM, **changes})

    assert response.status_code == 400
    assert message in response.text
    assert records.inserted == []


@pytest.mark.parametrize("used", ["00002", "2"])
def test_save_blocks_used_label(
    team_client: TestClient,
    records: FakeRecords,
    monkeypatch: pytest.MonkeyPatch,
    used: str,
) -> None:
    """A etiqueta usada em outro teste do lote não se repete; vale o número."""
    row = {"ID_LOTE_ETIQUETA": 1, "CO_ETIQUETA": used, "ID_TESTE_ETIQUETAGEM": 12}
    stub(monkeypatch, TaggingHandler, list_used_labels=[row])
    response = team_client.post(FORM_URL, data=TAGGING_FORM)

    assert response.status_code == 400
    assert f"A etiqueta {used} já foi usada no teste 12" in response.text
    assert records.inserted == []


def test_save_needs_label_batch(
    team_client: TestClient, records: FakeRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem lote de etiquetas no evento, o teste não é gravado."""
    stub(monkeypatch, TaggingHandler, list_label_batches=[])
    response = team_client.post(FORM_URL, data=TAGGING_FORM)

    assert response.status_code == 400
    assert "não tem lote de etiquetas" in response.text
    assert records.inserted == []


def test_lookup_used_labels(
    team_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A consulta devolve as etiquetas da faixa que já estão em outros testes."""
    calls: list = []
    rows = [
        {"ID_LOTE_ETIQUETA": 1, "CO_ETIQUETA": code, "ID_TESTE_ETIQUETAGEM": test_id}
        for code, test_id in (("00012", 3), ("00005", 4), ("00500", 4))
    ]
    stub(
        monkeypatch,
        TaggingHandler,
        list_used_labels=lambda _, *args: calls.append(args) or rows,
    )
    url = f"{FORM_URL}/etiquetas-usadas?event_id=5&first=1&count=20&test_id=99"

    assert team_client.get(url).json() == [
        {"code": "00005", "test_id": 4},
        {"code": "00012", "test_id": 3},
    ]
    # Só os lotes em que a faixa cai são lidos, sem as etiquetas do teste em edição.
    assert calls == [([1], 99)]


# --- Consulta ---


# --- Etiquetas na tela ---


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        # Fora de ordem, com zeros à esquerda e a virada de dezena.
        (
            ["00031", "00010", "00009", "00032"],
            [["00009", "00010"], ["00031", "00032"]],
        ),
        # Outro número de dígitos não continua a faixa.
        (["00009", "00010", "11"], [["00009", "00010"], ["11"]]),
        # Repetidas entram uma vez; não numéricas ficam sozinhas, no fim.
        (["00002", "2A", "00001", "00002"], [["00001", "00002"], ["2A"]]),
        ([], []),
    ],
)
def test_label_ranges_group_sequences(
    labels: list[str], expected: list[list[str]]
) -> None:
    """As etiquetas voltam à tela agrupadas em faixas seguidas."""
    assert label_ranges(labels) == expected
