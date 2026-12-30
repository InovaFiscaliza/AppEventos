"""Testes dos tickets."""

from contextlib import nullcontext
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from doubles import stub
from fastapi.testclient import TestClient
from html_page import HtmlPage

from src.modules.common.models import (
    Ticket,
    TicketEmission,
    TicketFiscal,
    TicketIssue,
    TicketOperation,
)
from src.modules.events.event_handler import EventHandler
from src.modules.tickets.ticket_handler import TicketHandler

FISCAL_ID = 42
DOMAINS = {
    "priorities": {"BAIXA": "Baixa", "MEDIA": "Média", "ALTA": "Alta"},
    "statuses": {
        "CRIADA": "Criado",
        "EM_ANDAMENTO": "Em andamento",
        "RELATADO": "Relatado",
        "CONFERIDO": "Conferido",
    },
    "operations": {
        "ABERTURA_AUTOMATICA": "Abertura automática",
        "EDICAO": "Edição",
        "DEVOLUCAO": "Devolução ao fiscal",
    },
    "identifications": {"RUIDO": "Ruído"},
    "issue_types": {"BSR": "Bloqueador"},
    "record_statuses": {"PENDENTE": "Pendente", "RELATADA": "Relatada"},
}
RECORDS = {
    "emissions": [
        {
            "ID_EMISSAO_SUSPEITA": 7,
            "CO_IDENTIFICACAO": "RUIDO",
            "DE_LOCAL_REGIAO": "Portão 3",
            "CO_SITUACAO": "PENDENTE",
        }
    ],
    "issues": [
        {
            "ID_INCIDENTE": 3,
            "CO_TIPO_INCIDENTE": "BSR",
            "DE_LOCAL": "Palco",
            "CO_SITUACAO": "PENDENTE",
        }
    ],
}
CREATED = datetime(2027, 6, 1, 17, 30, tzinfo=UTC)
VALID_FORM = {
    "priority_code": "ALTA",
    "notes": " Ruído no palco ",
    "fiscal_ids": ["42"],
    "emission_ids": ["7"],
    "issue_ids": ["3"],
}


def operation(code: str, **columns: str | None) -> dict:
    """Linha de TL_TICKET como o handler a devolve."""
    return {
        "CO_OPERACAO": code,
        "CO_RESPONSAVEL": "42",
        "NO_FISCAL": "Eric",
        "DH_OPERACAO": CREATED,
        "NO_CAMPO": None,
        "TX_VALOR_ANTERIOR": None,
        "TX_VALOR_NOVO": None,
        "TX_CONTEUDO": None,
        **columns,
    }


def ticket_row(ticket_id: int = 1, status: str = "CRIADA", **columns) -> dict:
    """Ticket do evento 5 com a emissão 7, como o handler o devolve."""
    return {
        "ID_TICKET": ticket_id,
        "ID_EVENTO": 5,
        "CO_SITUACAO": status,
        "CO_PRIORIDADE": "MEDIA",
        "TX_OBSERVACAO": None,
        "DH_CRIACAO": CREATED,
        "ID_FISCAIS": [42],
        "FISCAIS": ["Eric"],
        "EMISSOES": [7],
        "INCIDENTES": [],
        "DEVOLVIDO": False,
        "HISTORICO": [operation("ABERTURA_AUTOMATICA")],
        **columns,
    }


