"""Testes do formulário de teste e etiquetagem."""

import json
import re
from contextlib import nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urljoin

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError
from test_ute import ute_row

from src.infra.file_store import FileStore
from src.modules.common import entity_registration
from src.modules.common.models import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MAX_UPLOAD_BYTES,
    AttachmentUpload,
    EmittedFrequency,
    Entity,
    Responsible,
)
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventPermissions
from src.modules.tagging.models import (
    TaggingError,
    TaggingFiscal,
    TaggingLabel,
)
from src.modules.tagging.tagging_attachments import TaggingAttachments
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.utes.ute_handler import UteHandler
from src.web.layout.rendering import _templates
from src.web.tagging.tagging_form import label_ranges

FISCAL_ID = 42
FORM_URL = "/cadastro/teste-e-etiquetagem"
# Linhas devolvidas por cada método list_* do TaggingHandler.
OPTIONS = {
    "list_profiles": [
        {"CO_PERFIL": "PJ", "DE_PERFIL": "Pessoa Jurídica"},
        {"CO_PERFIL": "PF", "DE_PERFIL": "Pessoa Física"},
    ],
    "list_licenses": [
        {"CO_LICENCA": "OUTORGADO", "DE_LICENCA": "Outorgado"},
        {"CO_LICENCA": "UTE", "DE_LICENCA": "UTE"},
    ],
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
def client(monkeypatch: pytest.MonkeyPatch, sign_in) -> TestClient:
    """Cliente de um fiscal da equipe do evento 5, sem evento selecionado."""
    monkeypatch.setattr(
        EventHandler,
        "get_event",
        lambda self, event_id: {"ID_EVENTO": event_id, "CO_MUNICIPIO_IBGE": 3304557},
    )
    monkeypatch.setattr(UteHandler, "list_utes", lambda *_: [ute_row()])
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
        EventHandler,
        "list_team",
        lambda self, event_id: [
            {"ID_FISCAL": 7, "NO_FISCAL": "Daniel"},
            {"ID_FISCAL": FISCAL_ID, "NO_FISCAL": "Eric"},
        ],
    )
    events = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
    return sign_in("fiscal", {5: False}, events, FISCAL_ID)


def select_event(client: TestClient) -> None:
    """Escolhe o evento 5 como evento de trabalho."""
    client.post("/contexto", data={"event_id": 5}, follow_redirects=False)


def test_form_needs_work_event(client: TestClient) -> None:
    """Sem evento de trabalho, a página pede a escolha e não mostra o formulário."""
    page = client.get("/cadastro/teste-e-etiquetagem").text

    assert "Em qual evento você vai registrar?" in page
    assert FORM_URL not in HtmlPage(page).forms


def test_form_shows_options(client: TestClient) -> None:
    """O formulário traz o campo de local e as listas do banco."""
    select_event(client)
    page = HtmlPage(client.get("/cadastro/teste-e-etiquetagem").text)

    assert FORM_URL in page.forms and "location" in page.fields
    assert page.options["entity_profile_code"] == {
        "PJ": "Pessoa Jurídica",
        "PF": "Pessoa Física",
    }
    assert page.options["license_code"] == {"OUTORGADO": "Outorgado", "UTE": "UTE"}
    # Começa pelo reaproveitamento: os campos da entidade nova ficam ocultos.
    assert "Quem é a entidade?" in page.text
    assert {"entity_name", "entity_document_code"} <= page.hidden_fields
    assert "entity_contact" not in page.fields
    # O texto do banco é escapado no HTML.
    assert page.options["equipment_type_code"]["RADIO"] == "Rádio <portátil>"
    # O campo do tipo "Outros" só aparece com essa opção escolhida.
    assert "equipment_type_other" in page.hidden_fields
    # O tipo de aplicação mostra a faixa só quando a tem.
    assert page.options["emissao-tipo-aplicacao"] == {
        "": "Selecione o tipo",
        "1": "SLP / UHF (360-470 MHz)",
        "2": "Radiação Restrita",
    }


def test_form_offers_permissions_with_batch_ranges(client: TestClient) -> None:
    """A permissão é escolhida no formulário e leva a numeração dos lotes dela."""
    select_event(client)
    page = HtmlPage(client.get("/cadastro/teste-e-etiquetagem").text)

    assert "permission_code" in page.required
    ranges = {
        item["value"]: json.loads(item["data-faixas"])
        for item in page.data
        if item.get("name") == "permission_code"
    }
    assert ranges == {"TODOS": [[1, 2000]], "NAO_PERMITIDO": [[21001, 25000]]}


