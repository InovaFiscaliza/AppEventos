"""Testes do formulário de teste e etiquetagem."""

import re
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urljoin

import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError

from src.main import app
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.models import (
    Entity,
    TaggingFiscal,
    TaggingFrequency,
    TaggingLabel,
)
from src.modules.tagging.tagging_handler import TaggingHandler

FISCAL_ID = 42
# Linhas devolvidas por cada método list_* do TaggingHandler.
OPTIONS = {
    "list_profiles": [
        {"CO_PERFIL": "PJ", "DE_PERFIL": "Pessoa Jurídica"},
        {"CO_PERFIL": "PF", "DE_PERFIL": "Pessoa Física"},
    ],
    "list_licenses": [{"CO_LICENCA": "OUTORGADO", "DE_LICENCA": "Outorgado"}],
    "list_permissions": [
        {"CO_PERMISSAO": "TODOS", "DE_PERMISSAO": "Permitido em todos"}
    ],
    "list_equipment_types": [
        {"CO_TIPO_EQUIPAMENTO": "RADIO", "DE_TIPO_EQUIPAMENTO": "Rádio <portátil>"}
    ],
    "list_application_types": [
        {
            "ID_TIPO_APLICACAO": 1,
            "DE_TIPO_APLICACAO": "SLP / UHF",
            "VR_FREQ_INICIAL_MHZ": Decimal("360.000"),
            "VR_FREQ_FINAL_MHZ": Decimal("470.000"),
        },
        {
            "ID_TIPO_APLICACAO": 2,
            "DE_TIPO_APLICACAO": "Radiação Restrita",
            "VR_FREQ_INICIAL_MHZ": None,
            "VR_FREQ_FINAL_MHZ": None,
        },
    ],
    "list_bandwidths": [{"ID_BW": 3, "VR_BW_KHZ": 25}],
}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Cliente de um fiscal da equipe do evento 5, sem evento selecionado.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui o acesso ao banco.

    Returns:
        TestClient: Cliente HTTP identificado.
    """
    monkeypatch.setattr(FiscalHandler, "sync_fiscal", lambda self, profile: FISCAL_ID)
    access = EventPermissions(
        {"fiscal": "Fiscal"},
        "fiscal",
        {5: False},
        [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}],
    )
    monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)
    monkeypatch.setattr(
        EventHandler,
        "get_event",
        lambda self, event_id: {
            "ID_EVENTO": event_id,
            "MUNICIPIO": "Salvador (BA)",
            "VR_LATITUDE": Decimal("-12.974612"),
            "VR_LONGITUDE": Decimal("-38.510239"),
        },
    )
    for method, rows in OPTIONS.items():
        monkeypatch.setattr(TaggingHandler, method, lambda self, rows=rows: rows)
    monkeypatch.setattr(
        TaggingHandler,
        "list_team",
        lambda self, event_id: [
            {"ID_FISCAL": 7, "NO_FISCAL": "Daniel"},
            {"ID_FISCAL": FISCAL_ID, "NO_FISCAL": "Eric"},
        ],
    )
    identity = {"X-User-Name": "Eric", "X-User-Email": "eric@example.test"}
    return TestClient(app, headers=identity)


def select_event(client: TestClient) -> None:
    """Escolhe o evento 5 como evento de trabalho."""
    client.post("/contexto", data={"event_id": 5}, follow_redirects=False)


def test_form_needs_work_event(client: TestClient) -> None:
    """Sem evento de trabalho, a página pede a escolha e não mostra o formulário."""
    page = client.get("/cadastro/teste-e-etiquetagem").text

    assert "Em qual evento você vai registrar?" in page
    assert 'id="formulario-teste"' not in page


def test_form_shows_event_place_and_options(client: TestClient) -> None:
    """O formulário traz o local do evento, a equipe e as listas do banco."""
    select_event(client)
    page = client.get("/cadastro/teste-e-etiquetagem").text

    assert 'id="formulario-teste"' in page
    assert 'value="Salvador (BA)"' in page
    assert 'value="-12.974612"' in page
    assert 'name="location"' in page
    assert (
        'value="PJ"' in page and 'value="OUTORGADO"' in page and 'value="TODOS"' in page
    )
    # O texto do banco é escapado no HTML.
    assert '<option value="Rádio &lt;portátil&gt;">' in page
    # O tipo de aplicação mostra a faixa só quando a tem.
    assert '<option value="1">SLP / UHF (360-470 MHz)</option>' in page
    assert '<option value="2">Radiação Restrita</option>' in page
    assert '<option value="3">25</option>' in page
    assert "js/tagging.js" in page


def test_form_checks_current_fiscal(client: TestClient) -> None:
    """Quem cadastra já vem incluído; a equipe inteira alimenta a busca."""
    select_event(client)
    page = " ".join(client.get("/cadastro/teste-e-etiquetagem").text.split())

    assert f'<input type="hidden" name="fiscal_ids" value="{FISCAL_ID}">' in page
    assert 'name="fiscal_ids" value="7"' not in page
    assert '<option value="Daniel" data-id="7"></option>' in page
    assert 'data-id="42"' not in page


def test_form_reports_database_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uma falha no banco mostra um aviso em vez do formulário."""

    def fail(self):
        raise OperationalError("indisponível")

    monkeypatch.setattr(TaggingHandler, "list_licenses", fail)
    select_event(client)
    page = client.get("/cadastro/teste-e-etiquetagem").text

    assert "Não foi possível carregar o formulário" in page
    assert 'id="formulario-teste"' not in page


