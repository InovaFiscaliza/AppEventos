"""Testes do que o teste de etiquetagem, a emissão e o incidente têm em comum."""

from contextlib import nullcontext
from dataclasses import dataclass
from decimal import Decimal
from unittest.mock import Mock

import pytest
from doubles import (
    EMISSION_FORM,
    ENTITY_FORM,
    EVENT,
    FISCAL_ID,
    FREQUENCY_FORM,
    ISSUE_FORM,
    NO_RESPONSIBLES,
    TAGGING_FORM,
    FakeRecords,
    files_in,
    stub,
)
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

from src.modules.common.models import (
    Ticket,
    TicketEmission,
    TicketFiscal,
    TicketIssue,
)
from src.modules.common.record_handler import RecordHandler
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.events.event_handler import EventHandler
from src.modules.issues.issue_handler import IssueHandler
from src.modules.tagging.tagging_handler import TaggingHandler


@dataclass(frozen=True)
class Case:
    """Um dos três registros: rotas, formulário aceito e textos próprios."""

    handler: type[RecordHandler]
    path: str
    route: str
    form: dict
    noun: str
    article: str
    ticket: dict

    @property
    def form_url(self) -> str:
        """Endereço do cadastro."""
        return f"/cadastro/{self.path}"

    @property
    def query_url(self) -> str:
        """Endereço da lista de consulta."""
        return f"/consulta/{self.path}"


CASES = [
    Case(
        TaggingHandler,
        "teste-e-etiquetagem",
        "query_tagging_detail",
        {
            **TAGGING_FORM,
            "entity_id": "3",
            "equipment_quantity": "1",
            "label_codes": ["00009"],
        },
        "teste",
        "o",
        {},
    ),
    Case(
        EmissionHandler,
        "emissao-suspeita",
        "query_suspicious_emission_detail",
        EMISSION_FORM,
        "emissão",
        "a",
        {"emissions": (TicketEmission(7),)},
    ),
    Case(
        IssueHandler,
        "incidente",
        "query_issue_detail",
        {**ISSUE_FORM, **FREQUENCY_FORM},
        "incidente",
        "o",
        {"issues": (TicketIssue(7),)},
    ),
]
PDF = ("attachments", ("laudo.pdf", b"%PDF-1.7 laudo", "application/pdf"))


@pytest.fixture(params=CASES, ids=lambda case: case.path)
def case(request: pytest.FixtureRequest) -> Case:
    """Repete o teste em cada tipo de registro."""
    return request.param


@pytest.fixture
def tables(monkeypatch: pytest.MonkeyPatch, case: Case) -> dict[str, Mock]:
    """Substitui só as operações de banco: a gravação do handler é a real."""
    mocks = {
        "_insert_row": Mock(return_value={case.handler.record.ID_COLUMN: 7}),
        "_update_row": Mock(return_value=1),
        "_insert_batch": Mock(),
        "_delete_batch": Mock(),
        "save_entity": Mock(return_value=3),
        "link_responsibles": Mock(),
    }
    if case.ticket:
        mocks["open_ticket"] = Mock()
    stub(monkeypatch, case.handler, _unit_of_work=lambda _: nullcontext(), **mocks)
    return mocks


# --- Gravação ---


def test_save_writes_children_entity_and_ticket(
    team_client: TestClient, case: Case, tables: dict[str, Mock]
) -> None:
    """As filhas levam o ID do registro, e o ticket nasce em nome de quem cadastra."""
    team_client.post(case.form_url, data={**case.form, **ENTITY_FORM}, files=[PDF])

    parent = case.handler.record.ID_COLUMN
    table, columns = tables["_insert_row"].call_args.args
    assert table == case.handler.record.TABLE
    assert (columns["ID_EVENTO"], columns["ID_ENTIDADE"]) == (5, 3)
    batches = dict(call.args for call in tables["_insert_batch"].call_args_list)
    assert batches[case.handler.fiscal.TABLE] == [{parent: 7, "ID_FISCAL": FISCAL_ID}]
    assert batches[case.handler.attachment.TABLE][0][parent] == 7
    (frequency,) = batches["TB_FREQ_EMITIDA"]
    # O banco exige um só pai por frequência, do mesmo evento.
    parents = {item.handler.record.ID_COLUMN for item in CASES} & set(frequency)
    assert (parents, frequency[parent], frequency["ID_EVENTO"]) == ({parent}, 7, 5)
    tables["link_responsibles"].assert_called_once()
    # A situação não é escolhida: o registro tratado por ticket nasce pendente.
    assert columns.get("CO_SITUACAO") == ("PENDENTE" if case.ticket else None)
    if case.ticket:
        ticket = Ticket(5, fiscais=(TicketFiscal(FISCAL_ID),), **case.ticket)
        tables["open_ticket"].assert_called_once_with(ticket, FISCAL_ID, automatic=True)


