"""Testes do cadastro de incidente."""

from contextlib import nullcontext
from dataclasses import replace
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

from src.modules.common.models import (
    EmittedFrequency,
    Entity,
    Responsible,
    Ticket,
    TicketFiscal,
    TicketIssue,
)
from src.modules.events.event_handler import EventHandler
from src.modules.issues.issue_handler import IssueHandler
from src.modules.issues.models import Issue, IssueAttachment, IssueFiscal

FISCAL_ID = 42
FORM_URL = "/cadastro/incidente"
TYPES = [
    {"CO_TIPO_INCIDENTE": "BSR", "DE_TIPO_INCIDENTE": "Bloqueador de sinal"},
    {"CO_TIPO_INCIDENTE": "ERB_FAKE", "DE_TIPO_INCIDENTE": "ERB Fake"},
]
STATUSES = [
    {"CO_SITUACAO": "PENDENTE", "DE_SITUACAO": "Pendente"},
    {"CO_SITUACAO": "RELATADA", "DE_SITUACAO": "Relatada"},
]
PROFILES = [{"CO_PERFIL": "PJ", "DE_PERFIL": "Pessoa Jurídica"}]
APPLICATION_TYPES = [
    {
        "ID_TIPO_APLICACAO": 1,
        "DE_TIPO_APLICACAO": "SLP / UHF",
        "VR_FREQ_INICIAL_MHZ": Decimal("360.000"),
        "VR_FREQ_FINAL_MHZ": Decimal("470.000"),
    }
]
MUNICIPALITIES = [
    {"CO_MUNICIPIO_IBGE": 3303302, "NO_MUNICIPIO": "Niterói", "SG_UF": "RJ"},
    {"CO_MUNICIPIO_IBGE": 3304557, "NO_MUNICIPIO": "Rio de Janeiro", "SG_UF": "RJ"},
]
# Só os obrigatórios: sem entidade nem emissões de RF.
VALID_FORM = {
    "notes": " Bloqueador ligado perto do palco ",
    "municipality_ibge_code": "3304557",
    "location": "Portão 3",
    "latitude": "-22.9121674",
    "longitude": "-43.230182",
    "fiscal_ids": ["42"],
    "type_code": "BSR",
    "status_code": "PENDENTE",
}
PDF = ("attachments", ("laudo.pdf", b"%PDF-1.7 laudo", "application/pdf"))


# --- Handler ---


