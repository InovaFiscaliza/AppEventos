"""Testes dos tickets."""

from contextlib import nullcontext
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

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
        "PENDENTE": "Pendente",
        "CONCLUIDA_FISCAL": "Concluída Pelo Fiscal",
        "CONCLUIDA_COORD": "Concluída Pelo Coordenador",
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


def ticket_row(ticket_id: int = 1, status: str = "PENDENTE", **columns) -> dict:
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
    monkeypatch.setattr(TicketHandler, "_unit_of_work", lambda _: nullcontext())
    for name, mock in mocks.items():
        monkeypatch.setattr(TicketHandler, name, mock)
    return mocks


@pytest.mark.parametrize(
    ("automatic", "code"), [(True, "ABERTURA_AUTOMATICA"), (False, "ABERTURA")]
)
def test_open_ticket_is_pending_with_links_and_history(
    db: dict[str, Mock], automatic: bool, code: str
) -> None:
    """O ticket abre pendente, com os vínculos do evento e a abertura no histórico."""
    ticket = Ticket(
        5,
        fiscais=(TicketFiscal(42),),
        emissions=(TicketEmission(7),),
        issues=(TicketIssue(3),),
    )
    assert TicketHandler().open_ticket(ticket, 42, automatic=automatic) == 1

    columns = db["_insert_row"].call_args.args[1]
    assert (columns["CO_SITUACAO"], columns["CO_PRIORIDADE"]) == ("PENDENTE", "MEDIA")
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


def test_closing_settles_records_without_other_open_ticket(
    db: dict[str, Mock],
) -> None:
    """No encerramento, o registro que está em outro ticket aberto segue pendente."""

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
        {"CONCLUIDA_FISCAL"},
        "CONCLUIDA_COORD",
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
        1, {"PENDENTE"}, "CONCLUIDA_FISCAL", TicketOperation("CONCLUSAO_FISCAL", 42)
    )

    assert not moved
    db["_update_row"].assert_not_called()
    db["_insert_batch"].assert_not_called()


def test_history_accepts_operation_without_author(db: dict[str, Mock]) -> None:
    """Uma operação do sistema, sem fiscal, não impede a leitura do ticket."""
    rows = {
        "TB_TICKET": [{"ID_TICKET": 1, "CO_SITUACAO": "PENDENTE"}],
        "TL_TICKET": [{"ID_TICKET": 1, "CO_RESPONSAVEL": None}],
    }
    db["_select_batch"].side_effect = lambda table, *_, **__: rows.get(table, [])

    assert TicketHandler().get_ticket(1)["HISTORICO"][0]["NO_FISCAL"] is None


# --- Telas ---


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Tickets do banco falso; o teste acrescenta e altera as linhas."""
    rows = [ticket_row()]
    monkeypatch.setattr(TicketHandler, "list_tickets", lambda *_: rows)
    monkeypatch.setattr(
        TicketHandler,
        "get_ticket",
        lambda _, ticket_id: next(
            (row for row in rows if row["ID_TICKET"] == ticket_id), None
        ),
    )
    monkeypatch.setattr(TicketHandler, "list_domains", lambda _: DOMAINS)
    monkeypatch.setattr(TicketHandler, "list_records", lambda *_: RECORDS)
    monkeypatch.setattr(
        EventHandler,
        "list_team",
        lambda *_: [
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


def test_list_shows_returned_and_urgent_first(login, stored: list[dict]) -> None:
    """Devolvidos vêm antes, com destaque; os encerrados ficam no fim."""
    stored[:] = [
        ticket_row(4, "CONCLUIDA_COORD", CO_PRIORIDADE="ALTA"),
        ticket_row(3),
        ticket_row(2, CO_PRIORIDADE="ALTA"),
        ticket_row(1, CO_PRIORIDADE="BAIXA", DEVOLVIDO=True),
    ]
    page = HtmlPage(login().get("/tickets").text)

    positions = [page.text.index(f"Ticket {number} ·") for number in (1, 2, 3, 4)]
    assert positions == sorted(positions)
    assert page.text.count("Devolvido") == 1
    assert "Emissão 7 · Ruído · Portão 3" in page.text


def test_list_reports_database_failure(login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Se o banco falhar, a página avisa em vez de parecer vazia."""
    monkeypatch.setattr(
        TicketHandler, "list_tickets", Mock(side_effect=OperationalError("fora do ar"))
    )
    assert "Não foi possível consultar os tickets" in login().get("/tickets").text