def test_form_brings_label_drawing_of_each_batch(client: TestClient) -> None:
    """Cada lote leva ao JavaScript o desenho da etiqueta, com a sigla e sem número."""
    select_event(client)
    page = HtmlPage(client.get("/cadastro/teste-e-etiquetagem").text)

    drawings = [
        (item["data-inicial"], item["data-final"], item["text"])
        for item in page.data
        if "data-inicial" in item
    ]
    assert drawings == [
        ("1", "2000", "RIO ANATEL"),
        ("21001", "25000", "DO NOT USE <NÃO USE> ANATEL"),
    ]
    # O número fica vazio, para o JavaScript preenchê-lo.
    numbers = [item["text"] for item in page.data if "data-numero" in item]
    assert numbers == ["", ""]


def test_form_checks_current_fiscal(client: TestClient) -> None:
    """Quem cadastra já vem incluído; a equipe inteira alimenta a busca."""
    select_event(client)
    page = HtmlPage(client.get("/cadastro/teste-e-etiquetagem").text)

    assert page.fields["fiscal_ids"] == [str(FISCAL_ID)]
    # A busca lê a equipe inteira; o JS tira dos resultados quem já está no teste.
    team = [
        (item["data-id"], item["data-nome"]) for item in page.data if "data-id" in item
    ]
    assert team == [("7", "Daniel"), (str(FISCAL_ID), "Eric")]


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
    assert FORM_URL not in HtmlPage(page).forms


# --- Gravação ---

VALID_FORM = {
    "location": "Cabine 01",
    "fiscal_ids": ["42"],
    "entity_profile_code": "PJ",
    "entity_name": "Rádio Teste Ltda",
    "entity_document_code": "11.222.333/0001-81",
    "equipment_type_code": "RADIO",
    "equipment_quantity": "2",
    "is_equipment_approved": "1",
    "approval_number": "01234-20-01234",
    "notes": "Rádio reserva",
    "license_code": "OUTORGADO",
    "permission_code": "TODOS",
    "label_codes": ["00001", "00001", "00002"],
    "responsible_ids": [""],
    "responsible_names": ["João da Silva"],
    "responsible_document_codes": ["529.982.247-25"],
    "responsible_is_foreign": ["0"],
    "responsible_phone_codes": [""],
    "responsible_emails": [""],
    "frequencies_mhz": ["433.9251234"],
    "bandwidths_khz": ["12,5"],
    "application_type_ids": ["1"],
}


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> list:
    """Substitui a gravação e a leitura de entidades do TaggingHandler."""
    records: list = []

    def insert(self, test):
        records.append(test)
        return 99, test.entity.id or 55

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
    test = saved[0]
    assert test.event_id == 5
    assert test.fiscais == (TaggingFiscal(42),)
    assert test.entity == Entity(
        profile_code="PJ", name="Rádio Teste Ltda", document_code="11222333000181"
    )
    assert test.responsibles == (
        Responsible(name="João da Silva", document_code="52998224725"),
    )
    # Etiquetas como impressas, ligadas ao lote da permissão escolhida.
    assert test.labels == (TaggingLabel("00001", 1), TaggingLabel("00002", 1))
    assert test.permission_code == "TODOS"
    assert test.frequencies == (
        EmittedFrequency(Decimal("433.9251234"), Decimal("12.5"), 1),
    )
    # A frequência leva o evento do teste: a FK composta recusa outro evento.
    frequency_row = test.frequencies[0].columns(test.event_id, tagging_test_id=55)
    assert frequency_row["ID_TESTE_ETIQUETAGEM"] == 55
    assert frequency_row["ID_EVENTO"] == test.event_id
    assert "ID_EMISSAO_SUSPEITA" not in frequency_row
    assert (test.equipment_quantity, test.is_equipment_approved) == (2, True)
    # TX_OBSERVACAO é JSONB: o número de homologação fica separado do texto livre.
    assert test.observation().obj == {
        "codHomologacao": "01234-20-01234",
        "textObservacao": "Rádio reserva",
    }

    # O redirecionamento é relativo ao endereço do POST.
    page = client.get(
        urljoin("/cadastro/teste-e-etiquetagem", response.headers["location"])
    ).text
    assert "Teste cadastrado" in page


@pytest.mark.parametrize(
    ("license_code", "ute_id", "expected"),
    [("UTE", "9", 9), ("UTE", "", None), ("OUTORGADO", "9", None)],
    ids=["informed", "pending", "other_license"],
)
def test_save_links_the_ute_only_to_its_license(
    client: TestClient,
    saved: list,
    license_code: str,
    ute_id: str,
    expected: int | None,
) -> None:
    """A UTE é opcional e só acompanha a licença UTE."""
    select_event(client)
    client.post(
        "/cadastro/teste-e-etiquetagem",
        data={**VALID_FORM, "license_code": license_code, "ute_id": ute_id},
    )

    assert saved[0].columns(3)["ID_UTE"] == expected


def test_save_reuses_chosen_entity(client: TestClient, saved: list) -> None:
    """Com entidade escolhida na busca, os campos de entidade nova são ignorados."""
    select_event(client)
    form = {**VALID_FORM, "entity_id": "3", "entity_name": ""}
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False
    )

    assert response.headers["location"] == "teste-e-etiquetagem?entity_id=3"
    assert saved[0].entity.id == 3 and saved[0].entity.name == "Globo"


