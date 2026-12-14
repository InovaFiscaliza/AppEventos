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
    Responsible,
    TaggingFiscal,
    TaggingFrequency,
    TaggingLabel,
)
from src.modules.tagging.tagging_handler import TaggingHandler
from src.web.forms.tagging_form import label_ranges
from src.web.rendering import _templates

FISCAL_ID = 42
# Linhas devolvidas por cada método list_* do TaggingHandler.
OPTIONS = {
    "list_profiles": [
        {"CO_PERFIL": "PJ", "DE_PERFIL": "Pessoa Jurídica"},
        {"CO_PERFIL": "PF", "DE_PERFIL": "Pessoa Física"},
    ],
    "list_licenses": [{"CO_LICENCA": "OUTORGADO", "DE_LICENCA": "Outorgado"}],
    "list_permissions": [
        {"CO_PERMISSAO": "TODOS", "DE_PERMISSAO": "Permitido em todos"},
        {"CO_PERMISSAO": "NAO_PERMITIDO", "DE_PERMISSAO": "Não permitido"},
    ],
    "list_equipment_types": [
        {"CO_TIPO_EQUIPAMENTO": "RADIO", "DE_TIPO_EQUIPAMENTO": "Rádio <portátil>"},
        {"CO_TIPO_EQUIPAMENTO": "OUTROS", "DE_TIPO_EQUIPAMENTO": "Outros"},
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
}
# Lotes do evento 5: 00001-02000 permitido em todos e 21001-25000 não permitido.
BATCHES = [
    {
        "ID_LOTE_ETIQUETA": 1,
        "ID_GRUPO_EVENTO": 8,
        "ID_EVENTO": None,
        "CO_PERMISSAO": "TODOS",
        "NU_INICIAL": 1,
        "NU_FINAL": 2000,
        "SG_LOTE": "RIO",
        "CO_COR": "#FB7405",
    },
    {
        "ID_LOTE_ETIQUETA": 2,
        "ID_GRUPO_EVENTO": 8,
        "ID_EVENTO": None,
        "CO_PERMISSAO": "NAO_PERMITIDO",
        "NU_INICIAL": 21001,
        "NU_FINAL": 25000,
        "SG_LOTE": "DO NOT USE / <NÃO USE>",
        "CO_COR": "#D50100",
    },
]
LINKED = {
    "ID_RESPONSAVEL": 10,
    "NO_RESPONSAVEL": "Carlos",
    "CO_DOCUMENTO": "52998224725",
    "IC_ESTRANGEIRO": 0,
    "CO_TELEFONE": None,
    "ED_EMAIL": None,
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
        TaggingHandler, "list_responsibles", lambda self, event_id, entity_id: []
    )
    monkeypatch.setattr(
        TaggingHandler,
        "get_responsible",
        lambda self, responsible_id: LINKED if responsible_id == 10 else None,
    )
    monkeypatch.setattr(
        TaggingHandler,
        "list_label_batches",
        lambda self, event_id: BATCHES if event_id == 5 else [],
    )
    monkeypatch.setattr(
        TaggingHandler, "list_used_labels", lambda self, batches, test: []
    )
    monkeypatch.setattr(
        TaggingHandler, "list_event_frequencies", lambda self, event_id, test: []
    )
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
    assert 'value="PJ"' in page and 'value="OUTORGADO"' in page
    # Os contatos ficam no painel de responsáveis, não na entidade.
    assert 'id="responsaveis"' in page and 'name="entity_contact"' not in page
    # O texto do banco é escapado no HTML.
    assert '<option value="RADIO">Rádio &lt;portátil&gt;</option>' in page
    # O campo do tipo "Outros" só aparece com essa opção escolhida.
    assert re.search(r'id="tipo-equipamento-outro-campo"[^>]*hidden', page)
    # O tipo de aplicação mostra a faixa só quando a tem.
    assert '<option value="1">SLP / UHF (360-470 MHz)</option>' in page
    assert '<option value="2">Radiação Restrita</option>' in page
    assert 'id="emissao-largura" class="form-control" type="text"' in page
    assert "js/tagging-form-11.js" in page


def test_form_offers_permissions_with_batch_ranges(client: TestClient) -> None:
    """A permissão é escolhida no formulário e leva a numeração dos lotes dela."""
    select_event(client)
    page = " ".join(client.get("/cadastro/teste-e-etiquetagem").text.split())

    assert (
        'name="permission" value="TODOS" required data-faixas=\'[[1, 2000]]\'' in page
    )
    assert "data-faixas='[[21001, 25000]]'" in page


def test_form_brings_label_drawing_of_each_batch(client: TestClient) -> None:
    """Cada lote leva o desenho da etiqueta, com a cor e a sigla, sem número."""
    select_event(client)
    page = client.get("/cadastro/teste-e-etiquetagem").text

    models = re.findall(
        r'<template class="etiqueta-modelo" data-inicial="(\d+)" data-final="(\d+)">'
        r"(.*?)</template>",
        page,
        re.DOTALL,
    )
    assert [model[:2] for model in models] == [("1", "2000"), ("21001", "25000")]
    single, forbidden = models[0][2], models[1][2]
    assert 'viewBox="0 0 122 70"' in single and 'fill="#FB7405">RIO</text>' in single
    # O lote não permitido usa o molde largo, com a sigla em duas linhas escapadas.
    assert 'viewBox="0 0 264 70"' in forbidden
    assert ">DO NOT USE</text>" in forbidden
    assert ">&lt;NÃO USE&gt;</text>" in forbidden
    for drawing in (single, forbidden):
        assert re.search(r'<text data-numero=""[^>]*></text>', drawing)


def test_form_checks_current_fiscal(client: TestClient) -> None:
    """Quem cadastra já vem incluído; a equipe inteira alimenta a busca."""
    select_event(client)
    page = " ".join(client.get("/cadastro/teste-e-etiquetagem").text.split())

    assert f'<input type="hidden" name="fiscal_ids" value="{FISCAL_ID}">' in page
    assert 'name="fiscal_ids" value="7"' not in page
    # A busca lê a equipe inteira; o JS tira dos resultados quem já está no teste.
    assert '<li data-id="7" data-nome="Daniel"></li>' in page
    assert f'<li data-id="{FISCAL_ID}" data-nome=' in page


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
    "equipment_type": "RADIO",
    "quantity": "2",
    "type_approved": "1",
    "approval_number": "01234-20-01234",
    "notes": "Rádio reserva",
    "license": "OUTORGADO",
    "permission": "TODOS",
    "labels": ["00001", "00001", "00002"],
    "responsible_ids": [""],
    "responsible_names": ["João da Silva"],
    "responsible_documents": ["529.982.247-25"],
    "responsible_foreign": ["0"],
    "responsible_phones": [""],
    "responsible_emails": [""],
    "frequencies": ["433.9251234"],
    "bandwidths": ["12,5"],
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
        TaggingHandler, "get_entity_by_document", lambda self, profile, document: None
    )
    monkeypatch.setattr(
        TaggingHandler,
        "get_entity",
        lambda self, entity_id: (
            {
                "ID_ENTIDADE": 3,
                "CO_PERFIL": "PJ",
                "NO_ENTIDADE": "Globo",
                "CO_DOCUMENTO": None,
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
    assert record.responsibles == (
        Responsible(name="João da Silva", document="52998224725"),
    )
    # Etiquetas como impressas, ligadas ao lote da permissão escolhida.
    assert record.labels == (TaggingLabel("00001", 1), TaggingLabel("00002", 1))
    assert record.test.permission == "TODOS"
    assert record.frequencies == (
        TaggingFrequency(Decimal("433.9251234"), Decimal("12.5"), 1),
    )
    assert (record.test.quantity, record.test.type_approved) == (2, 1)
    # TX_OBSERVACAO é JSONB: o número de homologação fica separado do texto livre.
    assert record.test.observation().obj == {
        "codHomologacao": "01234-20-01234",
        "textObservacao": "Rádio reserva",
    }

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


def test_save_other_equipment_type_goes_to_notes(
    client: TestClient, saved: list
) -> None:
    """Com "Outros", o tipo digitado vai para TX_OBSERVACAO (tpEquipamento)."""
    select_event(client)
    form = {
        **VALID_FORM,
        "equipment_type": "OUTROS",
        "equipment_type_other": " Drone ",
    }
    client.post("/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False)

    test = saved[0].test
    assert test.columns(55)["CO_TIPO_EQUIPAMENTO"] == "OUTROS"
    assert test.observation().obj == {
        "codHomologacao": "01234-20-01234",
        "tpEquipamento": "Drone",
        "textObservacao": "Rádio reserva",
    }


def test_save_ignores_other_text_for_listed_type(
    client: TestClient, saved: list
) -> None:
    """Com um tipo da lista, o texto de "Outros" que sobrou não é gravado."""
    select_event(client)
    form = {**VALID_FORM, "equipment_type_other": "Drone"}
    client.post("/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False)

    assert "tpEquipamento" not in saved[0].test.observation().obj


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
        ({"approval_number": " "}, "Informe o número de homologação"),
        ({"equipment_type": "INVENTADO"}, "Escolha o tipo de equipamento"),
        ({"equipment_type": "OUTROS"}, "Informe qual é o tipo de equipamento"),
        ({"bandwidths": []}, "chegaram incompletas"),
        ({"bandwidths": ["0"]}, "largura de banda em kHz, maior que zero"),
        ({"bandwidths": ["abc"]}, "largura de banda em kHz, maior que zero"),
        ({"application_type_ids": ["99"]}, "Escolha o tipo de aplicação"),
        ({"frequencies": ["0"]}, "frequência em MHz, maior que zero"),
        ({"entity_id": "8"}, "não existe mais"),
        (
            {"quantity": "3"},
            "Informe 3 etiquetas, uma por equipamento. Foram informadas 2.",
        ),
        ({"labels": []}, "Foram informadas 0"),
        ({"labels": ["00001", "2A"]}, "deve ter só números"),
        ({"labels": ["00001", "05000"]}, "não pertence a nenhum lote"),
        ({"permission": ""}, "Escolha a permissão"),
        ({"permission": "UM_LOCAL"}, "Escolha a permissão"),
        (
            {"labels": ["00001", "21001"]},
            "21001 é de um lote Não permitido, e o teste está como Permitido em todos",
        ),
        (
            {
                "responsible_ids": [],
                "responsible_names": [],
                "responsible_documents": [],
                "responsible_foreign": [],
                "responsible_phones": [],
                "responsible_emails": [],
            },
            "ao menos um responsável",
        ),
        ({"responsible_documents": ["123"]}, "O CPF informado é inválido"),
        ({"responsible_phones": []}, "chegaram incompletos"),
        ({"responsible_emails": ["sem-arroba"]}, "e-mail válido"),
        ({"responsible_ids": ["77"]}, "não existe mais"),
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
        lambda self, profile, document: {"NO_ENTIDADE": "Globo"},
    )
    select_event(client)
    response = client.post("/cadastro/teste-e-etiquetagem", data=VALID_FORM)

    assert response.status_code == 400
    assert "já pertence à entidade Globo" in response.text


def test_save_accepts_foreign_responsible_and_linked_one(
    client: TestClient, saved: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Estrangeiro informa passaporte; entidade já representada dispensa novos."""
    select_event(client)
    foreign = {
        **VALID_FORM,
        "responsible_documents": ["AB123456"],
        "responsible_foreign": ["1"],
    }
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=foreign, follow_redirects=False
    )
    assert response.status_code == 303
    assert saved[0].responsibles[0].foreign == 1

    monkeypatch.setattr(
        TaggingHandler,
        "list_responsibles",
        lambda self, event_id, entity_id: [LINKED] if entity_id == 3 else [],
    )
    linked = {
        **VALID_FORM,
        "entity_id": "3",
        "responsible_ids": [],
        "responsible_names": [],
        "responsible_documents": [],
        "responsible_foreign": [],
        "responsible_phones": [],
        "responsible_emails": [],
    }
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=linked, follow_redirects=False
    )
    assert response.status_code == 303
    assert saved[1].responsibles == ()


PERSON_FORM = {
    **VALID_FORM,
    "entity_profile": "PF",
    "entity_name": "Maria Souza",
    "entity_document": "529.982.247-25",
    "own_phone": "84 99999-0000",
    "own_email": "maria@exemplo.com",
}


def test_save_person_is_own_responsible(client: TestClient, saved: list) -> None:
    """Pessoa física é a própria responsável: as listas responsible_* não valem."""
    select_event(client)
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=PERSON_FORM, follow_redirects=False
    )

    assert response.status_code == 303
    assert saved[0].responsibles == (
        Responsible(
            name="Maria Souza",
            document="52998224725",
            phone="84 99999-0000",
            email="maria@exemplo.com",
        ),
    )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"entity_document": ""}, "Informe o CPF de Maria Souza"),
        ({"own_email": "sem-arroba"}, "e-mail válido para Maria Souza"),
    ],
)
def test_save_person_rejects_invalid_data(
    client: TestClient, saved: list, change: dict, message: str
) -> None:
    """Na pessoa física, o CPF é obrigatório e o contato é conferido."""
    select_event(client)
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data={**PERSON_FORM, **change}
    )

    assert response.status_code == 400
    assert message in response.text
    assert saved == []


def test_form_keeps_person_contact_after_error(client: TestClient, saved: list) -> None:
    """O contato da pessoa física fica no painel da entidade e volta após erro."""
    select_event(client)
    page = client.post(
        "/cadastro/teste-e-etiquetagem", data={**PERSON_FORM, "location": ""}
    ).text

    assert 'id="entidade-contato"' in page
    assert 'name="own_email"' in page and 'value="maria@exemplo.com"' in page
    assert 'value="84 99999-0000"' in page
    assert "responsavel-propria" not in page


def test_save_chosen_person_sends_her_contact(
    client: TestClient, saved: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pessoa física escolhida na busca é a responsável, com o contato informado."""
    monkeypatch.setattr(
        TaggingHandler,
        "get_entity",
        lambda self, entity_id: {
            "ID_ENTIDADE": entity_id,
            "CO_PERFIL": "PF",
            "NO_ENTIDADE": "Maria Souza",
            "CO_DOCUMENTO": "52998224725",
        },
    )
    select_event(client)
    response = client.post(
        "/cadastro/teste-e-etiquetagem",
        data={**PERSON_FORM, "entity_id": "4", "entity_name": ""},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert saved[0].entity is None
    assert saved[0].responsibles == (
        Responsible(
            name="Maria Souza",
            document="52998224725",
            phone="84 99999-0000",
            email="maria@exemplo.com",
        ),
    )


def test_save_corrects_known_responsible(client: TestClient, saved: list) -> None:
    """Pessoa já cadastrada tem nome e contato corrigidos; o documento é o do banco."""
    select_event(client)
    form = {
        **VALID_FORM,
        "responsible_ids": ["10", ""],
        "responsible_names": ["Carlos Alberto", "Ana"],
        "responsible_documents": ["000", "AB123456"],
        "responsible_foreign": ["0", "1"],
        "responsible_phones": ["84 98888-0000", ""],
        "responsible_emails": ["", ""],
    }
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False
    )

    assert response.status_code == 303
    assert saved[0].responsibles == (
        Responsible(
            name="Carlos Alberto",
            document="52998224725",
            phone="84 98888-0000",
            id=10,
        ),
        Responsible(name="Ana", document="AB123456", foreign=1),
    )


@pytest.mark.parametrize(
    ("documents", "ids", "message"),
    [
        (["", ""], ["10", "10"], "Carlos foi informado duas vezes"),
        (["", "529.982.247-25"], ["10", ""], "informado em dois responsáveis"),
    ],
)
def test_save_rejects_repeated_responsible(
    client: TestClient, saved: list, documents: list, ids: list, message: str
) -> None:
    """A mesma pessoa não entra duas vezes, nem pelo ID nem pelo CPF."""
    select_event(client)
    form = {
        **VALID_FORM,
        "responsible_ids": ids,
        "responsible_names": ["Carlos", "Carlos"],
        "responsible_documents": documents,
        "responsible_foreign": ["0", "0"],
        "responsible_phones": ["", ""],
        "responsible_emails": ["", ""],
    }
    response = client.post("/cadastro/teste-e-etiquetagem", data=form)

    assert response.status_code == 400
    assert message in response.text
    assert saved == []


def test_save_responsible_updates_known_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Com ID ou CPF já cadastrado, a pessoa é atualizada; senão, inserida."""
    handler = TaggingHandler.__new__(TaggingHandler)
    updates: list = []
    monkeypatch.setattr(
        handler,
        "get_responsible_by_document",
        lambda document: LINKED if document == "52998224725" else None,
    )
    monkeypatch.setattr(
        handler, "_update_row", lambda table, data, where: updates.append(where) or 1
    )
    monkeypatch.setattr(
        handler, "_insert_row", lambda table, data, returning: {"ID_RESPONSAVEL": 30}
    )

    assert handler._save_responsible(Responsible(name="X", id=7)) == 7
    assert (
        handler._save_responsible(Responsible(name="X", document="52998224725")) == 10
    )
    assert (
        handler._save_responsible(Responsible(name="X", document="AB1", foreign=1))
        == 30
    )
    assert updates == [{"ID_RESPONSAVEL": 7}, {"ID_RESPONSAVEL": 10}]


def test_search_responsibles(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A busca de pessoas devolve JSON e não busca com menos de 2 caracteres."""
    monkeypatch.setattr(
        TaggingHandler, "find_responsibles", lambda self, term: [LINKED]
    )
    url = "/cadastro/teste-e-etiquetagem/responsaveis/busca"

    assert client.get(f"{url}?q=C").json() == []
    assert client.get(f"{url}?q=529").json()[0]["id"] == 10


def test_save_blocks_used_label(
    client: TestClient, saved: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uma etiqueta já usada em outro teste do lote não é gravada de novo."""
    monkeypatch.setattr(
        TaggingHandler,
        "list_used_labels",
        lambda self, batches, test: [
            {"ID_LOTE_ETIQUETA": 1, "CO_ETIQUETA": "00002", "ID_TESTE_ETIQUETAGEM": 12}
        ],
    )
    select_event(client)
    response = client.post("/cadastro/teste-e-etiquetagem", data=VALID_FORM)

    assert response.status_code == 400
    assert "A etiqueta 00002 já foi usada no teste 12" in response.text
    assert saved == []


def test_save_needs_label_batch(
    client: TestClient, saved: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem lote de etiquetas no evento, o teste não é gravado."""
    monkeypatch.setattr(TaggingHandler, "list_label_batches", lambda self, event: [])
    select_event(client)
    response = client.post("/cadastro/teste-e-etiquetagem", data=VALID_FORM)

    assert response.status_code == 400
    assert "não tem lote de etiquetas" in response.text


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
            "CO_DOCUMENTO": "1",
        }
    ]
    monkeypatch.setattr(TaggingHandler, "find_entities", lambda self, term: found)

    assert client.get("/cadastro/teste-e-etiquetagem/entidades?q=g").json() == []
    result = client.get("/cadastro/teste-e-etiquetagem/entidades?q=glo").json()
    assert result == [{"id": 3, "profile": "PJ", "name": "Globo", "document": "1"}]


def test_lookup_responsibles(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A busca devolve em JSON quem já representa a entidade no evento."""
    monkeypatch.setattr(
        TaggingHandler,
        "list_responsibles",
        lambda self, event_id, entity_id: (
            [LINKED] if (event_id, entity_id) == (5, 3) else []
        ),
    )
    url = "/cadastro/teste-e-etiquetagem/responsaveis"

    assert client.get(f"{url}?event_id=5&entity_id=3").json() == [
        {
            "id": 10,
            "name": "Carlos",
            "document": "52998224725",
            "foreign": False,
            "phone": "",
            "email": "",
        }
    ]
    assert client.get(f"{url}?event_id=5&entity_id=0").status_code == 422


def test_form_shows_opening_time_and_chosen_entity(
    client: TestClient, saved: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O formulário mostra DH_CRIACAO e, com entity_id, a entidade bloqueada e
    os responsáveis já vinculados no evento."""
    monkeypatch.setattr(
        TaggingHandler,
        "list_responsibles",
        lambda self, event_id, entity_id: [LINKED] if entity_id == 3 else [],
    )
    select_event(client)
    page = client.get("/cadastro/teste-e-etiquetagem?entity_id=3").text

    assert 'name="opened_at" value="20' in page
    assert re.search(
        r'id="teste-data-hora"[^>]*value="\d\d/\d\d/\d{4} \d\d:\d\d"', page
    )
    assert 'name="entity_id" value="3"' in page
    assert re.search(r'id="entidade-nome"[^>]*disabled', page)
    # Vinculado: editável (✎), sem o × de remover, com o ID para atualizar o cadastro.
    assert re.search(r"<tr data-responsavel data-vinculado>\s*<td>Carlos<", page)
    assert 'name="responsible_ids" value="10"' in page
    assert "Editar responsável Carlos" in page
    assert "Remover responsável Carlos" not in page

    # Após erro, o vinculado corrigido volta uma vez só, com a correção.
    page = client.post(
        "/cadastro/teste-e-etiquetagem",
        data={
            **VALID_FORM,
            "location": "",
            "entity_id": "3",
            "responsible_ids": ["10"],
            "responsible_names": ["Carlos Alberto"],
        },
    ).text
    assert page.count('name="responsible_ids" value="10"') == 1
    assert "<td>Carlos Alberto<" in page and "<td>Carlos<" not in page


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
    "TX_OBSERVACAO": {
        "codHomologacao": "01234-20-01234",
        "textObservacao": "Rádio reserva",
    },
    "DH_CRIACAO": datetime(2026, 6, 20, 22, 30, tzinfo=UTC),
    "DE_TIPO_EQUIPAMENTO": "Rádio <portátil>",
    "ETIQUETAS": ["00001"],
    "FISCAIS": [42],
    "FREQUENCIAS": [
        {
            "VR_FREQUENCIA_MHZ": Decimal("433.925"),
            "VR_BW_KHZ": Decimal("12.500"),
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
    """Sem evento selecionado, o fiscal não tem cadastro disponível."""
    menu = " ".join(client.get("/cadastro").text.split())

    assert 'href="http://testserver/cadastro/evento"' not in menu
    assert 'href="http://testserver/cadastro/teste-e-etiquetagem"' not in menu
    assert 'href="http://testserver/cadastro/incidente"' not in menu
    assert 'href="http://testserver/cadastro/emissao-suspeita"' not in menu
    assert menu.count("modulo-opcao-bloqueada") == 4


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
    # A homologação gravada volta no campo e na linha fixa das observações.
    assert 'name="approval_number"' in page and 'value="01234-20-01234"' in page
    assert '<strong id="observacao-homologacao-numero">01234-20-01234</strong>' in page
    assert ">Rádio reserva</textarea>" in page
    # A emissão gravada mostra a largura digitada e o texto do tipo, e envia o ID.
    assert '<td>12.5<input type="hidden" name="bandwidths" value="12.5"></td>' in page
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
    form = {**VALID_FORM, "entity_id": "3", "quantity": "1", "labels": ["00009"]}
    response = client.post(
        "/consulta/teste-e-etiquetagem/99", data=form, follow_redirects=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == "99"
    test_id, record = stored[0]
    assert test_id == 99 and record.labels == (TaggingLabel("00009", 1),)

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


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        # Duas faixas para 20 equipamentos, fora de ordem e com zeros à esquerda.
        (
            [f"{n:05d}" for n in [*range(31, 41), *range(1, 11)]],
            [
                [f"{n:05d}" for n in range(1, 11)],
                [f"{n:05d}" for n in range(31, 41)],
            ],
        ),
        # A virada de dezena continua a faixa; outro número de dígitos, não.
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


def test_form_shows_labels_as_ranges(client: TestClient) -> None:
    """Com erro, as etiquetas enviadas voltam como faixas, uma etiqueta por campo."""
    select_event(client)
    labels = [f"{n:05d}" for n in [*range(1, 11), *range(31, 41)]]
    page = client.post(
        "/cadastro/teste-e-etiquetagem",
        data={**VALID_FORM, "quantity": "20", "labels": labels, "location": ""},
    ).text

    assert "00001 a 00010 (10)" in page and "00031 a 00040 (10)" in page
    assert page.count('name="labels"') == 20


def test_save_ignores_approval_number_when_not_approved(
    client: TestClient, saved: list
) -> None:
    """Sem homologação, o número enviado é descartado e não vai às observações."""
    select_event(client)
    form = {**VALID_FORM, "type_approved": "0", "notes": ""}
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False
    )

    assert response.status_code == 303
    assert saved[0].test.approval_number is None
    assert saved[0].test.observation() is None


def test_save_compares_used_labels_by_number(
    client: TestClient, saved: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ "2" gravada antes é a mesma etiqueta que "00002": não pode repetir."""
    monkeypatch.setattr(
        TaggingHandler,
        "list_used_labels",
        lambda self, batches, test: [
            {"ID_LOTE_ETIQUETA": 1, "CO_ETIQUETA": "2", "ID_TESTE_ETIQUETAGEM": 12},
            {"ID_LOTE_ETIQUETA": 1, "CO_ETIQUETA": "00003", "ID_TESTE_ETIQUETAGEM": 13},
        ],
    )
    select_event(client)
    response = client.post("/cadastro/teste-e-etiquetagem", data=VALID_FORM)

    assert response.status_code == 400
    assert "A etiqueta 2 já foi usada no teste 12" in response.text
    assert saved == []


def test_lookup_used_labels(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A consulta devolve as etiquetas da faixa que já estão em outros testes."""
    calls = []

    def used(self: TaggingHandler, batches: list[int], test: int | None) -> list:
        calls.append((batches, test))
        return [
            {"ID_LOTE_ETIQUETA": 1, "CO_ETIQUETA": "00012", "ID_TESTE_ETIQUETAGEM": 3},
            {"ID_LOTE_ETIQUETA": 1, "CO_ETIQUETA": "00005", "ID_TESTE_ETIQUETAGEM": 4},
            {"ID_LOTE_ETIQUETA": 1, "CO_ETIQUETA": "00500", "ID_TESTE_ETIQUETAGEM": 4},
        ]

    monkeypatch.setattr(TaggingHandler, "list_used_labels", used)
    url = "/cadastro/teste-e-etiquetagem/etiquetas-usadas"
    select_event(client)

    assert client.get(f"{url}?event_id=5&first=1&count=20&test_id=99").json() == [
        {"code": "00005", "test_id": 4},
        {"code": "00012", "test_id": 3},
    ]
    # Só os lotes em que a faixa cai são lidos, sem as etiquetas do teste em edição.
    assert calls == [([1], 99)]
    assert client.get(f"{url}?event_id=5&first=1&count=0").status_code == 422


def test_form_sends_event_emissions_for_overlap_warning(
    client: TestClient, stored: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As emissões dos outros testes do evento vão à tabela para o aviso de sobreposição."""
    calls = []

    def frequencies(self: TaggingHandler, event_id: int, test: int | None) -> list:
        calls.append((event_id, test))
        return [
            {
                "ID_TESTE_ETIQUETAGEM": 12,
                "VR_FREQUENCIA_MHZ": Decimal("2400.000"),
                "VR_BW_KHZ": Decimal("40000.000"),
            }
        ]

    monkeypatch.setattr(TaggingHandler, "list_event_frequencies", frequencies)
    select_event(client)
    page = client.get("/cadastro/teste-e-etiquetagem").text

    assert (
        "data-emissoes-evento='"
        '[{"bandwidth": "40000", "frequency": "2400", "test_id": 12}]\''
    ) in page
    assert "Faixa ocupada (MHz)" in page and 'colspan="5"' in page
    assert (
        'data-url="http://testserver/cadastro/teste-e-etiquetagem/etiquetas-usadas"'
        in page
    )

    # Na edição, as emissões do próprio teste ficam de fora da lista do evento.
    page = client.get("/consulta/teste-e-etiquetagem/99?edit=1").text
    assert calls[-1] == (5, 99)
    assert 'data-teste="99"' in page
    assert '<td class="teste-emissao-faixa"></td>' in page


def test_label_without_code_is_generic() -> None:
    """Lote sem sigla usa a etiqueta genérica, sem a arte de nenhum evento."""
    macro = _templates.env.get_template("forms/label_svg.html").module.label_svg

    allowed = macro(None, None, "00731")
    assert ">PERMITIDO<" in allowed and "00731" in allowed
    assert "ANATEL" not in allowed
    assert ">NÃO PERMITIDO<" in macro(None, None, "00731", True)
    assert "ANATEL" in macro("RIO", "#FB7405", "00001")
