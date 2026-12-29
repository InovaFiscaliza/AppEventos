"""Testes da emissão suspeita."""

import re
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from PIL import Image
from psycopg import OperationalError

from src.infra.file_store import FileStore
from src.modules.common.models import (
    EmittedFrequency,
    Entity,
    Responsible,
    Ticket,
    TicketEmission,
    TicketFiscal,
)
from src.modules.emissions.emission_attachments import EmissionAttachments
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.models import Emission, EmissionFiscal
from src.modules.events.event_handler import EventHandler
from src.modules.utes.ute_handler import UteHandler

# Emissão do evento 5 sem entidade, com uma frequência e um fiscal.
EMISSION = Emission(
    event_id=5,
    emitted_at=datetime(2027, 6, 1, 14, 30),
    municipality_ibge_code=3304557,
    location="Portão 3",
    latitude=Decimal("-22.912167"),
    longitude=Decimal("-43.230182"),
    identification_code="RUIDO",
    is_interferer=True,
    status_code="PENDENTE",
    frequencies=(EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),),
    fiscais=(EmissionFiscal(42),),
)
PERSON = Responsible("João da Silva", "52998224725")


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui a transação, as gravações e a entidade; devolve os mocks."""
    mocks = {
        "_insert_row": Mock(return_value={"ID_EMISSAO_SUSPEITA": 7}),
        "open_ticket": Mock(),
        "_insert_batch": Mock(),
        "save_entity": Mock(return_value=3),
        "link_responsibles": Mock(),
    }
    monkeypatch.setattr(EmissionHandler, "_unit_of_work", lambda _: nullcontext())
    for name, mock in mocks.items():
        monkeypatch.setattr(EmissionHandler, name, mock)
    return mocks


def batch_rows(db: dict[str, Mock], table: str) -> list[dict]:
    """Linhas enviadas a _insert_batch para a tabela."""
    return [
        args[1] for args, _ in db["_insert_batch"].call_args_list if args[0] == table
    ]


# --- Handler ---


def test_insert_without_entity_leaves_it_empty(db: dict[str, Mock]) -> None:
    """Sem entidade, nada se grava nela e as filhas levam o ID da emissão."""
    assert EmissionHandler().insert_emission(EMISSION, 42) == (7, None)

    table, columns = db["_insert_row"].call_args.args
    assert table == "TB_EMISSAO_SUSPEITA"
    assert (columns["ID_ENTIDADE"], columns["ID_EVENTO"]) == (None, 5)
    db["save_entity"].assert_not_called()
    db["link_responsibles"].assert_not_called()
    (frequency,) = batch_rows(db, "TB_FREQ_EMITIDA")[0]
    assert (frequency["ID_EMISSAO_SUSPEITA"], frequency["ID_EVENTO"]) == (7, 5)
    assert "ID_TESTE_ETIQUETAGEM" not in frequency
    assert batch_rows(db, "TB_EMISSAO_SUSPEITA_FISCAL") == [
        [{"ID_EMISSAO_SUSPEITA": 7, "ID_FISCAL": 42}]
    ]


def test_insert_with_entity_links_responsibles(db: dict[str, Mock]) -> None:
    """Com entidade, ela é gravada e os responsáveis são vinculados no evento."""
    emission = replace(
        EMISSION,
        entity=Entity("PJ", "Rádio Teste Ltda", "11222333000181"),
        responsibles=(PERSON,),
    )

    assert EmissionHandler().insert_emission(emission, 42) == (7, 3)

    assert db["_insert_row"].call_args.args[1]["ID_ENTIDADE"] == 3
    db["link_responsibles"].assert_called_once_with(5, 3, (PERSON,))


def test_insert_opens_ticket_for_the_emission(db: dict[str, Mock]) -> None:
    """A emissão nova abre um ticket com os fiscais dela, em nome de quem cadastra."""
    EmissionHandler().insert_emission(EMISSION, 9)

    db["open_ticket"].assert_called_once_with(
        Ticket(5, fiscais=(TicketFiscal(42),), emissions=(TicketEmission(7),)),
        9,
        automatic=True,
    )


def test_list_keeps_emissions_without_entity(monkeypatch: pytest.MonkeyPatch) -> None:
    """A lista traz o nome da entidade e mantém as emissões sem entidade."""
    rows = {
        "TB_EMISSAO_SUSPEITA": [
            {"ID_EMISSAO_SUSPEITA": 8, "ID_ENTIDADE": 3},
            {"ID_EMISSAO_SUSPEITA": 7, "ID_ENTIDADE": None},
        ],
        "TB_ENTIDADE": [{"ID_ENTIDADE": 3, "NO_ENTIDADE": "Rádio Teste Ltda"}],
    }
    monkeypatch.setattr(EmissionHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(
        EmissionHandler, "_select_batch", lambda _, table, *a, **k: rows[table]
    )

    emissions = EmissionHandler().list_emissions(5)

    assert [(row["ID_EMISSAO_SUSPEITA"], row["NO_ENTIDADE"]) for row in emissions] == [
        (8, "Rádio Teste Ltda"),
        (7, None),
    ]


def test_municipalities_come_from_the_event_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Os municípios oferecidos são os da UF gravada no evento (SG_UF)."""
    select = Mock(return_value=[])
    monkeypatch.setattr(EmissionHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(
        EmissionHandler, "_select_row", lambda _, table, *a, **k: {"SG_UF": "RJ"}
    )
    monkeypatch.setattr(EmissionHandler, "_select_batch", select)

    EmissionHandler().list_municipalities(5)

    assert select.call_args.args[:2] == ("TB_MUNICIPIO", {"SG_UF": "RJ"})


# --- Formulário ---

FISCAL_ID = 42
FORM_URL = "/cadastro/emissao-suspeita"
QUERY_URL = "/consulta/emissao-suspeita"
# Linhas devolvidas por cada método list_* do EmissionHandler.
OPTIONS = {
    "list_profiles": [
        {"CO_PERFIL": "PJ", "DE_PERFIL": "Pessoa Jurídica"},
        {"CO_PERFIL": "PF", "DE_PERFIL": "Pessoa Física"},
    ],
    "list_application_types": [
        {
            "ID_TIPO_APLICACAO": 1,
            "DE_TIPO_APLICACAO": "SLP / UHF",
            "VR_FREQ_INICIAL_MHZ": Decimal("360.000"),
            "VR_FREQ_FINAL_MHZ": Decimal("470.000"),
        }
    ],
    "list_identifications": [
        {"CO_IDENTIFICACAO": "RUIDO", "DE_IDENTIFICACAO": "Ruído"},
        {
            "CO_IDENTIFICACAO": "NAO_IDENTIFICADO",
            "DE_IDENTIFICACAO": "Não identificado",
        },
    ],
    "list_statuses": [
        {"CO_SITUACAO": "PENDENTE", "DE_SITUACAO": "Pendente"},
        {"CO_SITUACAO": "RELATADA", "DE_SITUACAO": "Relatada"},
    ],
}
MUNICIPALITIES = [
    {"CO_MUNICIPIO_IBGE": 3303302, "NO_MUNICIPIO": "Niterói", "SG_UF": "RJ"},
    {"CO_MUNICIPIO_IBGE": 3304557, "NO_MUNICIPIO": "Rio de Janeiro", "SG_UF": "RJ"},
]

UTE = {
    "ID_UTE": 9,
    "NO_ENTIDADE": "Vtx Digital",
    "NU_ATO": 665,
    "DT_ATO": date(2026, 1, 17),
    "DT_INICIO": date(2026, 6, 1),
    "DT_FIM": date(2026, 6, 1),
    "ESTACOES": [
        {
            "NU_ESTACAO": 1,
            "DE_LOCAL": "Palco",
            "CO_MUNICIPIO_IBGE": 3303302,
            "MUNICIPIO": "Niterói/RJ",
            "FREQUENCIAS": [
                {"VR_FREQUENCIA_MHZ": Decimal("433.925"), "VR_BW_KHZ": Decimal("12.5")}
            ],
        }
    ],
}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, sign_in) -> TestClient:
    """Cliente de um fiscal da equipe do evento 5, sem evento selecionado."""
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
    for method, rows in OPTIONS.items():
        monkeypatch.setattr(EmissionHandler, method, lambda self, rows=rows: rows)
    monkeypatch.setattr(
        EmissionHandler, "list_municipalities", lambda self, event_id: MUNICIPALITIES
    )
    monkeypatch.setattr(
        EmissionHandler, "list_responsibles", lambda self, event_id, entity_id: []
    )
    monkeypatch.setattr(EmissionHandler, "get_entity", lambda self, entity_id: None)
    # Fora da UF do evento, só Belo Horizonte está cadastrado.
    monkeypatch.setattr(
        EmissionHandler,
        "get_municipality",
        lambda self, code: (
            {"CO_MUNICIPIO_IBGE": code, "NO_MUNICIPIO": "Belo Horizonte", "SG_UF": "MG"}
            if code == 3106200
            else None
        ),
    )
    monkeypatch.setattr(
        EmissionHandler, "get_entity_by_document", lambda self, profile, document: None
    )
    # Uma UTE do evento, para a escolha e a comparação com a emissão.
    monkeypatch.setattr(UteHandler, "list_utes", lambda *_: [UTE])
    events = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
    return sign_in("fiscal", {5: False}, events, FISCAL_ID)