def test_save_other_equipment_type_goes_to_notes(
    client: TestClient, saved: list
) -> None:
    """Com "Outros", o tipo digitado vai para TX_OBSERVACAO (tpEquipamento)."""
    select_event(client)
    form = {
        **VALID_FORM,
        "equipment_type_code": "OUTROS",
        "equipment_type_other": " Drone ",
    }
    client.post("/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False)

    test = saved[0]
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

    assert "tpEquipamento" not in saved[0].observation().obj


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"fiscal_ids": ["7", "99"]}, "Só fiscais da equipe"),
        ({"fiscal_ids": []}, "ao menos um fiscal"),
        ({"license_code": "INVENTADA"}, "Escolha a licença"),
        ({"license_code": "UTE", "ute_id": "10"}, "não vale neste evento"),
        ({"approval_number": " "}, "Informe o número de homologação"),
        ({"equipment_type_code": "INVENTADO"}, "Escolha o tipo de equipamento"),
        ({"equipment_type_code": "OUTROS"}, "Informe qual é o tipo de equipamento"),
        ({"bandwidths_khz": []}, "chegaram incompletas"),
        ({"bandwidths_khz": ["0"]}, "largura de banda em kHz, maior que zero"),
        ({"bandwidths_khz": ["abc"]}, "largura de banda em kHz, maior que zero"),
        ({"application_type_ids": ["99"]}, "Escolha o tipo de aplicação"),
        ({"frequencies_mhz": ["0"]}, "frequência em MHz, maior que zero"),
        ({"entity_id": "8"}, "não existe mais"),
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
        (
            {
                "responsible_ids": [],
                "responsible_names": [],
                "responsible_document_codes": [],
                "responsible_is_foreign": [],
                "responsible_phone_codes": [],
                "responsible_emails": [],
            },
            "ao menos um responsável",
        ),
        ({"responsible_phone_codes": []}, "chegaram incompletos"),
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
    assert HtmlPage(response.text).fields["location"] == ["Cabine 01"]
    assert saved == []


DOCUMENT_CHANGES = [
    ({"entity_document_code": "11.222.333/0001-82"}, "O CNPJ informado é inválido"),
    (
        {"entity_profile_code": "PF", "entity_document_code": "111.111.111-11"},
        "O CPF informado é inválido",
    ),
    ({"responsible_document_codes": ["123"]}, "O CPF informado é inválido"),
]


@pytest.mark.parametrize(("change", "message"), DOCUMENT_CHANGES)
def test_save_rejects_invalid_documents(
    client: TestClient,
    saved: list,
    monkeypatch: pytest.MonkeyPatch,
    change: dict,
    message: str,
) -> None:
    """Com a conferência ligada, CPF e CNPJ têm formato e dígitos verificadores."""
    monkeypatch.setattr(entity_registration, "VALIDATE_DOCUMENT_DIGITS", True)
    select_event(client)
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data={**VALID_FORM, **change}
    )

    assert response.status_code == 400
    assert message in response.text
    assert saved == []


@pytest.mark.parametrize(("change", "message"), DOCUMENT_CHANGES)
def test_save_accepts_fake_documents_while_check_is_off(
    client: TestClient, saved: list, change: dict, message: str
) -> None:
    """Desligada (testes com dados fictícios), só a pontuação sai do documento."""
    select_event(client)
    response = client.post(
        "/cadastro/teste-e-etiquetagem",
        data={**VALID_FORM, **change},
        follow_redirects=False,
    )

    assert response.status_code == 303
    test = saved[0]
    documents = [test.entity.document_code] + [
        person.document_code for person in test.responsibles
    ]
    assert any(code in documents for code in ("11222333000182", "11111111111", "123"))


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
        "responsible_document_codes": ["AB123456"],
        "responsible_is_foreign": ["1"],
    }
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=foreign, follow_redirects=False
    )
    assert response.status_code == 303
    assert saved[0].responsibles[0].is_foreign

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
        "responsible_document_codes": [],
        "responsible_is_foreign": [],
        "responsible_phone_codes": [],
        "responsible_emails": [],
    }
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=linked, follow_redirects=False
    )
    assert response.status_code == 303
    assert saved[1].responsibles == ()