# --- Gravação ---

VALID_FORM = {
    "location": "Cabine 01",
    "fiscal_ids": ["42"],
    "entity_profile": "PJ",
    "entity_name": "Rádio Teste Ltda",
    "entity_document": "11.222.333/0001-81",
    "equipment_type": "Rádio portátil",
    "quantity": "2",
    "type_approved": "1",
    "license": "OUTORGADO",
    "permission": "TODOS",
    "labels": ["E1", "E1", "E2"],
    "frequencies": ["433.925"],
    "bandwidth_ids": ["3"],
    "application_type_ids": ["1"],
}


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> list:
    """Substitui a gravação e a leitura de entidades do TaggingHandler.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui o acesso ao banco.

    Returns:
        list: Registros recebidos por insert_test.
    """
    records: list = []

    def insert(self, record):
        records.append(record)
        return 99, record.entity_id or 55

    monkeypatch.setattr(TaggingHandler, "insert_test", insert)
    monkeypatch.setattr(
        TaggingHandler, "get_entity_by_document", lambda self, document: None
    )
    monkeypatch.setattr(
        TaggingHandler,
        "get_entity",
        lambda self, entity_id: (
            {
                "ID_ENTIDADE": 3,
                "CO_PERFIL": "PJ",
                "NO_ENTIDADE": "Globo",
                "CO_CPF_CNPJ": None,
                "NO_RESPONSAVEL_CONTATO": None,
                "CO_TELEFONE": None,
                "ED_EMAIL": None,
            }
            if entity_id == 3
            else None
        ),
    )
    return records


def test_save_builds_record_and_keeps_entity(client: TestClient, saved: list) -> None:
    """Grava o teste normalizado e volta ao formulário com a mesma entidade."""
    select_event(client)
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=VALID_FORM, follow_redirects=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == "teste-e-etiquetagem?entity_id=55"
    record = saved[0]
    assert record.test.event_id == 5
    assert record.fiscais == (TaggingFiscal(42),)
    assert record.entity == Entity(
        profile="PJ", name="Rádio Teste Ltda", document="11222333000181"
    )
    assert record.labels == (TaggingLabel("E1"), TaggingLabel("E2"))
    assert record.frequencies == (TaggingFrequency(Decimal("433.925"), 3, 1),)
    assert (record.test.quantity, record.test.type_approved) == (2, 1)

    # O redirecionamento é relativo ao endereço do POST.
    page = client.get(
        urljoin("/cadastro/teste-e-etiquetagem", response.headers["location"])
    ).text
    assert "Teste cadastrado" in page


