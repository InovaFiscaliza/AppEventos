"""Testes do cadastro e da consulta de incidente."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

from src.infra.file_store import FileStore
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
QUERY_URL = "/consulta/incidente"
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


def test_update_replaces_children_and_keeps_attachments(
    db: dict[str, Mock], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A edição troca frequências e fiscais, e só apaga os anexos marcados."""
    delete = Mock()
    monkeypatch.setattr(IssueHandler, "_delete_batch", delete)
    monkeypatch.setattr(IssueHandler, "_update_row", Mock(return_value=1))

    assert IssueHandler().update_issue(replace(ISSUE, id=7), (4,))

    assert [call.args for call in delete.call_args_list] == [
        ("TB_FREQ_EMITIDA", {"ID_INCIDENTE": 7}),
        ("TB_INCIDENTE_FISCAL", {"ID_INCIDENTE": 7}),
        ("TB_INCIDENTE_ANEXO", {"ID_INCIDENTE": 7, "ID_INCIDENTE_ANEXO__in": [4]}),
    ]
    tables = [call.args[0] for call in db["_insert_batch"].call_args_list]
    assert set(tables) == {
        "TB_FREQ_EMITIDA",
        "TB_INCIDENTE_FISCAL",
        "TB_INCIDENTE_ANEXO",
    }
    # O ticket nasce com o cadastro; a edição não abre outro.
    db["open_ticket"].assert_not_called()


def test_list_keeps_issues_without_entity(monkeypatch: pytest.MonkeyPatch) -> None:
    """A lista traz o nome da entidade e mantém os incidentes sem entidade."""
    rows = {
        "TB_INCIDENTE": [
            {"ID_INCIDENTE": 8, "ID_ENTIDADE": 3},
            {"ID_INCIDENTE": 7, "ID_ENTIDADE": None},
        ],
        "TB_ENTIDADE": [{"ID_ENTIDADE": 3, "NO_ENTIDADE": "Rádio Teste Ltda"}],
    }
    monkeypatch.setattr(IssueHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(
        IssueHandler, "_select_batch", lambda _, table, *a, **k: rows[table]
    )

    issues = IssueHandler().list_issues(5)

    assert [(row["ID_INCIDENTE"], row["NO_ENTIDADE"]) for row in issues] == [
        (8, "Rádio Teste Ltda"),
        (7, None),
    ]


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
        "location",
        "latitude",
        "longitude",
        "type_code",
        "status_code",
    } <= page.required
    # Entidade e emissões de RF são opcionais: o painel da entidade abre recolhido.
    assert not {"entity_name", "entity_profile_code"} & page.required
    assert "Entidade não identificada" in page.text
    assert page.fields["municipality_ibge_code"] == [""]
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


# --- Consulta ---


STORED_ISSUE = {
    "ID_INCIDENTE": 7,
    "ID_EVENTO": 5,
    "CO_TIPO_INCIDENTE": "BSR",
    "CO_SITUACAO": "PENDENTE",
    "CO_MUNICIPIO_IBGE": 3304557,
    "DE_LOCAL": "Portão 3",
    "VR_LATITUDE": Decimal("-22.912167"),
    "VR_LONGITUDE": Decimal("-43.230182"),
    "ID_ENTIDADE": None,
    "TX_OBSERVACAO": "Bloqueador <perto do palco>",
    "DH_CRIACAO": datetime(2026, 6, 1, 17, 30, tzinfo=UTC),
    "FREQUENCIAS": [
        {
            "VR_FREQUENCIA_MHZ": Decimal("433.920000"),
            "VR_BW_KHZ": Decimal("12.500"),
            "ID_TIPO_APLICACAO": 1,
        }
    ],
    "FISCAIS": [42],
}


@pytest.fixture
def stored(client: TestClient, monkeypatch: pytest.MonkeyPatch, attachment_dir) -> list:
    """Simula um incidente com um PDF no evento 5 e registra as atualizações."""
    updates: list = []
    attachment = {
        "ID_INCIDENTE_ANEXO": 4,
        "NO_ARQUIVO": "laudo.pdf",
        "DE_TIPO_CONTEUDO": "application/pdf",
        "QT_TAMANHO_BYTES": 14,
        "TX_REFERENCIA_ARQUIVO": FileStore().save(
            "incidente/2026/06", b"%PDF-1.7 laudo", ".pdf"
        ),
        "DH_CRIACAO": datetime(2026, 6, 1, 17, 30, tzinfo=UTC),
    }
    issue = {**STORED_ISSUE, "ANEXOS": [attachment]}
    other_event = {**issue, "ID_INCIDENTE": 6, "ID_EVENTO": 6}
    listed = [
        {**issue, "NO_ENTIDADE": None},
        {
            **issue,
            "ID_INCIDENTE": 8,
            "CO_TIPO_INCIDENTE": "ERB_FAKE",
            "CO_SITUACAO": "RELATADA",
            "NO_ENTIDADE": "Rádio Teste Ltda",
        },
    ]
    for name, method in {
        "list_issues": lambda self, event_id: listed,
        "get_issue": lambda self, issue_id: {7: issue, 6: other_event}.get(issue_id),
        "list_attachments": lambda self, issue_id: [attachment],
        "get_attachment": lambda self, issue_id, attachment_id: {
            (7, 4): {**attachment, "ID_EVENTO": 5},
            (6, 4): {**attachment, "ID_EVENTO": 6},
        }.get((issue_id, attachment_id)),
        "update_issue": lambda self, issue, removed=(): (
            updates.append((issue, removed)) or True
        ),
    }.items():
        monkeypatch.setattr(IssueHandler, name, method)
    return updates