def test_update_replaces_children_and_keeps_attachments(
    team_client: TestClient,
    records: FakeRecords,
    case: Case,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A edição troca as filhas, e só apaga os anexos marcados."""
    team_client.post(f"{case.query_url}/7", data=case.form)
    ((record, _),) = records.updated
    monkeypatch.undo()
    delete = Mock()
    stub(
        monkeypatch,
        case.handler,
        _unit_of_work=lambda _: nullcontext(),
        _update_row=1,
        _insert_batch=0,
        _delete_batch=delete,
        save_entity=3,
        link_responsibles=None,
    )

    assert case.handler().update_record(record, (4,))

    deleted = dict(call.args for call in delete.call_args_list)
    parent = {case.handler.record.ID_COLUMN: 7}
    attachment = case.handler.attachment
    assert deleted == {
        "TB_FREQ_EMITIDA": parent,
        case.handler.fiscal.TABLE: parent,
        **dict.fromkeys(case.handler.child_tables, parent),
        attachment.TABLE: {**parent, f"{attachment.ID_COLUMN}__in": [4]},
    }


# --- Cadastro ---


def test_save_shows_notice(
    team_client: TestClient, records: FakeRecords, case: Case, attachment_dir
) -> None:
    """O cadastro guarda o anexo na pasta e volta ao formulário com o aviso."""
    response = team_client.post(
        case.form_url, data=case.form, files=[PDF], follow_redirects=False
    )

    assert response.status_code == 303
    (record,) = records.inserted
    assert record.event_id == 5
    (attachment,) = record.attachments
    assert files_in(attachment_dir) == [attachment_dir / attachment.file_reference]
    page = HtmlPage(team_client.get(case.form_url).text)
    assert f"{case.noun.capitalize()} cadastrad{case.article}" in page.text
    # O fiscal da sessão já vem incluído no próximo registro.
    assert page.fields["fiscal_ids"] == [str(FISCAL_ID)]


def test_database_failure_discards_files(
    team_client: TestClient, case: Case, monkeypatch: pytest.MonkeyPatch, attachment_dir
) -> None:
    """Se o banco recusar, os arquivos do envio são apagados e pedidos de novo."""
    failure = OperationalError("detalhe interno")
    stub(monkeypatch, case.handler, insert_record=failure)
    response = team_client.post(case.form_url, data=case.form, files=[PDF])

    assert response.status_code == 503
    assert f"Não foi possível gravar {case.article} {case.noun}" in response.text
    assert "detalhe interno" not in response.text
    assert "O arquivo escolhido não foi gravado" in response.text
    assert files_in(attachment_dir) == []


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"fiscal_ids": []}, "Informe ao menos um fiscal envolvido."),
        ({"fiscal_ids": ["7", "99"]}, "Só fiscais da equipe do evento"),
        ({"location": " "}, "Informe o local ou a referência da emissão."),
        ({"location": "L" * 201}, "com até 200 caracteres."),
        ({"latitude": "91"}, "Informe coordenadas válidas."),
        ({"longitude": "abc"}, "Informe coordenadas válidas."),
        ({"municipality_ibge_code": "1100015"}, "Escolha o município da emissão."),
        ({"municipality_ibge_code": ""}, "Escolha o município da emissão."),
        ({"bandwidths_khz": []}, "chegaram incompletas"),
        ({"bandwidths_khz": ["0"]}, "largura de banda em kHz, maior que zero"),
        ({"bandwidths_khz": ["abc"]}, "largura de banda em kHz, maior que zero"),
        ({"frequencies_mhz": ["0"]}, "frequência em MHz, maior que zero"),
        ({"application_type_ids": ["99"]}, "Escolha o tipo de aplicação"),
        (
            {**NO_RESPONSIBLES, "responsible_names": ["João"], "responsible_ids": [""]},
            "Informe a entidade dos responsáveis",
        ),
    ],
)
def test_save_rejects_invalid_common_fields(
    team_client: TestClient, records: FakeRecords, changes: dict, message: str
) -> None:
    """As regras comuns recusam o registro, sem perder o digitado nem gravar."""
    form = {**EMISSION_FORM, **changes}
    response = team_client.post("/cadastro/emissao-suspeita", data=form)

    page = HtmlPage(response.text)
    assert response.status_code == 400
    assert message in page.text
    assert page.fields["location"] == [form["location"]]
    assert records.inserted == []


@pytest.mark.parametrize("path", ["emissao-suspeita", "incidente"])
@pytest.mark.parametrize(
    ("latitude", "longitude", "centers"),
    [
        (Decimal("-22.912167"), Decimal("-43.230182"), ["-22.912167,-43.230182"]),
        (None, None, []),
    ],
    ids=["com-local", "sem-local"],
)
def test_map_opens_at_event_place(
    monkeypatch: pytest.MonkeyPatch,
    team_client: TestClient,
    path: str,
    latitude: Decimal | None,
    longitude: Decimal | None,
    centers: list[str],
) -> None:
    """O mapa recebe o local do evento; sem ele, só a UF."""
    event = {
        **EVENT,
        "SG_UF": "RJ",
        "VR_LATITUDE": latitude,
        "VR_LONGITUDE": longitude,
    }
    stub(monkeypatch, EventHandler, get_event=event)

    page = HtmlPage(team_client.get(f"/cadastro/{path}").text)

    assert page.data_values("data-mapa-centro") == centers
    assert page.data_values("data-mapa-uf") == ["RJ"]


# --- Consulta ---


def test_outsider_reads_but_does_not_edit(
    team_client: TestClient, sign_in, records: FakeRecords, case: Case
) -> None:
    """Quem não é da equipe abre a lista e o detalhe, sempre em leitura."""
    outsider = sign_in("fiscal", {}, [EVENT], FISCAL_ID)
    outsider.post("/contexto", data={"event_id": 5}, follow_redirects=False)

    assert f"{case.query_url}/7" in HtmlPage(outsider.get(case.query_url).text).links
    page = HtmlPage(outsider.get(f"{case.query_url}/7?edit=1").text)
    assert "Somente leitura" in page.text
    assert "location" in page.disabled_fields
    assert "Salvar alterações" not in page.buttons
    assert f"Editar {case.noun}" not in page.link_targets


def test_detail_is_read_only_then_editable(
    team_client: TestClient, records: FakeRecords, case: Case
) -> None:
    """O detalhe abre em leitura com o que está gravado; ?edit=1 libera os campos."""
    url = f"{case.query_url}/7"
    page = HtmlPage(team_client.get(url).text)

    assert {"location", "notes"} <= set(page.disabled_fields)
    assert page.link_targets[f"Editar {case.noun}"] == f"{url}?edit=1"
    assert page.fields["frequencies_mhz"] == ["433.92"]
    assert page.fields["bandwidths_khz"] == ["12.5"]
    assert page.fields["application_type_ids"] == ["1"]
    assert page.fields["fiscal_ids"] == ["42"]

    page = HtmlPage(team_client.get(f"{url}?edit=1").text)
    assert "location" not in page.disabled_fields
    assert "Salvar alterações" in page.buttons and url in page.forms


def test_changes_are_saved_by_the_same_rules(
    team_client: TestClient, records: FakeRecords, case: Case
) -> None:
    """Salvar valida como no cadastro e volta ao registro em leitura."""
    url = f"{case.query_url}/7"

    error = team_client.post(url, data={**case.form, "location": ""})
    assert error.status_code == 400 and "Informe o local" in error.text
    assert records.updated == []

    response = team_client.post(url, data=case.form, follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "7")
    ((record, removed),) = records.updated
    assert (record.id, removed) == (7, ())
    page = team_client.get(url).text
    assert f"{case.noun.capitalize()} atualizad{case.article}" in page


def test_records_of_other_events_are_hidden(
    team_client: TestClient, records: FakeRecords, case: Case
) -> None:
    """Um registro de outro evento, ou inexistente, não é aberto nem alterado."""
    for record_id in (6, 99):
        url = f"{case.query_url}/{record_id}"
        assert team_client.get(url).status_code == 404
        assert team_client.get(f"{url}/anexos/4").status_code == 404
        assert team_client.post(url, data=case.form).status_code == 404
    assert records.updated == []