def select_event(client: TestClient) -> None:
    """Escolhe o evento 5 como evento de trabalho."""
    client.post("/contexto", data={"event_id": 5}, follow_redirects=False)


def test_form_needs_work_event(client: TestClient) -> None:
    """Sem evento de trabalho, a página pede a escolha e não mostra o formulário."""
    page = client.get(FORM_URL).text

    assert "Em qual evento você vai registrar?" in page
    assert FORM_URL not in HtmlPage(page).forms


def test_form_shows_options_and_optional_entity(client: TestClient) -> None:
    """O formulário traz as listas do banco; entidade, descrição e UTE são opcionais."""
    select_event(client)
    html = client.get(FORM_URL).text
    page = HtmlPage(html)

    assert FORM_URL in page.forms and "Salvar emissão" in page.buttons
    assert {
        "emitted_at",
        "location",
        "latitude",
        "longitude",
        "identification_code",
        "is_interferer",
        "status_code",
    } <= page.required
    optional = {"notes", "entity_profile_code", "entity_name", "ute_id"}
    assert not optional & page.required
    # Sem entidade, o painel fica recolhido até o fiscal querer identificá-la.
    assert "Entidade não identificada" in page.text
    assert "Quem é a entidade?" not in page.text
    assert "entity_name" in page.hidden_fields
    assert page.fields["municipality_ibge_code"] == [""]
    assert page.options["identification_code"]["RUIDO"] == "Ruído"
    assert page.options["status_code"]["PENDENTE"] == "Pendente"
    assert page.options["is_interferer"] == {"": "Selecione...", "1": "Sim", "0": "Não"}
    # A data da emissão começa com a abertura da página, que vai em opened_at.
    assert page.fields["emitted_at"][0] == page.fields["opened_at"][0][:16]
    # O fiscal da sessão já vem incluído.
    assert page.fields["fiscal_ids"] == [str(FISCAL_ID)]
    # O seletor de ponto compartilhado preenche latitude e longitude e, sem
    # ponto, abre na UF do evento.
    assert 'data-mapa-latitude="emissao-latitude"' in html
    assert 'data-mapa-uf="RJ"' in html
    # O JS comum vem antes do que consulta o município pelo ponto.
    assert any(src.endswith("/js/map-picker-3.js") for src in page.scripts)
    assert html.index("/js/record-form-6.js") < html.index("/js/municipality-3.js")
    assert 'data-registro="a emissão"' in html


