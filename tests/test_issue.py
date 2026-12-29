"""Testes do que é próprio do incidente; o resto está em test_records.py."""

from decimal import Decimal

import pytest
from doubles import FREQUENCY_FORM, ISSUE_FORM, FakeRecords
from fastapi.testclient import TestClient
from html_page import HtmlPage

from src.modules.common.models import EmittedFrequency
from src.modules.issues.models import IssueFiscal

FORM_URL = "/cadastro/incidente"


@pytest.mark.parametrize(
    ("changes", "frequencies"),
    [
        ({}, ()),
        (FREQUENCY_FORM, (EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),)),
    ],
    ids=["without_frequency", "with_frequency"],
)
def test_save_builds_the_issue(
    team_client: TestClient, records: FakeRecords, changes: dict, frequencies: tuple
) -> None:
    """Entidade e emissões de RF são opcionais; o texto é aparado."""
    team_client.post(FORM_URL, data={**ISSUE_FORM, **changes})

    (issue,) = records.inserted
    assert (issue.type_code, issue.status_code) == ("BSR", "PENDENTE")
    assert (issue.entity, issue.responsibles) == (None, ())
    assert issue.frequencies == frequencies
    assert issue.municipality_ibge_code == 3304557
    # Seis casas, como em NUMERIC(9, 6).
    assert issue.latitude == Decimal("-22.912167")
    assert issue.notes == "Bloqueador ligado"
    assert issue.fiscais == (IssueFiscal(42),)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"notes": "  "}, "Descreva o incidente."),
        ({"type_code": "OUTRO"}, "Escolha o tipo de incidente."),
        ({"location": " "}, "Informe o local ou a referência do incidente."),
        ({"municipality_ibge_code": ""}, "Escolha o município do incidente."),
        ({"status_code": ""}, "Escolha a situação do incidente."),
    ],
)
def test_save_rejects_invalid_data(
    team_client: TestClient, records: FakeRecords, changes: dict, message: str
) -> None:
    """As recusas próprias do incidente, com os textos dele."""
    response = team_client.post(FORM_URL, data={**ISSUE_FORM, **changes})

    assert response.status_code == 400
    assert message in HtmlPage(response.text).text
    assert records.inserted == []