def test_save_reuses_chosen_entity(client: TestClient, saved: list) -> None:
    """Com entidade escolhida na busca, os campos de entidade nova são ignorados."""
    select_event(client)
    form = {**VALID_FORM, "entity_id": "3", "entity_name": ""}
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False
    )

    assert response.headers["location"] == "teste-e-etiquetagem?entity_id=3"
    assert saved[0].entity_id == 3 and saved[0].entity is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"entity_document": "11.222.333/0001-82"}, "O CNPJ informado é inválido"),
        (
            {"entity_profile": "PF", "entity_document": "111.111.111-11"},
            "O CPF informado é inválido",
        ),
        ({"fiscal_ids": ["7", "99"]}, "Só fiscais da equipe"),
        ({"fiscal_ids": []}, "ao menos um fiscal"),
        ({"license": "INVENTADA"}, "Escolha a licença"),
        ({"bandwidth_ids": []}, "chegaram incompletas"),
        ({"bandwidth_ids": ["99"]}, "Escolha a largura de banda"),
        ({"application_type_ids": ["99"]}, "Escolha o tipo de aplicação"),
        ({"frequencies": ["0"]}, "frequência maior que zero"),
        ({"entity_id": "8"}, "não existe mais"),
        (
            {"quantity": "3"},
            "Informe 3 etiquetas, uma por equipamento. Foram informadas 2.",
        ),
        ({"labels": []}, "Foram informadas 0"),
    ],
)
def test_save_rejects_invalid_data(
    client: TestClient, saved: list, change: dict, message: str
) -> None:
    """Dados inválidos voltam ao formulário, com os valores preenchidos e sem gravar."""
    select_event(client)
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data={**VALID_FORM, **change}
    )

    assert response.status_code == 400
    assert message in response.text
    assert 'value="Cabine 01"' in response.text
    assert saved == []


