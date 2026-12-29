"""Testes da entidade e dos responsáveis, comuns aos registros e à UTE."""

import pytest
from doubles import (
    CARLOS,
    GLOBO,
    NO_RESPONSIBLES,
    TAGGING_FORM,
    FakeRecords,
    stub,
)
from fastapi.testclient import TestClient

from src.modules.common import entity_registration
from src.modules.common.models import Entity, Responsible
from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.tagging.tagging_handler import TaggingHandler

FORM_URL = "/cadastro/teste-e-etiquetagem"
CHOSEN = {**TAGGING_FORM, "entity_id": "3", "entity_name": ""}
PERSON_FORM = {
    **TAGGING_FORM,
    "entity_profile_code": "PF",
    "entity_name": "Maria Souza",
    "entity_document_code": "529.982.247-25",
    "own_phone_code": "84 99999-0000",
    "own_email": "maria@exemplo.com",
}
MARIA = Responsible(
    "Maria Souza",
    "52998224725",
    phone_code="84 99999-0000",
    email="maria@exemplo.com",
)


def two_people(ids: list, documents: list, **changes: list) -> dict:
    """Formulário com dois responsáveis de nome Carlos."""
    return {
        **TAGGING_FORM,
        "responsible_ids": ids,
        "responsible_names": ["Carlos", "Carlos"],
        "responsible_document_codes": documents,
        "responsible_is_foreign": ["0", "0"],
        "responsible_phone_codes": ["", ""],
        "responsible_emails": ["", ""],
        **changes,
    }


# --- Regras ---


@pytest.mark.parametrize(
    ("form", "entity", "responsibles"),
    [
        (
            TAGGING_FORM,
            Entity("PJ", "Rádio Teste Ltda", "11222333000181"),
            (Responsible("João da Silva", "52998224725"),),
        ),
        # A pessoa física é a própria responsável: as listas não valem.
        (PERSON_FORM, Entity("PF", "Maria Souza", "52998224725"), (MARIA,)),
        # Os campos da entidade nova são ignorados.
        (
            CHOSEN,
            Entity("PJ", "Globo", "27865757000102", id=3),
            (Responsible("João da Silva", "52998224725"),),
        ),
        (
            {
                **TAGGING_FORM,
                "responsible_document_codes": ["AB123456"],
                "responsible_is_foreign": ["1"],
            },
            Entity("PJ", "Rádio Teste Ltda", "11222333000181"),
            (Responsible("João da Silva", "AB123456", is_foreign=True),),
        ),
        # Nome e contato são corrigidos; o documento é o do banco.
        (
            two_people(
                ["10", ""],
                ["000", "AB1"],
                responsible_names=["Carlos Alberto", "Ana"],
                responsible_is_foreign=["0", "1"],
                responsible_phone_codes=["84 98888-0000", ""],
            ),
            Entity("PJ", "Rádio Teste Ltda", "11222333000181"),
            (
                Responsible(
                    "Carlos Alberto", "52998224725", phone_code="84 98888-0000", id=10
                ),
                Responsible("Ana", "AB1", is_foreign=True),
            ),
        ),
    ],
    ids=["new", "person", "chosen", "foreign", "known_responsible"],
)
def test_entity_and_responsibles_are_built(
    team_client: TestClient,
    records: FakeRecords,
    form: dict,
    entity: Entity,
    responsibles: tuple,
) -> None:
    """A entidade nova, a escolhida e os responsáveis chegam normalizados."""
    team_client.post(FORM_URL, data=form)

    (record,) = records.inserted
    assert (record.entity, record.responsibles) == (entity, responsibles)


def test_chosen_person_sends_her_contact(
    team_client: TestClient, records: FakeRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pessoa física escolhida na busca é a responsável, com o contato informado."""
    person = {
        "ID_ENTIDADE": 4,
        "CO_PERFIL": "PF",
        "NO_ENTIDADE": "Maria Souza",
        "CO_DOCUMENTO": "52998224725",
    }
    stub(monkeypatch, ResponsibleHandler, get_entity=person)
    team_client.post(FORM_URL, data={**PERSON_FORM, "entity_id": "4"})

    (record,) = records.inserted
    assert (record.entity.id, record.responsibles) == (4, (MARIA,))


def test_represented_entity_does_not_need_new_responsibles(
    team_client: TestClient, records: FakeRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A entidade que já tem responsável no evento dispensa outro."""
    stub(monkeypatch, ResponsibleHandler, list_responsibles=[CARLOS])
    team_client.post(FORM_URL, data={**CHOSEN, **NO_RESPONSIBLES})

    assert records.inserted[0].responsibles == ()


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({**CHOSEN, "entity_id": "8"}, "não existe mais"),
        ({**TAGGING_FORM, **NO_RESPONSIBLES}, "ao menos um responsável"),
        ({**TAGGING_FORM, "responsible_phone_codes": []}, "chegaram incompletos"),
        ({**TAGGING_FORM, "responsible_emails": ["sem-arroba"]}, "e-mail válido"),
        ({**TAGGING_FORM, "responsible_ids": ["77"]}, "não existe mais"),
        (two_people(["10", "10"], ["", ""]), "Carlos foi informado duas vezes"),
        (
            two_people(["10", ""], ["", "529.982.247-25"]),
            "informado em dois responsáveis",
        ),
        ({**PERSON_FORM, "entity_document_code": ""}, "Informe o CPF de Maria Souza"),
        ({**PERSON_FORM, "own_email": "x"}, "e-mail válido para Maria Souza"),
    ],
)
def test_invalid_entity_or_responsible_is_refused(
    team_client: TestClient, records: FakeRecords, form: dict, message: str
) -> None:
    """Entidade ou responsável inválido volta ao formulário, sem gravar."""
    response = team_client.post(FORM_URL, data=form)

    assert response.status_code == 400
    assert message in response.text
    assert records.inserted == []