def test_new_form_starts_with_session_fiscal(login) -> None:
    """O formulário novo traz os registros do evento e quem abre já marcado."""
    page = HtmlPage(login().get("/tickets/novo").text)

    assert page.fields["fiscal_ids"] == [str(FISCAL_ID)]
    assert page.fields["priority_code"] == ["MEDIA"]
    assert "Incidente 3 · Bloqueador · Palco" in page.text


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


def test_edit_without_change_records_nothing(login, writes: dict[str, Mock]) -> None:
    """Salvar sem mudar nada não gera histórico."""
    form = {"priority_code": "MEDIA", "fiscal_ids": ["42"], "emission_ids": ["7"]}
    login().post("/tickets/1", data=form, follow_redirects=False)

    writes["update_ticket"].assert_not_called()


def test_detail_of_other_event_is_not_found(login, stored: list[dict]) -> None:
    """Um ticket de outro evento não é aberto."""
    stored[0]["ID_EVENTO"] = 6

    assert login().get("/tickets/1").status_code == 404


# --- Tratamento ---


@pytest.mark.parametrize(
    ("status", "coordinates", "expected"),
    [
        ("PENDENTE", False, {"Registrar relato", "Concluir"}),
        ("PENDENTE", True, {"Registrar relato", "Concluir"}),
        ("CONCLUIDA_FISCAL", False, {"Registrar relato"}),
        (
            "CONCLUIDA_FISCAL",
            True,
            {"Registrar relato", "Devolver ao fiscal", "Encerrar ticket"},
        ),
        ("CONCLUIDA_COORD", True, set()),
    ],
)
def test_detail_offers_actions_of_the_status(
    login, stored: list[dict], status: str, coordinates: bool, expected: set[str]
) -> None:
    """Cada situação oferece as próprias operações, conforme o papel no evento."""
    stored[0]["CO_SITUACAO"] = status
    page = HtmlPage(login(coordinates).get("/tickets/1").text)

    offered = {
        "Registrar relato",
        "Concluir",
        "Devolver ao fiscal",
        "Encerrar ticket",
    } & set(page.buttons)
    assert offered == expected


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


def test_detail_links_to_the_records(login, stored: list[dict]) -> None:
    """Do ticket se chega à emissão e ao incidente vinculados."""
    stored[0]["INCIDENTES"] = [3]
    page = HtmlPage(login().get("/tickets/1").text)

    assert {"/consulta/emissao-suspeita/7", "/consulta/incidente/3"} <= page.links


def test_detail_shows_return_reason_and_history(login, stored: list[dict]) -> None:
    """O fiscal lê o motivo da devolução e as mudanças por extenso."""
    stored[0].update(
        DEVOLVIDO=True,
        HISTORICO=[
            operation("DEVOLUCAO", TX_CONTEUDO="Faltou a medição"),
            operation(
                "EDICAO",
                NO_CAMPO="ID_FISCAL",
                TX_VALOR_ANTERIOR="42",
                TX_VALOR_NOVO="7, 42",
            ),
        ],
    )
    page = HtmlPage(login().get("/tickets/1").text)

    assert "Devolvido pelo coordenador Faltou a medição" in page.text
    assert "Fiscais: Eric → Daniel, Eric" in page.text
    # 17h30 UTC, exibido no horário de Brasília.
    assert "01/06/2027 14:30" in page.text


@pytest.mark.parametrize(
    ("action", "status", "coordinates", "new_status"),
    [
        ("relatar", "PENDENTE", False, None),
        ("concluir", "PENDENTE", False, "CONCLUIDA_FISCAL"),
        ("encerrar", "CONCLUIDA_FISCAL", True, "CONCLUIDA_COORD"),
        ("devolver", "CONCLUIDA_FISCAL", True, "PENDENTE"),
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


@pytest.mark.parametrize(
    ("action", "status", "message"),
    [
        ("relatar", "PENDENTE", "Escreva o relato."),
        ("concluir", "PENDENTE", "Descreva a providência tomada."),
        ("devolver", "CONCLUIDA_FISCAL", "Informe o motivo da devolução."),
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
    """Um ticket pendente não é encerrado sem a conclusão do fiscal."""
    response = login(True).post("/tickets/1/encerrar", data={"content": "Ok"})

    assert response.status_code == 400
    assert "O ticket mudou de situação." in response.text
    writes["move_ticket"].assert_not_called()