ISSUE = Issue(
    event_id=5,
    type_code="BSR",
    status_code="PENDENTE",
    municipality_ibge_code=3304557,
    location="Portão 3",
    latitude=Decimal("-22.912167"),
    longitude=Decimal("-43.230182"),
    notes="Bloqueador",
    frequencies=(EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),),
    fiscais=(IssueFiscal(42),),
    attachments=(
        IssueAttachment("laudo.pdf", "application/pdf", 14, "a.pdf", "/x/a.pdf"),
    ),
)
PERSON = Responsible("João da Silva", "52998224725")


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui a transação, as gravações e a entidade; devolve os mocks."""
    mocks = {
        "_insert_row": Mock(return_value={"ID_INCIDENTE": 7}),
        "open_ticket": Mock(),
        "_insert_batch": Mock(),
        "save_entity": Mock(return_value=3),
        "link_responsibles": Mock(),
    }
    monkeypatch.setattr(IssueHandler, "_unit_of_work", lambda _: nullcontext())
    for name, mock in mocks.items():
        monkeypatch.setattr(IssueHandler, name, mock)
    return mocks


def test_insert_gives_children_the_issue_id(db: dict[str, Mock]) -> None:
    """Sem entidade, nada se grava nela; as filhas levam o ID do incidente."""
    assert IssueHandler().insert_issue(ISSUE, 42) == 7

    table, columns = db["_insert_row"].call_args.args
    assert table == "TB_INCIDENTE"
    assert (columns["ID_EVENTO"], columns["ID_ENTIDADE"]) == (5, None)
    assert columns["CO_MUNICIPIO_IBGE"] == 3304557
    # Sem horário de abertura válido, vale o padrão do banco.
    assert "DH_CRIACAO" not in columns
    db["save_entity"].assert_not_called()
    batches = dict(call.args for call in db["_insert_batch"].call_args_list)
    assert batches["TB_INCIDENTE_FISCAL"] == [{"ID_INCIDENTE": 7, "ID_FISCAL": 42}]
    assert batches["TB_INCIDENTE_ANEXO"][0]["ID_INCIDENTE"] == 7
    (frequency,) = batches["TB_FREQ_EMITIDA"]
    assert (frequency["ID_INCIDENTE"], frequency["ID_EVENTO"]) == (7, 5)
    # O banco exige um só pai por frequência.
    assert not {"ID_TESTE_ETIQUETAGEM", "ID_EMISSAO_SUSPEITA"} & set(frequency)


def test_insert_with_entity_links_responsibles(db: dict[str, Mock]) -> None:
    """Com entidade, ela é gravada e os responsáveis são vinculados no evento."""
    entity = Entity("PJ", "Rádio Teste Ltda", "11222333000181")

    IssueHandler().insert_issue(
        replace(ISSUE, entity=entity, responsibles=(PERSON,)), 42
    )

    assert db["_insert_row"].call_args.args[1]["ID_ENTIDADE"] == 3
    db["link_responsibles"].assert_called_once_with(5, 3, (PERSON,))


def test_insert_opens_ticket_for_the_issue(db: dict[str, Mock]) -> None:
    """O incidente novo abre um ticket com os fiscais dele, em nome de quem cadastra."""
    IssueHandler().insert_issue(ISSUE, 9)

    db["open_ticket"].assert_called_once_with(
        Ticket(5, fiscais=(TicketFiscal(42),), issues=(TicketIssue(7),)),
        9,
        automatic=True,
    )


# --- Formulário ---


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, sign_in) -> TestClient:
    """Cliente de um fiscal da equipe, com o evento 5 como evento de trabalho."""
    monkeypatch.setattr(
        EventHandler,
        "get_event",
        lambda self, event_id: {"ID_EVENTO": event_id, "SG_UF": "RJ"},
    )
    monkeypatch.setattr(
        EventHandler,
        "list_team",
        lambda self, event_id: [
            {"ID_FISCAL": 7, "NO_FISCAL": "Daniel"},
            {"ID_FISCAL": FISCAL_ID, "NO_FISCAL": "Eric"},
        ],
    )
    for method, rows in {
        "list_types": TYPES,
        "list_statuses": STATUSES,
        "list_profiles": PROFILES,
        "list_application_types": APPLICATION_TYPES,
    }.items():
        monkeypatch.setattr(IssueHandler, method, lambda self, rows=rows: rows)
    monkeypatch.setattr(
        IssueHandler, "list_municipalities", lambda self, event_id: MUNICIPALITIES
    )
    monkeypatch.setattr(IssueHandler, "get_municipality", lambda self, code: None)
    monkeypatch.setattr(
        IssueHandler, "get_entity_by_document", lambda self, profile, document: None
    )
    events = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
    client = sign_in("fiscal", {5: False}, events, FISCAL_ID)
    client.post("/contexto", data={"event_id": 5}, follow_redirects=False)
    return client


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> list:
    """Substitui a gravação do IssueHandler e guarda os incidentes recebidos."""
    records: list = []
    monkeypatch.setattr(
        IssueHandler,
        "insert_issue",
        lambda self, issue, author_id: records.append(issue) or 7,
    )
    return records


@pytest.fixture
def attachment_dir(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Usa uma pasta temporária como pasta de anexos."""
    monkeypatch.setattr("src.infra.file_store.ATTACHMENTS_DIR", tmp_path)
    return tmp_path


def test_form_shows_options_and_required_fields(client: TestClient) -> None:
    """O formulário traz as listas do banco, os obrigatórios e o fiscal da sessão."""
    page = HtmlPage(client.get(FORM_URL).text)

    assert FORM_URL in page.forms and "Salvar incidente" in page.buttons
    assert {
        "notes",
        "municipality_ibge_code",
        "location",
        "latitude",
        "longitude",
        "type_code",
        "status_code",
    } <= page.required
    # Entidade e emissões de RF são opcionais: o painel da entidade abre recolhido.
    assert not {"entity_name", "entity_profile_code"} & page.required
    assert "Entidade não identificada" in page.text
    assert page.options["municipality_ibge_code"]["3303302"] == "Niterói/RJ"
    assert page.options["type_code"]["ERB_FAKE"] == "ERB Fake"
    assert page.options["status_code"]["PENDENTE"] == "Pendente"
    assert page.fields["fiscal_ids"] == [str(FISCAL_ID)]