@pytest.mark.parametrize(
    ("changes", "message", "stored"),
    [
        (
            {"entity_document_code": "11.222.333/0001-82"},
            "O CNPJ informado é inválido",
            "11222333000182",
        ),
        (
            {"entity_profile_code": "PF", "entity_document_code": "111.111.111-11"},
            "O CPF informado é inválido",
            "11111111111",
        ),
        (
            {"responsible_document_codes": ["123"]},
            "O CPF informado é inválido",
            "123",
        ),
    ],
)
def test_document_digits_are_checked_when_enabled(
    team_client: TestClient,
    records: FakeRecords,
    monkeypatch: pytest.MonkeyPatch,
    changes: dict,
    message: str,
    stored: str,
) -> None:
    """Desligada (dados fictícios), a conferência só tira a pontuação."""
    form = {**TAGGING_FORM, **changes}
    team_client.post(FORM_URL, data=form)
    (record,) = records.inserted
    people = (record.entity, *record.responsibles)
    assert stored in {person.document_code for person in people}

    monkeypatch.setattr(entity_registration, "VALIDATE_DOCUMENT_DIGITS", True)
    response = team_client.post(FORM_URL, data=form)
    assert response.status_code == 400 and message in response.text
    assert len(records.inserted) == 1


def test_document_of_another_entity_is_refused(
    team_client: TestClient, records: FakeRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uma entidade nova não repete o CNPJ de outra: o usuário deve escolhê-la."""
    stub(monkeypatch, ResponsibleHandler, get_entity_by_document=GLOBO)
    response = team_client.post(FORM_URL, data=TAGGING_FORM)

    assert response.status_code == 400
    assert "já pertence à entidade Globo" in response.text
    assert records.inserted == []


# --- Formulário ---


# --- Buscas ---


def test_search_entities(
    team_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A busca ignora termos curtos; sem texto, traz as entidades do evento."""
    url = f"{FORM_URL}/entidades"
    in_event = {**GLOBO, "QT_RESPONSAVEIS": 2}
    stub(
        monkeypatch,
        ResponsibleHandler,
        find_entities=[GLOBO],
        list_event_entities=lambda _, event_id: [in_event] if event_id == 5 else [],
    )
    globo = {"id": 3, "profile": "PJ", "name": "Globo", "document": "27865757000102"}

    assert team_client.get(f"{url}?q=g").json() == []
    assert team_client.get(f"{url}?q=glo").json() == [globo]
    assert team_client.get(url).json() == []
    assert team_client.get(f"{url}?event_id=5").json() == [
        {**globo, "in_event": True, "responsibles": 2, "last_event": ""}
    ]


# --- Gravação ---


def test_known_people_are_updated_and_linked_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Com ID ou CPF já cadastrado, a pessoa é atualizada; senão, inserida."""
    updates: list = []
    links: list = []
    stub(
        monkeypatch,
        TaggingHandler,
        get_responsible_by_document=lambda _, document: (
            CARLOS if document == CARLOS["CO_DOCUMENTO"] else None
        ),
        _update_row=lambda _, table, data, where: updates.append(where) or 1,
        _insert_row={"ID_RESPONSAVEL": 30},
        _select_batch=[{"ID_RESPONSAVEL": 7}],
        _insert_batch=lambda _, table, rows: links.extend(rows),
    )
    people = (
        Responsible("X", id=7),
        Responsible("X", CARLOS["CO_DOCUMENTO"]),
        Responsible("X", "AB1", is_foreign=True),
    )

    TaggingHandler().link_responsibles(5, 3, people)

    assert updates == [{"ID_RESPONSAVEL": 7}, {"ID_RESPONSAVEL": 10}]
    assert [row["ID_RESPONSAVEL"] for row in links] == [10, 30]
