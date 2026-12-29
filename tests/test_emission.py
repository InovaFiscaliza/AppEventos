"""Testes do que é próprio da emissão suspeita; o resto está em test_records.py."""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from doubles import EMISSION_FORM, FakeRecords, stub
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

from src.modules.common.models import EmittedFrequency
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.models import EmissionFiscal
from src.modules.utes.ute_handler import UteHandler

FORM_URL = "/cadastro/emissao-suspeita"
QUERY_URL = "/consulta/emissao-suspeita"


def test_save_builds_the_emission(
    team_client: TestClient, records: FakeRecords
) -> None:
    """Uma emissão sem entidade é gravada, com os valores convertidos."""
    team_client.post(FORM_URL, data=EMISSION_FORM)

    (emission,) = records.inserted
    assert (emission.entity, emission.responsibles) == (None, ())
    # A hora digitada é a de Brasília.
    assert emission.emitted_at == datetime(
        2026, 6, 1, 14, 30, tzinfo=ZoneInfo("America/Sao_Paulo")
    )
    assert emission.latitude == Decimal("-22.912167")
    assert emission.is_interferer is True
    assert (emission.ute_id, emission.notes) == (None, None)
    assert emission.frequencies == (
        EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),
    )
    assert emission.fiscais == (EmissionFiscal(42),)


def test_save_accepts_point_in_other_state(
    team_client: TestClient, records: FakeRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Perto da divisa, o município identificado pelo ponto pode ser de outra UF."""
    neighbor = {
        "CO_MUNICIPIO_IBGE": 3106200,
        "NO_MUNICIPIO": "Belo Horizonte",
        "SG_UF": "MG",
    }
    stub(monkeypatch, EmissionHandler, get_municipality=neighbor)
    form = {**EMISSION_FORM, "municipality_ibge_code": "3106200"}
    team_client.post(FORM_URL, data=form)
    assert records.inserted[0].municipality_ibge_code == 3106200

    # Com erro, o município de outra UF continua escolhido na lista.
    page = HtmlPage(team_client.post(FORM_URL, data={**form, "location": ""}).text)
    assert page.fields["emissao-municipio"] == ["Belo Horizonte/MG"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"emitted_at": ""}, "Informe a data e a hora da emissão."),
        ({"emitted_at": "ontem"}, "Informe uma data e hora válidas."),
        ({"emitted_at": "2099-01-01T10:00"}, "não podem estar no futuro"),
        ({"identification_code": "OUTRO"}, "Escolha a identificação da emissão."),
        ({"is_interferer": ""}, "Informe se a emissão é interferente."),
        ({"ute_id": "10"}, "A UTE escolhida não vale neste evento"),
        (
            {"frequencies_mhz": [], "bandwidths_khz": [], "application_type_ids": []},
            "Informe ao menos uma frequência da emissão.",
        ),
    ],
)
def test_save_rejects_invalid_data(
    team_client: TestClient, records: FakeRecords, changes: dict, message: str
) -> None:
    """As recusas próprias da emissão."""
    response = team_client.post(FORM_URL, data={**EMISSION_FORM, **changes})

    assert response.status_code == 400
    assert message in HtmlPage(response.text).text
    assert records.inserted == []


def test_detail_does_not_open_without_the_utes(
    team_client: TestClient, records: FakeRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem as UTEs o formulário não abre: a indicada sumiria ao salvar."""
    stub(monkeypatch, UteHandler, list_utes=OperationalError())
    page = HtmlPage(team_client.get(f"{QUERY_URL}/7").text)

    assert "Não foi possível carregar a emissão" in page.text
    assert "ute_id" not in page.fields