def test_form_reports_database_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Se o banco falhar, a página avisa em vez de mostrar o formulário."""

    def fail(self):
        raise OperationalError("fora do ar")

    monkeypatch.setattr(EmissionHandler, "list_statuses", fail)
    select_event(client)
    page = client.get(FORM_URL).text

    assert "Não foi possível carregar o formulário" in page
    assert FORM_URL not in HtmlPage(page).forms


# --- Gravação ---

# Emissão clandestina: sem entidade nem responsáveis.
VALID_FORM = {
    "emitted_at": "2026-06-01T14:30",
    "municipality_ibge_code": "3304557",
    "location": "Portão 3",
    "latitude": "-22.9121674",
    "longitude": "-43.230182",
    "fiscal_ids": ["42"],
    "identification_code": "RUIDO",
    "is_interferer": "1",
    "ute_id": "",
    "status_code": "PENDENTE",
    "notes": "  ",
    "entity_profile_code": "PJ",
    "frequencies_mhz": ["433.92"],
    "bandwidths_khz": ["12,5"],
    "application_type_ids": ["1"],
}


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> list:
    """Substitui a gravação do EmissionHandler e guarda as emissões recebidas."""
    records: list = []

    def insert(self, emission, author_id):
        records.append(emission)
        return 7, None if emission.entity is None else 3

    monkeypatch.setattr(EmissionHandler, "insert_emission", insert)
    return records


def test_save_emission_without_entity(client: TestClient, saved: list) -> None:
    """Uma emissão sem entidade é gravada, com os valores convertidos."""
    select_event(client)
    response = client.post(FORM_URL, data=VALID_FORM, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "emissao-suspeita"
    (emission,) = saved
    assert emission.entity is None and emission.responsibles == ()
    assert emission.event_id == 5 and emission.municipality_ibge_code == 3304557
    # A hora digitada é a de Brasília.
    assert emission.emitted_at == datetime(
        2026, 6, 1, 14, 30, tzinfo=ZoneInfo("America/Sao_Paulo")
    )
    # Seis casas, como em NUMERIC(9, 6).
    assert emission.latitude == Decimal("-22.912167")
    assert emission.is_interferer is True
    assert (emission.ute_id, emission.notes) == (None, None)
    assert emission.frequencies == (
        EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),
    )
    assert emission.fiscais == (EmissionFiscal(42),)
    page = client.get(FORM_URL).text
    assert "Emissão cadastrada" in page


def test_save_accepts_point_in_other_state(client: TestClient, saved: list) -> None:
    """Perto da divisa, o município identificado pelo ponto pode ser de outra UF."""
    select_event(client)
    form = {**VALID_FORM, "municipality_ibge_code": "3106200"}
    response = client.post(FORM_URL, data=form, follow_redirects=False)

    assert response.status_code == 303
    assert saved[0].municipality_ibge_code == 3106200

    # Com erro, o município de outra UF continua escolhido na lista.
    page = HtmlPage(client.post(FORM_URL, data={**form, "location": ""}).text)
    assert page.fields["emissao-municipio"] == ["Belo Horizonte/MG"]
    assert page.fields["municipality_ibge_code"] == ["3106200"]


def test_save_emission_with_entity_and_responsible(
    client: TestClient, saved: list
) -> None:
    """Informada a entidade, ela segue as regras comuns com os responsáveis."""
    select_event(client)
    form = {
        **VALID_FORM,
        "entity_name": "Rádio Teste Ltda",
        "entity_document_code": "11.222.333/0001-81",
        "responsible_ids": [""],
        "responsible_names": ["João da Silva"],
        "responsible_document_codes": ["529.982.247-25"],
        "responsible_is_foreign": ["0"],
        "responsible_phone_codes": [""],
        "responsible_emails": [""],
    }
    response = client.post(FORM_URL, data=form, follow_redirects=False)

    assert response.status_code == 303
    (emission,) = saved
    assert emission.entity.name == "Rádio Teste Ltda"
    assert [person.name for person in emission.responsibles] == ["João da Silva"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"emitted_at": ""}, "Informe a data e a hora da emissão."),
        ({"emitted_at": "ontem"}, "Informe uma data e hora válidas."),
        ({"emitted_at": "2099-01-01T10:00"}, "não podem estar no futuro"),
        ({"municipality_ibge_code": "1100015"}, "Escolha o município da emissão."),
        ({"municipality_ibge_code": ""}, "Escolha o município da emissão."),
        ({"location": " "}, "Informe o local ou a referência da emissão."),
        ({"latitude": "91"}, "Informe coordenadas válidas."),
        ({"longitude": "abc"}, "Informe coordenadas válidas."),
        ({"fiscal_ids": []}, "Informe ao menos um fiscal envolvido."),
        ({"fiscal_ids": ["99"]}, "Só fiscais da equipe do evento podem participar."),
        ({"identification_code": "OUTRO"}, "Escolha a identificação da emissão."),
        ({"is_interferer": ""}, "Informe se a emissão é interferente."),
        ({"ute_id": "10"}, "A UTE escolhida não vale neste evento"),
        ({"status_code": ""}, "Escolha a situação da emissão."),
        (
            {"responsible_names": ["João"], "responsible_ids": [""]},
            "Informe a entidade dos responsáveis",
        ),
        (
            {"frequencies_mhz": [], "bandwidths_khz": [], "application_type_ids": []},
            "Informe ao menos uma frequência da emissão.",
        ),
        ({"bandwidths_khz": ["0"]}, "Informe a largura de banda em kHz"),
    ],
)
def test_save_rejects_invalid_data(
    client: TestClient, saved: list, changes: dict, message: str
) -> None:
    """Cada regra recusa a emissão, reapresenta os dados e não grava nada."""
    select_event(client)
    response = client.post(FORM_URL, data={**VALID_FORM, **changes})

    assert response.status_code == 400
    assert message in HtmlPage(response.text).text
    assert saved == []
    # A frequência digitada volta na tabela, para não ser perdida.
    if changes.get("frequencies_mhz") != []:
        assert HtmlPage(response.text).fields["frequencies_mhz"] == ["433.92"]


def test_save_needs_work_event(client: TestClient, saved: list) -> None:
    """Sem evento de trabalho, nada é gravado."""
    response = client.post(FORM_URL, data=VALID_FORM)

    assert response.status_code == 403
    assert saved == []


# --- Consulta ---

STORED_EMISSION = {
    "ID_EMISSAO_SUSPEITA": 7,
    "ID_EVENTO": 5,
    "ID_ENTIDADE": None,
    "DH_EMISSAO": datetime(2026, 6, 1, 17, 30, tzinfo=UTC),
    "CO_MUNICIPIO_IBGE": 3304557,
    "DE_LOCAL_REGIAO": "Portão 3",
    "VR_LATITUDE": Decimal("-22.912167"),
    "VR_LONGITUDE": Decimal("-43.230182"),
    "CO_IDENTIFICACAO": "RUIDO",
    "IC_INTERFERENTE": 1,
    "ID_UTE": 9,
    "CO_SITUACAO": "PENDENTE",
    "TX_OBSERVACAO": "Sinal forte <perto do palco>",
    "DH_CRIACAO": datetime(2026, 6, 1, 18, 0, tzinfo=UTC),
    "ENTIDADE": None,
    "RESPONSAVEIS": [],
    "FREQUENCIAS": [
        {
            "VR_FREQUENCIA_MHZ": Decimal("433.920000"),
            "VR_BW_KHZ": Decimal("12.500"),
            "ID_TIPO_APLICACAO": 1,
        }
    ],
    "FISCAIS": [42],
    "ANEXOS": [],
}


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch, saved: list) -> list:
    """Simula uma emissão gravada no evento 5 e registra as atualizações."""
    updates: list = []
    monkeypatch.setattr(
        EmissionHandler,
        "get_emission",
        lambda self, emission_id: STORED_EMISSION if emission_id == 7 else None,
    )
    monkeypatch.setattr(
        EmissionHandler,
        "list_emissions",
        lambda self, event_id: [
            {**STORED_EMISSION, "NO_ENTIDADE": None},
            {
                **STORED_EMISSION,
                "ID_EMISSAO_SUSPEITA": 8,
                "ID_ENTIDADE": 3,
                "NO_ENTIDADE": "Rádio Teste Ltda",
                "CO_SITUACAO": "RELATADA",
            },
        ],
    )
    monkeypatch.setattr(
        EmissionHandler,
        "update_emission",
        lambda self, emission, removed=(): updates.append((emission, removed)) or True,
    )
    monkeypatch.setattr(
        EmissionHandler, "list_attachments", lambda self, emission_id: []
    )
    return updates


def test_query_lists_emissions_of_work_event(client: TestClient, stored: list) -> None:
    """A lista mostra as emissões no horário de Brasília, com ou sem entidade."""
    select_event(client)
    shown = HtmlPage(client.get(QUERY_URL).text)

    assert f"{QUERY_URL}/7" in shown.links and f"{QUERY_URL}/8" in shown.links
    assert "Entidade não identificada" in shown.text
    assert "Rádio Teste Ltda" in shown.text
    assert "Ruído · Interferente" in shown.text
    assert "Portão 3 · Rio de Janeiro/RJ" in shown.text
    assert "Pendente" in shown.text and "Relatada" in shown.text
    assert "01/06/2026 14:30" in shown.text


def test_detail_shows_authorizations_that_touch_the_emission(
    client: TestClient, stored: list
) -> None:
    """Na leitura, a emissão mostra as UTEs da frequência dela e o que diverge."""
    select_event(client)
    page = HtmlPage(client.get(f"{QUERY_URL}/7").text)

    assert "Vtx Digital" in page.text and "433,925" in page.text
    # O dia da emissão, no horário de Brasília, é o único autorizado.
    assert "Fora do período" not in page.text
    assert "Outro município" in page.text
    assert page.link_targets["Ato 665/2026"] == "/consulta/ute/9"
    assert "(indicada)" in page.text and "não autoriza" not in page.text


def test_detail_does_not_open_without_the_utes(
    monkeypatch: pytest.MonkeyPatch, client: TestClient, stored: list
) -> None:
    """Sem as UTEs o formulário não abre: a indicada sumiria ao salvar."""
    monkeypatch.setattr(UteHandler, "list_utes", Mock(side_effect=OperationalError()))
    select_event(client)
    response = client.get(f"{QUERY_URL}/7")

    assert response.status_code == 200
    page = HtmlPage(response.text)
    assert "Não foi possível carregar a emissão" in page.text
    assert "ute_id" not in page.fields


def test_query_needs_work_event(client: TestClient, stored: list) -> None:
    """Sem evento de trabalho, a consulta pede a escolha do evento."""
    page = client.get(QUERY_URL).text

    assert f"{QUERY_URL}/7" not in HtmlPage(page).links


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
    assert "Editar emissão" not in page.link_targets


def test_query_detail_is_read_only_then_editable(
    client: TestClient, stored: list
) -> None:
    """O detalhe abre em leitura com os valores gravados; ?edit=1 libera os campos."""
    select_event(client)
    url = f"{QUERY_URL}/7"
    page = HtmlPage(client.get(url).text)

    assert "location" in page.disabled_fields
    assert page.link_targets["Editar emissão"] == f"{url}?edit=1"
    assert page.fields["emitted_at"] == ["2026-06-01T14:30"]
    assert page.fields["latitude"] == ["-22.912167"]
    assert page.fields["notes"] == ["Sinal forte <perto do palco>"]
    assert page.fields["frequencies_mhz"] == ["433.92"]
    assert page.fields["bandwidths_khz"] == ["12.5"]
    assert page.fields["entity_id"] == [""]

    page = HtmlPage(client.get(f"{url}?edit=1").text)
    assert "location" not in page.disabled_fields
    assert "Salvar alterações" in page.buttons and url in page.forms


def test_query_saves_changes(client: TestClient, stored: list) -> None:
    """Salvar valida pelas mesmas regras do cadastro e volta à emissão em leitura."""
    select_event(client)
    url = f"{QUERY_URL}/7"
    form = {**VALID_FORM, "status_code": "RELATADA"}
    response = client.post(url, data=form, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "7"
    emission, removed = stored[0]
    assert (emission.id, emission.status_code, removed) == (7, "RELATADA", ())

    error = client.post(url, data={**form, "location": ""})
    assert error.status_code == 400 and "Informe o local" in error.text


def test_query_hides_emissions_of_other_events(
    client: TestClient, stored: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uma emissão de outro evento, ou inexistente, não é aberta nem alterada."""
    select_event(client)

    assert client.get(f"{QUERY_URL}/6").status_code == 404
    other = {**STORED_EMISSION, "ID_EVENTO": 6}
    monkeypatch.setattr(
        EmissionHandler, "get_emission", lambda self, emission_id: other
    )
    assert client.get(f"{QUERY_URL}/7").status_code == 404
    assert client.post(f"{QUERY_URL}/7", data=VALID_FORM).status_code == 404
    assert stored == []