def test_form_reports_database_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Se o banco falhar, a página avisa em vez de mostrar o formulário."""
    monkeypatch.setattr(
        IssueHandler, "list_types", Mock(side_effect=OperationalError("fora do ar"))
    )
    page = client.get(FORM_URL).text

    assert "Não foi possível carregar o formulário" in page
    assert FORM_URL not in HtmlPage(page).forms


# --- Gravação ---


def test_save_issue(client: TestClient, saved: list, attachment_dir) -> None:
    """Só com os obrigatórios e um anexo, o incidente é gravado."""
    response = client.post(
        FORM_URL, data=VALID_FORM, files=[PDF], follow_redirects=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == "incidente"
    (issue,) = saved
    assert (issue.event_id, issue.type_code, issue.status_code) == (
        5,
        "BSR",
        "PENDENTE",
    )
    assert issue.municipality_ibge_code == 3304557
    assert (issue.entity, issue.responsibles, issue.frequencies) == (None, (), ())
    # Seis casas, como em NUMERIC(9, 6).
    assert issue.latitude == Decimal("-22.912167")
    assert issue.notes == "Bloqueador ligado perto do palco"
    assert issue.fiscais == (IssueFiscal(42),)
    (attachment,) = issue.attachments
    assert attachment.file_name == "laudo.pdf"
    assert (attachment_dir / attachment.file_reference).is_file()
    assert "Incidente cadastrado" in client.get(FORM_URL).text


def test_save_issue_with_entity_and_frequency(client: TestClient, saved: list) -> None:
    """Informadas, a entidade com o responsável e a emissão de RF vão no incidente."""
    form = {
        **VALID_FORM,
        "entity_profile_code": "PJ",
        "entity_name": "Rádio Teste Ltda",
        "entity_document_code": "11.222.333/0001-81",
        "responsible_ids": [""],
        "responsible_names": ["João da Silva"],
        "responsible_document_codes": ["529.982.247-25"],
        "responsible_is_foreign": ["0"],
        "responsible_phone_codes": [""],
        "responsible_emails": [""],
        "frequencies_mhz": ["433.92"],
        "bandwidths_khz": ["12,5"],
        "application_type_ids": ["1"],
    }
    response = client.post(FORM_URL, data=form, follow_redirects=False)

    assert response.status_code == 303
    (issue,) = saved
    assert issue.entity == Entity("PJ", "Rádio Teste Ltda", "11222333000181")
    assert issue.responsibles == (PERSON,)
    assert issue.frequencies == ISSUE.frequencies


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"notes": "  "}, "Descreva o incidente."),
        ({"municipality_ibge_code": "1100015"}, "Escolha o município do incidente."),
        ({"location": " "}, "Informe o local ou a referência do incidente."),
        ({"location": "L" * 201}, "com até 200 caracteres."),
        ({"latitude": ""}, "Informe coordenadas válidas."),
        ({"longitude": "181"}, "Informe coordenadas válidas."),
        ({"fiscal_ids": []}, "Informe ao menos um fiscal envolvido."),
        ({"fiscal_ids": ["99"]}, "Só fiscais da equipe do evento podem participar."),
        ({"type_code": "OUTRO"}, "Escolha o tipo de incidente."),
        ({"status_code": ""}, "Escolha a situação do incidente."),
        (
            {"responsible_names": ["João"], "responsible_ids": [""]},
            "Informe a entidade dos responsáveis",
        ),
        (
            {
                "frequencies_mhz": ["433.92"],
                "bandwidths_khz": ["0"],
                "application_type_ids": ["1"],
            },
            "Informe a largura de banda em kHz",
        ),
    ],
)
def test_save_rejects_invalid_data(
    client: TestClient, saved: list, changes: dict, message: str
) -> None:
    """Cada regra recusa o incidente, reapresenta os dados e não grava nada."""
    form = {**VALID_FORM, **changes}
    response = client.post(FORM_URL, data=form)

    page = HtmlPage(response.text)
    assert response.status_code == 400
    assert message in page.text
    assert page.fields["location"] == [form["location"]]
    assert saved == []


def test_database_failure_discards_files(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, attachment_dir
) -> None:
    """Se o banco recusar o incidente, os arquivos do envio não ficam na pasta."""
    monkeypatch.setattr(
        IssueHandler,
        "insert_issue",
        Mock(side_effect=OperationalError("detalhe interno")),
    )
    response = client.post(FORM_URL, data=VALID_FORM, files=[PDF])

    assert response.status_code == 503
    assert "Não foi possível gravar o incidente" in response.text
    assert "detalhe interno" not in response.text
    # A tela pede de novo o arquivo que o navegador não devolve.
    assert "O arquivo escolhido não foi gravado" in response.text
    assert [path for path in attachment_dir.rglob("*") if path.is_file()] == []