def test_save_blocks_repeated_document(
    client: TestClient, saved: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uma entidade nova não repete o CNPJ de outra: o usuário deve escolhê-la."""
    monkeypatch.setattr(
        TaggingHandler,
        "get_entity_by_document",
        lambda self, document: {"NO_ENTIDADE": "Globo"},
    )
    select_event(client)
    response = client.post("/cadastro/teste-e-etiquetagem", data=VALID_FORM)

    assert response.status_code == 400
    assert "já pertence à entidade Globo" in response.text


def test_save_needs_work_event(client: TestClient, saved: list) -> None:
    """Sem evento de trabalho permitido, nada é gravado."""
    response = client.post("/cadastro/teste-e-etiquetagem", data=VALID_FORM)

    assert response.status_code == 403
    assert saved == []


def test_lookup_entities(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A busca devolve as entidades em JSON e ignora termos curtos."""
    found = [
        {
            "ID_ENTIDADE": 3,
            "CO_PERFIL": "PJ",
            "NO_ENTIDADE": "Globo",
            "CO_CPF_CNPJ": "1",
            "NO_RESPONSAVEL_CONTATO": None,
            "CO_TELEFONE": None,
            "ED_EMAIL": None,
        }
    ]
    monkeypatch.setattr(TaggingHandler, "find_entities", lambda self, term: found)

    assert client.get("/cadastro/teste-e-etiquetagem/entidades?q=g").json() == []
    result = client.get("/cadastro/teste-e-etiquetagem/entidades?q=glo").json()
    assert result == [
        {
            "id": 3,
            "profile": "PJ",
            "name": "Globo",
            "document": "1",
            "contact": "",
            "phone": "",
            "email": "",
        }
    ]


def test_form_shows_opening_time_and_chosen_entity(
    client: TestClient, saved: list
) -> None:
    """O formulário mostra DH_CRIACAO e, com entity_id, a entidade bloqueada."""
    select_event(client)
    page = client.get("/cadastro/teste-e-etiquetagem?entity_id=3").text

    assert 'name="opened_at" value="20' in page
    assert re.search(
        r'id="teste-data-hora"[^>]*value="\d\d/\d\d/\d{4} \d\d:\d\d"', page
    )
    assert 'name="entity_id" value="3"' in page
    assert re.search(r'id="entidade-nome"[^>]*disabled', page)


def test_make_code() -> None:
    """O código da dimensão vem da descrição, sem acentos e no limite da coluna."""
    assert (
        TaggingHandler.make_code("Rádio portátil VHF/UHF", 20) == "RADIO_PORTATIL_VHF_U"
    )
    assert TaggingHandler.make_code("!!!", 20) == "ITEM"


# --- Consulta ---

STORED_TEST = {
    "ID_TESTE_ETIQUETAGEM": 99,
    "ID_EVENTO": 5,
    "ID_ENTIDADE": 3,
    "CO_LICENCA": "OUTORGADO",
    "CO_TIPO_EQUIPAMENTO": "RADIO",
    "CO_PERMISSAO": "TODOS",
    "DE_LOCAL": "Cabine 01",
    "IC_EQUIPAMENTO_HOMOLOGADO": 1,
    "QT_EQUIPAMENTO": 1,
    "TX_OBSERVACAO": None,
    "DH_CRIACAO": datetime(2026, 6, 20, 22, 30, tzinfo=UTC),
    "DE_TIPO_EQUIPAMENTO": "Rádio <portátil>",
    "ETIQUETAS": ["E1"],
    "FISCAIS": [42],
    "FREQUENCIAS": [
        {
            "VR_FREQUENCIA_MHZ": Decimal("433.925"),
            "ID_BW": 3,
            "ID_TIPO_APLICACAO": 1,
        }
    ],
}


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch, saved: list) -> list:
    """Simula um teste gravado no evento 5 e registra as atualizações.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui o acesso ao banco.
        saved (list): Fixture que já substitui a leitura de entidades.

    Returns:
        list: Pares (test_id, registro) recebidos por update_test.
    """
    updates: list = []
    monkeypatch.setattr(
        TaggingHandler,
        "get_test",
        lambda self, test_id: STORED_TEST if test_id == 99 else None,
    )
    monkeypatch.setattr(
        TaggingHandler,
        "list_tests",
        lambda self, event_id: [{**STORED_TEST, "NO_ENTIDADE": "Globo"}],
    )
    monkeypatch.setattr(
        TaggingHandler,
        "update_test",
        lambda self, test_id, record: updates.append((test_id, record)) or True,
    )
    return updates


def test_query_menu_blocks_records_without_event(client: TestClient) -> None:
    """Sem evento selecionado, só a consulta de eventos fica disponível."""
    menu = " ".join(client.get("/consulta").text.split())

    assert 'href="http://testserver/consulta/evento"' in menu
    assert 'href="http://testserver/consulta/teste-e-etiquetagem"' not in menu
    assert menu.count("modulo-opcao-bloqueada") == 3


def test_registration_menu_blocks_records_without_event(client: TestClient) -> None:
    """Sem evento selecionado, só o cadastro de evento fica disponível."""
    menu = " ".join(client.get("/cadastro").text.split())

    assert 'href="http://testserver/cadastro/evento"' in menu
    assert 'href="http://testserver/cadastro/teste-e-etiquetagem"' not in menu
    assert 'href="http://testserver/cadastro/incidente"' not in menu
    assert 'href="http://testserver/cadastro/emissao-suspeita"' not in menu
    assert menu.count("modulo-opcao-bloqueada") == 3