# --- Miniaturas dos anexos ---


def image_bytes(size: tuple[int, int], fmt: str, mode: str = "RGB") -> bytes:
    """Imagem de teste, de uma cor só, no formato pedido."""
    buffer = BytesIO()
    Image.new(mode, size, (200, 30, 30, 0) if mode == "RGBA" else "red").save(
        buffer, fmt
    )
    return buffer.getvalue()


@pytest.fixture
def attachment_dir(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Usa uma pasta temporária como pasta de anexos."""
    monkeypatch.setattr("src.infra.file_store.ATTACHMENTS_DIR", tmp_path)
    return tmp_path


def test_thumbnail_is_small_jpeg_made_once(
    attachment_dir, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A foto vira um JPEG de até 160 px, gerado na primeira vez e reaproveitado."""
    reference = FileStore().save(
        "emissao-suspeita/2026/12", image_bytes((1200, 600), "JPEG"), ".jpg"
    )
    files = EmissionAttachments()

    path = files.find_thumbnail(reference)

    assert path is not None and path.name.endswith(".miniatura.jpg")
    with Image.open(path) as thumbnail:
        assert (thumbnail.format, thumbnail.size) == ("JPEG", (160, 80))
    monkeypatch.setattr(
        EmissionAttachments,
        "_make_thumbnail",
        Mock(side_effect=AssertionError("não deveria gerar de novo")),
    )
    assert files.find_thumbnail(reference) == path


def test_thumbnail_of_transparent_png_has_white_background(attachment_dir) -> None:
    """A transparência do PNG vira fundo branco, não preto."""
    content = image_bytes((40, 40), "PNG", mode="RGBA")
    reference = FileStore().save("emissao-suspeita/2026/12", content, ".png")

    path = EmissionAttachments().find_thumbnail(reference)

    with Image.open(path) as thumbnail:
        assert thumbnail.convert("RGB").getpixel((20, 20)) == (255, 255, 255)


@pytest.mark.parametrize(
    ("content", "suffix"),
    [
        (b"%PDF-1.7 documento", ".pdf"),
        # Cabeçalho de JPEG com o resto corrompido.
        (b"\xff\xd8\xff\xe0" + b"lixo" * 50, ".jpg"),
    ],
    ids=["pdf", "jpeg-corrompido"],
)
def test_thumbnail_missing_for_documents_and_unreadable_images(
    attachment_dir, content: bytes, suffix: str
) -> None:
    """Documentos não têm miniatura; uma imagem ilegível também não, sem erro."""
    reference = FileStore().save("emissao-suspeita/2026/12", content, suffix)

    assert EmissionAttachments().find_thumbnail(reference) is None
    assert (
        EmissionAttachments().find_thumbnail("emissao-suspeita/nao-existe.jpg") is None
    )


def test_discard_removes_thumbnail_too(attachment_dir) -> None:
    """Excluir o anexo apaga também a miniatura gerada."""
    reference = FileStore().save(
        "emissao-suspeita/2026/12", image_bytes((50, 50), "WEBP"), ".webp"
    )
    files = EmissionAttachments()
    assert files.find_thumbnail(reference) is not None

    files.discard([reference])

    assert [path for path in attachment_dir.rglob("*") if path.is_file()] == []


@pytest.fixture
def with_attachments(
    monkeypatch: pytest.MonkeyPatch, stored: list, attachment_dir
) -> list:
    """Dá à emissão 7 uma foto e um PDF gravados, com os arquivos na pasta."""
    store = FileStore()
    folder = "emissao-suspeita/2026/06"
    rows = [
        {
            "ID_EMISSAO_SUSPEITA_ANEXO": number,
            "NO_ARQUIVO": name,
            "DE_TIPO_CONTEUDO": content_type,
            "QT_TAMANHO_BYTES": len(content),
            "TX_REFERENCIA_ARQUIVO": store.save(folder, content, suffix),
            "DH_CRIACAO": datetime(2026, 6, 1, 18, 5, tzinfo=UTC),
        }
        for number, name, content_type, content, suffix in (
            (1, "espectro.jpg", "image/jpeg", image_bytes((800, 800), "JPEG"), ".jpg"),
            (2, "relatorio.pdf", "application/pdf", b"%PDF-1.7 relatorio", ".pdf"),
        )
    ]
    monkeypatch.setattr(
        EmissionHandler,
        "get_emission",
        lambda self, emission_id: (
            {**STORED_EMISSION, "ANEXOS": rows} if emission_id == 7 else None
        ),
    )
    monkeypatch.setattr(
        EmissionHandler,
        "get_attachment",
        lambda self, emission_id, attachment_id: next(
            (
                {**row, "ID_EVENTO": 5}
                for row in rows
                if emission_id == 7
                and row["ID_EMISSAO_SUSPEITA_ANEXO"] == attachment_id
            ),
            None,
        ),
    )
    return rows


def test_detail_shows_thumbnails_of_attachments(
    client: TestClient, with_attachments: list
) -> None:
    """A foto aparece em miniatura; o PDF, com a extensão no lugar dela."""
    select_event(client)
    url = f"{QUERY_URL}/7"
    html = client.get(url).text
    page = HtmlPage(html)

    # Só a foto tem miniatura gerada pelo servidor.
    thumbnails = re.findall(r'<img src="[^"]*(/anexos/\d+/miniatura)"', html)
    assert thumbnails == ["/anexos/1/miniatura"]
    assert re.search(r'class="anexo-miniatura"[^>]*>PDF</a>', html)
    assert f"{url}/anexos/2" in page.links
    assert "espectro.jpg" in page.text and "relatorio.pdf" in page.text


def test_thumbnail_route_serves_only_images_of_the_event(
    client: TestClient, with_attachments: list
) -> None:
    """A rota entrega a miniatura JPEG da foto, guardável pelo navegador."""
    select_event(client)
    url = f"{QUERY_URL}/7/anexos"

    response = client.get(f"{url}/1/miniatura")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "private, max-age=604800"
    with Image.open(BytesIO(response.content)) as thumbnail:
        assert thumbnail.size == (160, 160)
    # O arquivo original continua saindo pela rota do anexo.
    assert client.get(f"{url}/1").headers["content-type"] == "image/jpeg"
    # PDF não tem miniatura; anexo de outra emissão não é entregue.
    assert client.get(f"{url}/2/miniatura").status_code == 404
    assert client.get(f"{QUERY_URL}/6/anexos/1/miniatura").status_code == 404