# --- Handler ---


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui a transação, as leituras e as gravações; devolve os mocks."""
    mocks = {
        "_insert_row": Mock(return_value={"ID_TICKET": 1}),
        "_insert_batch": Mock(),
        "_update_row": Mock(return_value=1),
        "_update_batch": Mock(),
        "_delete_batch": Mock(),
        "_select_batch": Mock(return_value=[]),
    }
    stub(monkeypatch, TicketHandler, _unit_of_work=lambda _: nullcontext())
    for name, mock in mocks.items():
        monkeypatch.setattr(TicketHandler, name, mock)
    return mocks


@pytest.mark.parametrize(
    ("automatic", "code"), [(True, "ABERTURA_AUTOMATICA"), (False, "ABERTURA")]
)
def test_open_ticket_is_created_with_links_and_history(
    db: dict[str, Mock], automatic: bool, code: str
) -> None:
    """O ticket abre como criado, com os vínculos do evento e a abertura no histórico."""
    ticket = Ticket(
        5,
        fiscais=(TicketFiscal(42),),
        emissions=(TicketEmission(7),),
        issues=(TicketIssue(3),),
    )
    assert TicketHandler().open_ticket(ticket, 42, automatic=automatic) == 1

    columns = db["_insert_row"].call_args.args[1]
    assert (columns["CO_SITUACAO"], columns["CO_PRIORIDADE"]) == ("CRIADA", "MEDIA")
    rows = dict(call.args for call in db["_insert_batch"].call_args_list)
    assert rows["TB_TICKET_FISCAL"] == [{"ID_TICKET": 1, "ID_FISCAL": 42}]
    assert rows["TB_TICKET_EMISSAO_SUSPEITA"] == [
        {"ID_TICKET": 1, "ID_EMISSAO_SUSPEITA": 7, "ID_EVENTO": 5}
    ]
    assert rows["TB_TICKET_INCIDENTE"] == [
        {"ID_TICKET": 1, "ID_INCIDENTE": 3, "ID_EVENTO": 5}
    ]
    (history,) = rows["TL_TICKET"]
    assert (history["CO_OPERACAO"], history["CO_RESPONSAVEL"]) == (code, "42")


def test_delete_removes_only_untouched_tickets(db: dict[str, Mock]) -> None:
    """Com a emissão, só sai o ticket automático que ninguém tratou."""
    db["_select_batch"].side_effect = lambda table, *_, **__: {
        "TB_TICKET_EMISSAO_SUSPEITA": [{"ID_TICKET": 1}, {"ID_TICKET": 2}],
        "TL_TICKET": [{"ID_TICKET": 2}],
    }[table]

    TicketHandler().delete_untouched_tickets(7)

    filters = [call.args[1] for call in db["_delete_batch"].call_args_list]
    assert filters and all(item == {"ID_TICKET__in": [1]} for item in filters)


def test_checking_settles_records_without_other_open_ticket(
    db: dict[str, Mock],
) -> None:
    """Na conferência, o registro que está em outro ticket aberto segue pendente."""

    def select(table: str, *_, join=None, **__) -> list[dict]:
        if table == "TB_TICKET":
            return [{"ID_TICKET": 1}]
        if table != "TB_TICKET_EMISSAO_SUSPEITA":
            return []
        shared = {"ID_TICKET": 1, "ID_EMISSAO_SUSPEITA": 8}
        return [shared] if join else [{**shared, "ID_EMISSAO_SUSPEITA": 7}, shared]

    db["_select_batch"].side_effect = select

    assert TicketHandler().move_ticket(
        1,
        {"RELATADO"},
        "CONFERIDO",
        TicketOperation("CONCLUSAO_COORD", 42),
    )
    db["_update_batch"].assert_any_call(
        "TB_EMISSAO_SUSPEITA",
        {"CO_SITUACAO": "RELATADA"},
        {"ID_EMISSAO_SUSPEITA__in": [7]},
    )


def test_move_refuses_ticket_in_other_status(db: dict[str, Mock]) -> None:
    """Se o ticket já mudou de situação, nada é gravado."""
    moved = TicketHandler().move_ticket(
        1, {"CRIADA"}, "RELATADO", TicketOperation("CONCLUSAO_FISCAL", 42)
    )

    assert not moved
    db["_update_row"].assert_not_called()
    db["_insert_batch"].assert_not_called()


# --- Telas ---


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Tickets do banco falso; o teste acrescenta e altera as linhas."""
    rows = [ticket_row()]
    stub(
        monkeypatch,
        TicketHandler,
        list_tickets=rows,
        get_ticket=lambda _, ticket_id: next(
            (row for row in rows if row["ID_TICKET"] == ticket_id), None
        ),
        list_domains=DOMAINS,
        list_records=RECORDS,
    )
    stub(
        monkeypatch,
        EventHandler,
        list_team=[
            {"ID_FISCAL": 7, "NO_FISCAL": "Daniel"},
            {"ID_FISCAL": 42, "NO_FISCAL": "Eric"},
        ],
    )
    return rows


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui as gravações do TicketHandler."""
    mocks = {
        "open_ticket": Mock(return_value=1),
        "update_ticket": Mock(return_value=True),
        "move_ticket": Mock(return_value=True),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(TicketHandler, name, mock)
    return mocks


@pytest.fixture
def login(sign_in, stored: list[dict], writes: dict[str, Mock]):
    """Cria clientes no evento de trabalho 5, coordenadores dele ou não."""

    def _login(coordinates: bool = False) -> TestClient:
        events = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
        client = sign_in("fiscal", {5: coordinates}, events, FISCAL_ID)
        client.post("/contexto", data={"event_id": 5}, follow_redirects=False)
        return client

    return _login


def test_save_opens_ticket(login, writes: dict[str, Mock]) -> None:
    """Um fiscal da equipe abre um ticket com emissão e incidente."""
    response = login().post("/tickets/novo", data=VALID_FORM, follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (303, "1")
    writes["open_ticket"].assert_called_once_with(
        Ticket(
            5,
            "ALTA",
            "Ruído no palco",
            (TicketFiscal(42),),
            (TicketEmission(7),),
            (TicketIssue(3),),
        ),
        FISCAL_ID,
        automatic=False,
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"priority_code": "URGENTE"}, "Escolha a prioridade do ticket."),
        ({"emission_ids": ["99"]}, "Só registros do evento podem ser vinculados"),
        ({"issue_ids": ["abc"]}, "Só registros do evento podem ser vinculados"),
        (
            {"notes": " ", "emission_ids": [], "issue_ids": []},
            "Descreva o problema ou vincule uma emissão ou um incidente.",
        ),
        ({"fiscal_ids": []}, "Informe ao menos um fiscal envolvido."),
        ({"fiscal_ids": ["99"]}, "Só fiscais da equipe do evento podem participar."),
    ],
)
def test_save_rejects_invalid_data(
    login, writes: dict[str, Mock], changes: dict, message: str
) -> None:
    """Cada regra violada volta ao formulário com a mensagem, sem gravar."""
    response = login().post("/tickets/novo", data={**VALID_FORM, **changes})

    assert response.status_code == 400
    assert message in response.text
    writes["open_ticket"].assert_not_called()


def test_edit_records_only_changed_fields(login, writes: dict[str, Mock]) -> None:
    """A edição registra o valor anterior e o novo só do que mudou."""
    form = {"priority_code": "ALTA", "fiscal_ids": ["42", "7"], "emission_ids": ["7"]}
    client = login()
    assert client.post("/tickets/1", data=form, follow_redirects=False).is_redirect

    _, _, operations = writes["update_ticket"].call_args.args
    assert [
        (item.field_name, item.previous_value, item.new_value) for item in operations
    ] == [("CO_PRIORIDADE", "MEDIA", "ALTA"), ("ID_FISCAL", "42", "7, 42")]


def test_detail_of_other_event_is_not_found(login, stored: list[dict]) -> None:
    """Um ticket de outro evento não é aberto."""
    stored[0]["ID_EVENTO"] = 6

    assert login().get("/tickets/1").status_code == 404


# --- Tratamento ---


@pytest.mark.parametrize(
    ("status", "coordinates", "expected"),
    [
        ("CRIADA", False, {"Registrar andamento", "Relatar"}),
        ("EM_ANDAMENTO", False, {"Registrar andamento", "Relatar"}),
        ("EM_ANDAMENTO", True, {"Registrar andamento", "Relatar"}),
        ("RELATADO", False, {"Registrar andamento"}),
        (
            "RELATADO",
            True,
            {"Registrar andamento", "Devolver ao fiscal", "Conferir"},
        ),
        ("CONFERIDO", True, set()),
    ],
)
def test_detail_offers_actions_of_the_status(
    login, stored: list[dict], status: str, coordinates: bool, expected: set[str]
) -> None:
    """Cada situação oferece as próprias operações, conforme o papel no evento."""
    stored[0]["CO_SITUACAO"] = status
    page = HtmlPage(login(coordinates).get("/tickets/1").text)

    offered = {
        "Registrar andamento",
        "Relatar",
        "Devolver ao fiscal",
        "Conferir",
    } & set(page.buttons)
    assert offered == expected
    # A edição acompanha o ticket que ainda está com os fiscais.
    assert ("Editar ticket" in page.link_targets) == ("Relatar" in expected)


def test_outsider_reads_but_does_not_treat(login, sign_in, stored: list[dict]) -> None:
    """Quem não é da equipe acompanha os tickets, sem abrir, editar ou relatar."""
    stored[:] = [ticket_row(1)]
    login()
    events = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
    outsider = sign_in("fiscal", {}, events, FISCAL_ID)
    outsider.post("/contexto", data={"event_id": 5}, follow_redirects=False)

    listing = HtmlPage(outsider.get("/tickets").text)
    assert "/tickets/1" in listing.links and "/tickets/novo" not in listing.links
    page = HtmlPage(outsider.get("/tickets/1?edit=1").text)
    assert "Histórico" in page.text and "Tratamento" not in page.text
    assert "Editar ticket" not in page.link_targets
    assert "priority_code" not in page.fields


@pytest.mark.parametrize(
    ("action", "status", "coordinates", "new_status"),
    [
        ("registrar", "CRIADA", False, "EM_ANDAMENTO"),
        ("registrar", "EM_ANDAMENTO", False, None),
        ("registrar", "RELATADO", False, None),
        ("relatar", "CRIADA", False, "RELATADO"),
        ("relatar", "EM_ANDAMENTO", False, "RELATADO"),
        ("conferir", "RELATADO", True, "CONFERIDO"),
        ("devolver", "RELATADO", True, "EM_ANDAMENTO"),
    ],
)
def test_action_moves_ticket(
    login,
    stored: list[dict],
    writes: dict[str, Mock],
    action: str,
    status: str,
    coordinates: bool,
    new_status: str | None,
) -> None:
    """Cada operação leva à situação dela e guarda o texto no histórico."""
    stored[0]["CO_SITUACAO"] = status
    response = login(coordinates).post(
        f"/tickets/1/{action}", data={"content": " Medido "}, follow_redirects=False
    )

    assert (response.status_code, response.headers["location"]) == (303, "../1")
    ticket_id, allowed, moved_to, recorded = writes["move_ticket"].call_args.args
    assert (ticket_id, allowed, moved_to) == (1, {status}, new_status)
    assert (recorded.content, recorded.author_id) == ("Medido", FISCAL_ID)
    # Só a mudança de situação guarda o valor anterior.
    assert recorded.previous_value == (status if new_status else None)


@pytest.mark.parametrize(
    ("action", "status", "message"),
    [
        ("registrar", "CRIADA", "Escreva o andamento."),
        ("relatar", "EM_ANDAMENTO", "Descreva a providência tomada."),
        ("devolver", "RELATADO", "Informe o motivo da devolução."),
    ],
)
def test_action_needs_text(
    login,
    stored: list[dict],
    writes: dict[str, Mock],
    action: str,
    status: str,
    message: str,
) -> None:
    """Sem o texto obrigatório, o ticket não muda e a página explica."""
    stored[0]["CO_SITUACAO"] = status
    response = login(True).post(f"/tickets/1/{action}", data={"content": "  "})

    assert response.status_code == 400
    assert message in response.text
    writes["move_ticket"].assert_not_called()


def test_action_out_of_order_is_refused(login, writes: dict[str, Mock]) -> None:
    """Um ticket não é conferido sem o relato do fiscal."""
    response = login(True).post("/tickets/1/conferir", data={"content": "Ok"})

    assert response.status_code == 400
    assert "O ticket mudou de situação." in response.text
    writes["move_ticket"].assert_not_called()