def test_query_lists_tests_of_work_event(client: TestClient, stored: list) -> None:
    """A lista mostra os testes do evento de trabalho no horário de Brasília."""
    select_event(client)
    page = client.get("/consulta/teste-e-etiquetagem").text

    assert "Consultando o evento" in page
    assert 'href="http://testserver/consulta/teste-e-etiquetagem/99"' in page
    assert "Globo" in page and "Rádio &lt;portátil&gt; × 1" in page
    assert "20/06/2026 19:30" in page


def test_query_detail_is_read_only_then_editable(
    client: TestClient, stored: list
) -> None:
    """O detalhe abre em leitura; ?edit=1 libera os campos e o salvar."""
    select_event(client)
    page = client.get("/consulta/teste-e-etiquetagem/99").text
    assert "form-somente-leitura" in page
    assert 'class="consulta-icone consulta-editar"' in page
    assert 'value="Cabine 01"' in page
    # A emissão gravada mostra os textos da largura e do tipo e envia os IDs.
    assert '<td>25<input type="hidden" name="bandwidth_ids" value="3"></td>' in page
    assert (
        "<td>SLP / UHF (360-470 MHz)"
        '<input type="hidden" name="application_type_ids" value="1"></td>'
    ) in page

    page = client.get("/consulta/teste-e-etiquetagem/99?edit=1").text
    assert "form-somente-leitura" not in page
    assert 'form="formulario-teste" class="consulta-icone consulta-salvar"' in page
    assert 'action="http://testserver/consulta/teste-e-etiquetagem/99"' in page


def test_query_saves_changes(client: TestClient, stored: list) -> None:
    """Salvar valida pelas mesmas regras do cadastro e volta ao teste em leitura."""
    select_event(client)
    form = {**VALID_FORM, "entity_id": "3", "quantity": "1", "labels": ["E9"]}
    response = client.post(
        "/consulta/teste-e-etiquetagem/99", data=form, follow_redirects=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == "99"
    test_id, record = stored[0]
    assert test_id == 99 and record.labels == (TaggingLabel("E9"),)

    error = client.post("/consulta/teste-e-etiquetagem/99", data={**form, "labels": []})
    assert error.status_code == 400 and "uma por equipamento" in error.text


def test_query_hides_tests_of_other_events(client: TestClient, stored: list) -> None:
    """Um teste de outro evento, ou inexistente, não é aberto."""
    select_event(client)

    assert client.get("/consulta/teste-e-etiquetagem/98").status_code == 404
    other = {**STORED_TEST, "ID_EVENTO": 6}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(TaggingHandler, "get_test", lambda self, test_id: other)
        assert client.get("/consulta/teste-e-etiquetagem/99").status_code == 404


def test_switching_event_on_detail_returns_to_list(client: TestClient) -> None:
    """Trocar o evento no detalhe de um teste volta à lista do novo evento."""
    response = client.post(
        "/contexto",
        data={"event_id": 5, "next_route": "query_tagging_detail"},
        follow_redirects=False,
    )

    assert (
        response.headers["location"] == "http://testserver/consulta/teste-e-etiquetagem"
    )


def test_work_event_failure_is_reported(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Se os eventos de trabalho não puderem ser lidos, a página avisa."""
    select_event(client)

    def fail(*_):
        raise OperationalError("indisponível")

    monkeypatch.setattr(EventAccess, "fetch", fail)
    page = client.get("/cadastro/teste-e-etiquetagem").text

    assert "Não foi possível consultar seus eventos" in page
    assert 'id="formulario-teste"' not in page


def test_page_reads_permissions_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cabeçalho e evento de trabalho compartilham a mesma leitura de permissões."""
    select_event(client)
    calls: list = []
    access = EventPermissions(
        {"fiscal": "Fiscal"},
        "fiscal",
        {5: False},
        [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}],
    )
    monkeypatch.setattr(
        EventAccess, "fetch", lambda *args: calls.append(args) or access
    )
    page = client.get("/cadastro/teste-e-etiquetagem").text

    assert 'id="formulario-teste"' in page
    assert len(calls) == 1