def test_query_lists_issues_of_work_event(client: TestClient, stored: list) -> None:
    """A lista mostra os incidentes no horário de Brasília, com ou sem entidade."""
    page = HtmlPage(client.get(QUERY_URL).text)

    assert {f"{QUERY_URL}/7", f"{QUERY_URL}/8"} <= page.links
    assert "Bloqueador de sinal" in page.text and "ERB Fake" in page.text
    assert "Entidade não identificada" in page.text
    assert "Rádio Teste Ltda" in page.text
    assert "Portão 3 · Rio de Janeiro/RJ" in page.text
    assert "Pendente" in page.text and "Relatada" in page.text
    assert "01/06/2026 14:30" in page.text


def test_outsider_reads_but_does_not_edit(
    client: TestClient, sign_in, stored: list
) -> None:
    """Quem não é da equipe abre a lista e o detalhe, sempre em leitura."""
    events = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
    outsider = sign_in("fiscal", {}, events, FISCAL_ID)
    outsider.post("/contexto", data={"event_id": 5}, follow_redirects=False)

    assert f"{QUERY_URL}/7" in HtmlPage(outsider.get(QUERY_URL).text).links
    page = HtmlPage(outsider.get(f"{QUERY_URL}/7?edit=1").text)
    assert "Somente leitura" in page.text
    assert {"location", "notes"} & set(page.disabled_fields)
    assert "Salvar alterações" not in page.buttons
    assert "Editar incidente" not in page.link_targets


def test_query_detail_is_read_only_then_editable(
    client: TestClient, stored: list
) -> None:
    """O detalhe abre em leitura com os valores gravados; ?edit=1 libera os campos."""
    url = f"{QUERY_URL}/7"
    page = HtmlPage(client.get(url).text)

    assert {"location", "notes", "type_code"} <= set(page.disabled_fields)
    assert page.link_targets["Editar incidente"] == f"{url}?edit=1"
    assert page.fields["notes"] == ["Bloqueador <perto do palco>"]
    assert page.fields["latitude"] == ["-22.912167"]
    assert page.fields["municipality_ibge_code"] == ["3304557"]
    assert page.fields["frequencies_mhz"] == ["433.92"]
    assert page.fields["bandwidths_khz"] == ["12.5"]
    assert page.fields["fiscal_ids"] == ["42"]
    assert "01/06/2026 14:30" in client.get(url).text
    assert f"{url}/anexos/4" in page.links and "laudo.pdf" in page.text
    assert "Salvar incidente" not in page.buttons

    page = HtmlPage(client.get(f"{url}?edit=1").text)
    assert "location" not in page.disabled_fields
    assert "Salvar alterações" in page.buttons and url in page.forms


def test_query_saves_changes(client: TestClient, stored: list, attachment_dir) -> None:
    """Salvar valida como no cadastro, troca os anexos e volta à leitura."""
    url = f"{QUERY_URL}/7"
    form = {
        **VALID_FORM,
        "status_code": "RELATADA",
        "removed_attachment_ids": ["4"],
    }

    error = client.post(url, data={**form, "location": ""})
    assert error.status_code == 400 and "Informe o local" in error.text
    assert stored == []

    response = client.post(url, data=form, files=[PDF], follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "7")
    ((issue, removed),) = stored
    assert (issue.id, issue.status_code, removed) == (7, "RELATADA", (4,))
    # Na pasta fica só o arquivo novo; o do anexo excluído é apagado.
    files = [path for path in attachment_dir.rglob("*") if path.is_file()]
    assert files == [attachment_dir / issue.attachments[0].file_reference]
    assert "Incidente atualizado" in client.get(url).text


def test_query_attachment_opens_in_the_browser(
    client: TestClient, stored: list
) -> None:
    """O PDF abre com o nome enviado; PDF não tem miniatura."""
    url = f"{QUERY_URL}/7/anexos/4"
    response = client.get(url)

    assert response.content == b"%PDF-1.7 laudo"
    assert response.headers["content-disposition"].startswith("inline")
    assert client.get(f"{url}/miniatura").status_code == 404


def test_query_hides_issues_of_other_events(client: TestClient, stored: list) -> None:
    """Um incidente de outro evento, ou inexistente, não é aberto nem alterado."""
    for issue_id in (6, 99):
        url = f"{QUERY_URL}/{issue_id}"
        assert client.get(url).status_code == 404
        assert client.get(f"{url}/anexos/4").status_code == 404
        assert client.post(url, data=VALID_FORM).status_code == 404
    assert stored == []


@pytest.mark.parametrize(
    ("route", "path"),
    [
        ("query_issue_detail", QUERY_URL),
        ("query_suspicious_emission_detail", "/consulta/emissao-suspeita"),
    ],
)
def test_changing_event_goes_back_to_the_list(
    client: TestClient, route: str, path: str
) -> None:
    """Ao trocar de evento num registro, o usuário vai à lista do novo evento."""
    response = client.post(
        "/contexto", data={"event_id": 5, "next_route": route}, follow_redirects=False
    )

    assert response.headers["location"] == f"http://testserver{path}"