PERSON_FORM = {
    **VALID_FORM,
    "entity_profile_code": "PF",
    "entity_name": "Maria Souza",
    "entity_document_code": "529.982.247-25",
    "own_phone_code": "84 99999-0000",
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
            document_code="52998224725",
            phone_code="84 99999-0000",
            email="maria@exemplo.com",
        ),
    )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"entity_document_code": ""}, "Informe o CPF de Maria Souza"),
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
    )
    page = HtmlPage(page.text)

    assert page.fields["own_email"] == ["maria@exemplo.com"]
    assert page.fields["own_phone_code"] == ["84 99999-0000"]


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
    assert saved[0].entity.id == 4
    assert saved[0].responsibles == (
        Responsible(
            name="Maria Souza",
            document_code="52998224725",
            phone_code="84 99999-0000",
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
        "responsible_document_codes": ["000", "AB123456"],
        "responsible_is_foreign": ["0", "1"],
        "responsible_phone_codes": ["84 98888-0000", ""],
        "responsible_emails": ["", ""],
    }
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False
    )

    assert response.status_code == 303
    assert saved[0].responsibles == (
        Responsible(
            name="Carlos Alberto",
            document_code="52998224725",
            phone_code="84 98888-0000",
            id=10,
        ),
        Responsible(name="Ana", document_code="AB123456", is_foreign=True),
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
        "responsible_document_codes": documents,
        "responsible_is_foreign": ["0", "0"],
        "responsible_phone_codes": ["", ""],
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
        handler._save_responsible(Responsible(name="X", document_code="52998224725"))
        == 10
    )
    assert (
        handler._save_responsible(
            Responsible(name="X", document_code="AB1", is_foreign=True)
        )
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


def test_lookup_event_entities(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem texto e com o evento, a busca devolve as entidades já registradas nele."""
    entity = {
        "ID_ENTIDADE": 3,
        "CO_PERFIL": "PJ",
        "NO_ENTIDADE": "Globo",
        "CO_DOCUMENTO": None,
        "QT_RESPONSAVEIS": 2,
    }
    monkeypatch.setattr(
        TaggingHandler,
        "list_event_entities",
        lambda self, event_id: [entity] if event_id == 5 else [],
    )
    url = "/cadastro/teste-e-etiquetagem/entidades"

    assert client.get(f"{url}?event_id=5").json() == [
        {
            "id": 3,
            "profile": "PJ",
            "name": "Globo",
            "document": "",
            "in_event": True,
            "responsibles": 2,
            "last_event": "",
        }
    ]
    assert client.get(url).json() == []


def test_event_entities_include_utes_and_start_from_the_latest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As entidades do evento vêm dos responsáveis e das UTEs, a última primeiro."""
    sources = {
        ("TB_RESPONSAVEL_VINCULO", "ID_EVENTO"): [(3, 2, 10), (8, 1, 25)],
        ("TB_UTE", "ID_EVENTO"): [(3, 1, 28)],
        ("TB_UTE", "ID_GRUPO_EVENTO"): [(9, 4, 26)],
    }

    def aggregate(self, table, *_, where, **__):
        (column,) = where
        return [
            {
                "ID_ENTIDADE": entity_id,
                "QT_REGISTROS": total,
                "DH_ULTIMO": datetime(2026, 12, day, tzinfo=UTC),
            }
            for entity_id, total, day in sources[table, column]
        ]

    monkeypatch.setattr(TaggingHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(
        TaggingHandler, "_select_row", lambda *_, **__: {"ID_GRUPO_EVENTO": 1}
    )
    monkeypatch.setattr(TaggingHandler, "_select_aggregate", aggregate)
    monkeypatch.setattr(
        TaggingHandler,
        "_select_batch",
        lambda *_, **__: [{"ID_ENTIDADE": item} for item in (3, 8, 9)],
    )

    # A quantidade é só de responsáveis: a UTE não tem.
    assert TaggingHandler().list_event_entities(5) == [
        {"ID_ENTIDADE": 3, "QT_RESPONSAVEIS": 2},
        {"ID_ENTIDADE": 9, "QT_RESPONSAVEIS": 0},
        {"ID_ENTIDADE": 8, "QT_RESPONSAVEIS": 1},
    ]


def test_search_puts_event_entities_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """A entidade do evento vem antes das outras de mesmo nome e não se repete."""
    everyone = [{"ID_ENTIDADE": item} for item in range(1, 11)]
    in_event = {"ID_ENTIDADE": 30, "QT_RESPONSAVEIS": 2}
    monkeypatch.setattr(TaggingHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(TaggingHandler, "list_event_entities", lambda *_: [in_event])
    monkeypatch.setattr(
        TaggingHandler,
        "_select_batch",
        lambda self, table, where, **_: (
            [{"ID_ENTIDADE": 30}]
            if where.get("ID_ENTIDADE__in") == [30]
            else [*everyone, {"ID_ENTIDADE": 30}]
        ),
    )
    monkeypatch.setattr(
        TaggingHandler, "_list_last_events", lambda self, ids: {1: "Carnaval SP"}
    )

    found = TaggingHandler().find_event_entities("vivo", 5)

    assert [row["ID_ENTIDADE"] for row in found] == [30, *range(1, 10)]
    assert (found[0]["IN_EVENTO"], found[0]["QT_RESPONSAVEIS"]) == (True, 2)
    assert (found[1]["IN_EVENTO"], found[1]["NO_ULTIMO_EVENTO"]) == (
        False,
        "Carnaval SP",
    )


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

    # Os de outros eventos vêm à parte, com o nome do evento.
    monkeypatch.setattr(
        TaggingHandler,
        "list_previous_responsibles",
        lambda *_: [{**LINKED, "NO_EVENTO": "Carnaval RJ"}],
    )
    (person,) = client.get(f"{url}?event_id=5&entity_id=3&previous=true").json()
    assert (person["id"], person["event"]) == (10, "Carnaval RJ")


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
    page = HtmlPage(client.get("/cadastro/teste-e-etiquetagem?entity_id=3").text)

    assert page.fields["opened_at"][0].startswith("20")
    (shown_time,) = page.fields["teste-data-hora"]
    assert re.fullmatch(r"\d\d/\d\d/\d{4} \d\d:\d\d", shown_time)
    assert page.fields["entity_id"] == ["3"]
    assert "entity_name" in page.disabled_fields
    # Vinculado: editável (✎), sem o × de remover, com o ID para atualizar o cadastro.
    linked = [item["text"] for item in page.data if "data-vinculado" in item]
    assert len(linked) == 1 and linked[0].startswith("Carlos ")
    assert page.fields["responsible_ids"] == ["10"]
    assert "Editar responsável Carlos" in page.buttons
    assert "Remover responsável Carlos" not in page.buttons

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
    )
    page = HtmlPage(page.text)
    assert page.fields["responsible_ids"] == ["10"]
    assert page.fields["responsible_names"] == ["Carlos Alberto"]


# --- Consulta ---

STORED_TEST = {
    "ID_TESTE_ETIQUETAGEM": 99,
    "ID_EVENTO": 5,
    "ID_ENTIDADE": 3,
    "CO_LICENCA": "OUTORGADO",
    "ID_UTE": None,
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
    """Simula um teste gravado no evento 5 e registra as atualizações."""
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
        lambda self, test, removed=(): updates.append((test, removed)) or True,
    )
    monkeypatch.setattr(TaggingHandler, "list_attachments", lambda self, test_id: [])
    return updates


def test_query_lists_tests_of_work_event(client: TestClient, stored: list) -> None:
    """A lista mostra os testes do evento de trabalho no horário de Brasília."""
    select_event(client)
    page = client.get("/consulta/teste-e-etiquetagem").text

    shown = HtmlPage(page)
    assert "Consultando o evento" in shown.text
    assert "/consulta/teste-e-etiquetagem/99" in shown.links
    assert "Globo" in shown.text and "Rádio <portátil> × 1" in shown.text
    assert "20/06/2026 19:30" in shown.text


def test_query_marks_test_waiting_for_the_ute(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, stored: list
) -> None:
    """Só o teste com licença UTE e sem a autorização aparece como pendente."""
    rows = [
        {**STORED_TEST, "NO_ENTIDADE": name, "CO_LICENCA": license_code, "ID_UTE": ute}
        for name, license_code, ute in (
            ("Outorgada", "OUTORGADO", None),
            ("Completa", "UTE", 9),
            ("Pendente", "UTE", None),
        )
    ]
    monkeypatch.setattr(TaggingHandler, "list_tests", lambda *_: rows)
    select_event(client)

    text = HtmlPage(client.get("/consulta/teste-e-etiquetagem").text).text

    assert text.count("UTE não informada") == 1
    assert "UTE não informada Pendente" in text


def test_query_compares_test_with_the_ute(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, stored: list
) -> None:
    """O detalhe avisa que a UTE indicada não autoriza a frequência do teste."""
    test = {**STORED_TEST, "CO_LICENCA": "UTE", "ID_UTE": 9}
    monkeypatch.setattr(TaggingHandler, "get_test", lambda *_: test)
    select_event(client)

    page = HtmlPage(client.get("/consulta/teste-e-etiquetagem/99").text)

    assert "Ato 665/2026 , a UTE indicada, não autoriza: 433,925 MHz" in page.text
    assert page.link_targets["Abrir UTE"] == "/consulta/ute/9"


def test_outsider_reads_but_does_not_edit(
    client: TestClient, sign_in, stored: list
) -> None:
    """Quem não é da equipe abre a lista e o detalhe, sempre em leitura."""
    events = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
    outsider = sign_in("fiscal", {}, events, FISCAL_ID)
    outsider.post("/contexto", data={"event_id": 5}, follow_redirects=False)

    assert (
        "/consulta/teste-e-etiquetagem/99"
        in HtmlPage(outsider.get("/consulta/teste-e-etiquetagem").text).links
    )
    page = HtmlPage(outsider.get("/consulta/teste-e-etiquetagem/99?edit=1").text)
    assert "Somente leitura" in page.text
    assert {"entity_name"} & set(page.disabled_fields)
    assert "Salvar alterações" not in page.buttons
    assert "Editar teste" not in page.link_targets


def test_query_detail_is_read_only_then_editable(
    client: TestClient, stored: list
) -> None:
    """O detalhe abre em leitura; ?edit=1 libera os campos e o salvar."""
    select_event(client)
    url = "/consulta/teste-e-etiquetagem/99"
    page = HtmlPage(client.get(url).text)
    assert "location" in page.disabled_fields
    assert page.link_targets["Editar teste"] == f"{url}?edit=1"
    assert page.fields["location"] == ["Cabine 01"]
    # A homologação gravada volta no campo e na linha fixa das observações.
    assert page.fields["approval_number"] == ["01234-20-01234"]
    assert "01234-20-01234" in page.text
    assert page.fields["notes"] == ["Rádio reserva"]
    # A emissão gravada mostra a largura digitada e envia o ID do tipo.
    assert page.fields["bandwidths_khz"] == ["12.5"] and "12.5" in page.text
    assert page.fields["application_type_ids"] == ["1"]

    page = HtmlPage(client.get(f"{url}?edit=1").text)
    assert "location" not in page.disabled_fields
    assert "Salvar alterações" in page.buttons and url in page.forms


def test_query_saves_changes(client: TestClient, stored: list) -> None:
    """Salvar valida pelas mesmas regras do cadastro e volta ao teste em leitura."""
    select_event(client)
    form = {
        **VALID_FORM,
        "entity_id": "3",
        "equipment_quantity": "1",
        "label_codes": ["00009"],
    }
    response = client.post(
        "/consulta/teste-e-etiquetagem/99", data=form, follow_redirects=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == "99"
    test, _ = stored[0]
    assert test.id == 99 and test.labels == (TaggingLabel("00009", 1),)

    error = client.post(
        "/consulta/teste-e-etiquetagem/99", data={**form, "label_codes": []}
    )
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

    assert "Não foi possível consultar os eventos" in page
    assert FORM_URL not in HtmlPage(page).forms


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

    assert FORM_URL in HtmlPage(page).forms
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
        data={
            **VALID_FORM,
            "equipment_quantity": "20",
            "label_codes": labels,
            "location": "",
        },
    ).text

    assert "00001 a 00010 (10)" in page and "00031 a 00040 (10)" in page
    assert len(HtmlPage(page).fields["label_codes"]) == 20


def test_save_ignores_approval_number_when_not_approved(
    client: TestClient, saved: list
) -> None:
    """Sem homologação, o número enviado é descartado e não vai às observações."""
    select_event(client)
    form = {**VALID_FORM, "is_equipment_approved": "0", "notes": ""}
    response = client.post(
        "/cadastro/teste-e-etiquetagem", data=form, follow_redirects=False
    )

    assert response.status_code == 303
    assert saved[0].approval_number is None
    assert saved[0].observation() is None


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

    shown = HtmlPage(page)
    (emissions,) = shown.data_values("data-emissoes-evento")
    assert json.loads(emissions) == [
        {"bandwidth": "40000", "frequency": "2400", "test_id": 12}
    ]
    assert "Faixa ocupada (MHz)" in shown.text
    used_labels_url = f"http://testserver{FORM_URL}/etiquetas-usadas"
    assert used_labels_url in shown.data_values("data-url")

    # Na edição, as emissões do próprio teste ficam de fora da lista do evento.
    page = client.get("/consulta/teste-e-etiquetagem/99?edit=1").text
    assert calls[-1] == (5, 99)
    assert HtmlPage(page).data_values("data-teste") == ["99"]


def test_copa_mold_draws_code_color_and_number_slot() -> None:
    """Com sigla e cor, vale o molde da Copa; o não permitido é largo, em duas linhas."""
    macro = _templates.env.get_template("events/label_svg.html").module.label_svg

    single = str(macro("RIO", "#FB7405", ""))
    assert 'viewBox="0 0 122 70"' in single and 'fill="#FB7405">RIO</text>' in single
    forbidden = str(macro("DO NOT USE / <NÃO USE>", "#D50100", "", True))
    assert 'viewBox="0 0 264 70"' in forbidden
    assert ">DO NOT USE</text>" in forbidden and ">&lt;NÃO USE&gt;</text>" in forbidden
    # O número fica vazio, para o JavaScript preenchê-lo.
    for drawing in (single, forbidden):
        assert re.search(r'<text data-numero=""[^>]*></text>', drawing)


def test_label_without_code_is_generic() -> None:
    """Lote sem sigla usa a etiqueta genérica, sem a arte de nenhum evento."""
    macro = _templates.env.get_template("events/label_svg.html").module.label_svg

    allowed = macro(None, None, "00731")
    assert ">PERMITIDO<" in allowed and "00731" in allowed
    assert "ANATEL" not in allowed
    assert ">NÃO PERMITIDO<" in macro(None, None, "00731", True)
    assert "ANATEL" in macro("RIO", "#FB7405", "00001")


# --- Anexos ---

PDF = b"%PDF-1.7 laudo"
JPEG = b"\xff\xd8\xff\xe0 foto"


def saved_attachment(attachment_id: int, name: str, reference: str) -> dict:
    """Linha de TaggingHandler.list_attachments."""
    return {
        "ID_TESTE_ETIQUETAGEM_ANEXO": attachment_id,
        "NO_ARQUIVO": name,
        "DE_TIPO_CONTEUDO": "application/pdf",
        "QT_TAMANHO_BYTES": 1536,
        "TX_REFERENCIA_ARQUIVO": reference,
        "DH_CRIACAO": datetime(2026, 6, 20, 22, 40, tzinfo=UTC),
    }


@pytest.fixture
def attachment_dir(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """Usa uma pasta temporária como pasta de anexos."""
    monkeypatch.setattr("src.infra.file_store.ATTACHMENTS_DIR", tmp_path)
    return tmp_path


def files_in(folder) -> list:
    """Arquivos gravados sob a pasta, em qualquer subpasta."""
    return sorted(path for path in folder.rglob("*") if path.is_file())


@pytest.mark.parametrize(
    ("uploads", "kept", "message"),
    [
        ([AttachmentUpload("virus.exe", b"MZ")], 0, "não é de um tipo aceito"),
        ([AttachmentUpload("vazio.pdf", b"")], 0, "está vazio"),
        (
            [AttachmentUpload("grande.pdf", PDF + b"0" * MAX_ATTACHMENT_BYTES)],
            0,
            "passa de 20 MB",
        ),
        ([AttachmentUpload("falso.pdf", JPEG)], 0, "não corresponde à extensão .pdf"),
        ([AttachmentUpload("foto.jpg", JPEG)], MAX_ATTACHMENTS, "até 20 anexos"),
        (
            [
                AttachmentUpload(f"{i}.pdf", PDF + b"0" * (MAX_UPLOAD_BYTES // 5))
                for i in range(5)
            ],
            0,
            "até 90 MB de anexos por vez",
        ),
    ],
    ids=["tipo", "vazio", "grande", "conteudo", "quantidade", "envio"],
)
def test_attachment_rules_refuse(uploads: list, kept: int, message: str) -> None:
    """Tipo, conteúdo, tamanho e quantidade fora das regras recusam o envio."""
    with pytest.raises(TaggingError, match=message):
        TaggingAttachments().validate(uploads, kept)


def test_attachment_rules_accept_and_clean_name() -> None:
    """Arquivos aceitos ficam com o nome sem caminho e sem controle, com a extensão."""
    long_name = "a" * 300 + ".JPG"
    files = TaggingAttachments().validate(
        [
            AttachmentUpload("C:\\Fotos\\cabine\x07.png", b"\x89PNG\r\n\x1a\n img"),
            AttachmentUpload(long_name, JPEG),
        ],
        kept=MAX_ATTACHMENTS - 2,
    )
    (first, first_suffix, _), (name, suffix, _) = files
    assert (first, first_suffix) == ("cabine.png", ".png")
    assert len(name) == 255 and name.endswith(".JPG") and suffix == ".jpg"


def test_file_store_keeps_files_inside_root(tmp_path) -> None:
    """A referência gerada fica sob a raiz; uma que saia dela é recusada."""
    store = FileStore(tmp_path)
    reference = store.save("teste-etiquetagem/2026/12", PDF, ".pdf")

    assert store.path(reference).read_bytes() == PDF
    assert files_in(tmp_path) == [store.path(reference)]
    with pytest.raises(ValueError):
        store.path("../fora.pdf")
    store.delete([reference, "../fora.pdf"])
    assert files_in(tmp_path) == []


def test_removed_attachments_must_belong_to_test() -> None:
    """Só os anexos do próprio teste podem ser marcados para exclusão."""
    assert TaggingAttachments.parse_removed(["2", "2"], {1, 2}) == (2,)
    with pytest.raises(TaggingError, match="não existe mais"):
        TaggingAttachments.parse_removed(["7"], {1, 2})


def test_save_stores_attachments(
    client: TestClient, saved: list, attachment_dir
) -> None:
    """Os arquivos vão para a pasta de anexos e o registro leva nome, tipo e tamanho."""
    select_event(client)
    response = client.post(
        FORM_URL,
        data=VALID_FORM,
        files=[
            ("attachments", ("laudo.pdf", PDF, "text/html")),
            ("attachments", ("foto.jpeg", JPEG, "image/jpeg")),
        ],
        follow_redirects=False,
    )

    assert response.status_code == 303
    (record,) = saved
    kinds = [
        (item.file_name, item.content_type, item.size_bytes)
        for item in record.attachments
    ]
    # O tipo gravado vem da extensão conferida, não do que o navegador informou.
    assert kinds == [
        ("laudo.pdf", "application/pdf", len(PDF)),
        ("foto.jpeg", "image/jpeg", len(JPEG)),
    ]
    stored_files = [attachment_dir / item.file_reference for item in record.attachments]
    assert [path.read_bytes() for path in stored_files] == [PDF, JPEG]
    # NO_PATH leva o caminho absoluto do arquivo gravado.
    paths = [item.columns(99)["NO_PATH"] for item in record.attachments]
    assert paths == [str(path) for path in stored_files]


def test_refused_attachment_asks_to_choose_again(
    client: TestClient, saved: list, attachment_dir
) -> None:
    """Com um anexo recusado, nada é gravado e a página pede para escolher de novo."""
    select_event(client)
    response = client.post(
        FORM_URL,
        data=VALID_FORM,
        files=[
            ("attachments", ("laudo.pdf", PDF, "application/pdf")),
            ("attachments", ("planilha.exe", b"MZ", "application/octet-stream")),
        ],
    )

    assert response.status_code == 400
    page = HtmlPage(response.text)
    assert "O arquivo planilha.exe não é de um tipo aceito" in page.text
    assert "Os 2 arquivos escolhidos não foram gravados" in page.text
    assert saved == [] and files_in(attachment_dir) == []


def test_database_failure_discards_stored_attachments(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, saved: list, attachment_dir
) -> None:
    """Se o banco recusar o teste, os arquivos já gravados são apagados."""

    def fail(self, record):
        assert files_in(attachment_dir)  # Os arquivos já estavam na pasta.
        raise OperationalError("indisponível")

    monkeypatch.setattr(TaggingHandler, "insert_test", fail)
    select_event(client)
    response = client.post(
        FORM_URL,
        data=VALID_FORM,
        files=[("attachments", ("laudo.pdf", PDF, "application/pdf"))],
    )

    assert response.status_code == 503
    assert files_in(attachment_dir) == []


@pytest.fixture
def with_attachments(
    monkeypatch: pytest.MonkeyPatch, stored: list, attachment_dir
) -> list:
    """Dá ao teste 99 dois anexos gravados, com os arquivos na pasta."""
    store = FileStore()
    rows = [
        saved_attachment(
            1, "laudo.pdf", store.save("teste-etiquetagem/2026/06", PDF, ".pdf")
        ),
        saved_attachment(
            2, "manual.pdf", store.save("teste-etiquetagem/2026/06", PDF, ".pdf")
        ),
    ]
    monkeypatch.setattr(
        TaggingHandler,
        "get_test",
        lambda self, test_id: {**STORED_TEST, "ANEXOS": rows},
    )
    monkeypatch.setattr(TaggingHandler, "list_attachments", lambda self, test_id: rows)
    monkeypatch.setattr(
        TaggingHandler,
        "get_attachment",
        lambda self, test_id, attachment_id: next(
            (
                {**row, "ID_EVENTO": 5}
                for row in rows
                if test_id == 99 and row["ID_TESTE_ETIQUETAGEM_ANEXO"] == attachment_id
            ),
            None,
        ),
    )
    return rows


def test_query_detail_lists_attachments_and_serves_them(
    client: TestClient, with_attachments: list
) -> None:
    """O teste mostra os anexos; o link abre o PDF no navegador com o nome original."""
    select_event(client)
    url = "/consulta/teste-e-etiquetagem/99"
    page = HtmlPage(client.get(url).text)
    assert "laudo.pdf" in page.text and "2 KB · 20/06/2026 19:40" in page.text
    assert f"{url}/anexos/1" in page.links

    response = client.get(f"{url}/anexos/1")
    assert response.status_code == 200 and response.content == PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'inline; filename="laudo.pdf"'
    assert response.headers["x-content-type-options"] == "nosniff"
    # Anexo de outro teste, ou inexistente, não é entregue.
    assert client.get("/consulta/teste-e-etiquetagem/98/anexos/1").status_code == 404
    assert client.get(f"{url}/anexos/3").status_code == 404


def test_query_edit_removes_marked_attachments_after_saving(
    client: TestClient, stored: list, with_attachments: list, attachment_dir
) -> None:
    """O anexo marcado sai do banco e da pasta; o novo se soma aos que ficam."""
    select_event(client)
    form = {
        **VALID_FORM,
        "entity_id": "3",
        "equipment_quantity": "1",
        "label_codes": ["00009"],
    }
    response = client.post(
        "/consulta/teste-e-etiquetagem/99",
        data={**form, "removed_attachment_ids": ["1"]},
        files=[("attachments", ("foto.jpg", JPEG, "image/jpeg"))],
        follow_redirects=False,
    )

    assert response.status_code == 303
    ((record, removed),) = stored
    assert removed == (1,)
    assert [item.file_name for item in record.attachments] == ["foto.jpg"]
    kept = attachment_dir / with_attachments[1]["TX_REFERENCIA_ARQUIVO"]
    assert sorted(files_in(attachment_dir)) == sorted(
        [kept, attachment_dir / record.attachments[0].file_reference]
    )
