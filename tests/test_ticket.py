"""Testes dos tickets."""

import re
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from doubles import files_in, stub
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
from src.modules.tickets.models import TicketAttachment
from src.modules.tickets.ticket_handler import TicketHandler

FISCAL_ID = 42
DOMAINS = {
    "priorities": {"BAIXA": "Baixa", "MEDIA": "Média", "ALTA": "Alta"},
    "statuses": {
        "CRIADA": "Pendente",
        "EM_ANDAMENTO": "Em andamento",
        "RELATADO": "Relatado",
        "CONFERIDO": "Concluído",
    },
    "operations": {
        "ABERTURA_AUTOMATICA": "Abertura automática",
        "EDICAO": "Edição",
        "RELATO": "Comentário",
        "DEVOLUCAO": "Devolução aos fiscais",
        "REABERTURA": "Reabertura",
    },
    "identifications": {"RUIDO": "Ruído"},
    "issue_types": {"BSR": "Bloqueador"},
    "record_statuses": {"PENDENTE": "Pendente", "RELATADA": "Concluída"},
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
PDF = b"%PDF-1.7 laudo"
TREATMENT_URL = "/tickets/1/tratamento"
CREATED = datetime(2027, 6, 1, 17, 30, tzinfo=UTC)
# Anexo enviado com a operação 2 do histórico.
ATTACHMENT = {
    "ID_TICKET_ANEXO": 4,
    "ID_MOVIMENTACAO_TICKET": 2,
    "NO_ARQUIVO": "laudo.pdf",
    "DE_TIPO_CONTEUDO": "application/pdf",
    "QT_TAMANHO_BYTES": 14,
    "TX_REFERENCIA_ARQUIVO": "ticket/2027/06/a.pdf",
    "DH_CRIACAO": CREATED,
}
VALID_FORM = {
    "priority_code": "ALTA",
    "notes": " Ruído no palco ",
    "fiscal_ids": ["42"],
    "emission_ids": ["7"],
    "issue_ids": ["3"],
}


def operation(code: str, **columns: object) -> dict:
    """Linha de TL_TICKET como o handler a devolve."""
    return {
        "ID_MOVIMENTACAO_TICKET": 1,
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
        "RETORNO": None,
        "ANEXOS": [],
        "HISTORICO": [operation("ABERTURA_AUTOMATICA")],
        **columns,
    }


# --- Handler ---


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui a transação, as leituras e as gravações; devolve os mocks."""
    mocks = {
        "_insert_row": Mock(return_value={"ID_TICKET": 1, "ID_MOVIMENTACAO_TICKET": 9}),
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
    """O ticket abre pendente, com os vínculos do evento e a abertura no histórico."""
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


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ({1: "CONFERIDO"}, "RELATADA"),
        ({1: "CONFERIDO", 2: "CONFERIDO"}, "RELATADA"),
        ({1: "CONFERIDO", 2: "RELATADO"}, "PENDENTE"),
        ({1: "EM_ANDAMENTO", 2: "CONFERIDO"}, "PENDENTE"),
    ],
    ids=["concluido", "todos_concluidos", "outro_aberto", "reaberto"],
)
def test_record_follows_its_tickets(
    db: dict[str, Mock], statuses: dict[int, str], expected: str
) -> None:
    """O registro só fica concluído com todos os tickets dele concluídos."""

    def select(table: str, *_, join=None, **__) -> list[dict]:
        if table == "TB_TICKET":
            return [{"ID_TICKET": 1}]
        if table != "TB_TICKET_EMISSAO_SUSPEITA":
            return []
        if join is None:
            return [{"ID_TICKET": 1, "ID_EMISSAO_SUSPEITA": 7}]
        return [
            {"ID_EMISSAO_SUSPEITA": 7, "CO_SITUACAO": status}
            for status in statuses.values()
        ]

    db["_select_batch"].side_effect = select

    assert TicketHandler().move_ticket(
        1, "RELATADO", statuses[1], [TicketOperation("CONCLUSAO_COORD", 42)]
    )
    db["_update_batch"].assert_called_once_with(
        "TB_EMISSAO_SUSPEITA",
        {"CO_SITUACAO": expected},
        {"ID_EMISSAO_SUSPEITA__in": [7]},
    )


def test_attachment_keeps_the_operation_that_sent_it(db: dict[str, Mock]) -> None:
    """O anexo aponta para a linha do histórico com que foi enviado."""
    db["_select_batch"].return_value = [{"ID_TICKET": 1}]
    sent = TicketAttachment("foto.jpg", "image/jpeg", 10, "ticket/x.jpg", "/x.jpg")

    TicketHandler().move_ticket(
        1, "EM_ANDAMENTO", None, [TicketOperation("RELATO", 42)], [sent]
    )

    rows = dict(call.args for call in db["_insert_batch"].call_args_list)
    (row,) = rows["TB_TICKET_ANEXO"]
    assert (row["ID_TICKET"], row["ID_MOVIMENTACAO_TICKET"]) == (1, 9)


def test_move_refuses_ticket_in_other_status(db: dict[str, Mock]) -> None:
    """Se o ticket já mudou de situação, nada é gravado."""
    moved = TicketHandler().move_ticket(
        1, "CRIADA", "RELATADO", [TicketOperation("CONCLUSAO_FISCAL", 42)]
    )

    assert not moved
    for write in ("_insert_row", "_update_row", "_insert_batch"):
        db[write].assert_not_called()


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
        ("CRIADA", False, ["comentar", "relatar"]),
        ("EM_ANDAMENTO", False, ["comentar", "relatar"]),
        ("EM_ANDAMENTO", True, ["comentar", "concluir"]),
        ("RELATADO", False, ["comentar"]),
        ("RELATADO", True, ["comentar", "devolver", "concluir"]),
        ("CONFERIDO", False, ["reabrir"]),
        ("CONFERIDO", True, ["reabrir"]),
    ],
)
def test_detail_offers_actions_of_the_status(
    login, stored: list[dict], status: str, coordinates: bool, expected: list[str]
) -> None:
    """Cada situação oferece as próprias operações, conforme o papel no evento."""
    stored[0]["CO_SITUACAO"] = status
    text = login(coordinates).get("/tickets/1").text

    assert re.findall(r'name="action" value="(\w+)"', text) == expected
    # A edição acompanha o ticket que ainda está com os fiscais.
    can_edit = status in {"CRIADA", "EM_ANDAMENTO"}
    assert ("Editar ticket" in HtmlPage(text).link_targets) == can_edit


def test_outsider_reads_but_does_not_treat(
    login, sign_in, stored: list[dict], attachment_dir: Path
) -> None:
    """Quem não é da equipe acompanha os tickets e abre os anexos, sem tratar."""
    stored[0]["ANEXOS"] = [ATTACHMENT]
    login()
    events = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
    outsider = sign_in("fiscal", {}, events, FISCAL_ID)
    outsider.post("/contexto", data={"event_id": 5}, follow_redirects=False)

    listing = HtmlPage(outsider.get("/tickets").text)
    assert "/tickets/1" in listing.links and "/tickets/novo" not in listing.links
    page = HtmlPage(outsider.get("/tickets/1?edit=1").text)
    assert "Histórico" in page.text and "action" not in page.fields
    assert "/tickets/1/anexos/4" in page.links
    assert "Editar ticket" not in page.link_targets
    assert "priority_code" not in page.fields


@pytest.mark.parametrize(
    ("action", "status", "coordinates", "new_status"),
    [
        ("comentar", "CRIADA", False, "EM_ANDAMENTO"),
        ("comentar", "EM_ANDAMENTO", False, None),
        ("comentar", "RELATADO", False, None),
        ("relatar", "CRIADA", False, "RELATADO"),
        ("relatar", "EM_ANDAMENTO", False, "RELATADO"),
        ("devolver", "RELATADO", True, "EM_ANDAMENTO"),
        ("concluir", "EM_ANDAMENTO", True, "CONFERIDO"),
        ("concluir", "RELATADO", True, "CONFERIDO"),
        ("reabrir", "CONFERIDO", False, "EM_ANDAMENTO"),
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
        TREATMENT_URL,
        data={"action": action, "content": " Medido "},
        follow_redirects=False,
    )

    assert (response.status_code, response.headers["location"]) == (303, "../1")
    ticket_id, seen, moved_to, (recorded,), *_ = writes["move_ticket"].call_args.args
    assert (ticket_id, seen, moved_to) == (1, status, new_status)
    assert (recorded.content, recorded.author_id) == ("Medido", FISCAL_ID)
    # Só a mudança de situação guarda o valor anterior.
    assert recorded.previous_value == (status if new_status else None)


@pytest.mark.parametrize(
    ("action", "status", "message"),
    [
        ("", "CRIADA", "Escolha o que você quer fazer."),
        ("comentar", "CRIADA", "Escreva um comentário ou anexe um arquivo."),
        ("relatar", "EM_ANDAMENTO", "Descreva a providência tomada."),
        ("devolver", "RELATADO", "Informe o motivo da devolução."),
        ("concluir", "EM_ANDAMENTO", "Descreva a providência tomada."),
        ("reabrir", "CONFERIDO", "Informe o motivo da reabertura."),
        ("devolver", "CRIADA", "O ticket mudou de situação."),
        ("comentar", "CONFERIDO", "O ticket mudou de situação."),
    ],
)
def test_action_is_refused(
    login,
    stored: list[dict],
    writes: dict[str, Mock],
    action: str,
    status: str,
    message: str,
) -> None:
    """Sem o texto, ou fora da situação dela, a operação não muda o ticket."""
    stored[0]["CO_SITUACAO"] = status
    response = login(True).post(TREATMENT_URL, data={"action": action, "content": "  "})

    assert response.status_code == 400
    assert message in response.text
    writes["move_ticket"].assert_not_called()


def test_coordinator_concludes_a_reported_ticket_without_text(
    login, stored: list[dict], writes: dict[str, Mock]
) -> None:
    """O fiscal já descreveu a providência; o coordenador só conclui."""
    stored[0]["CO_SITUACAO"] = "RELATADO"
    login(True).post(TREATMENT_URL, data={"action": "concluir"})

    writes["move_ticket"].assert_called_once()


# --- Anexos ---


def test_comment_sends_and_removes_evidence(
    login, stored: list[dict], writes: dict[str, Mock], attachment_dir: Path
) -> None:
    """Um arquivo dispensa o texto; o excluído sai da pasta e fica no histórico."""
    stored[0]["ANEXOS"] = [ATTACHMENT]
    old = attachment_dir / ATTACHMENT["TX_REFERENCIA_ARQUIVO"]
    old.parent.mkdir(parents=True)
    old.write_bytes(PDF)

    response = login().post(
        TREATMENT_URL,
        data={"action": "comentar", "removed_attachment_ids": ["4"]},
        files=[("attachments", ("novo.pdf", PDF, "application/pdf"))],
        follow_redirects=False,
    )

    assert response.status_code == 303
    *_, operations, stored_files, removed = writes["move_ticket"].call_args.args
    assert [item.code for item in operations] == ["RELATO", "EDICAO"]
    assert operations[1].previous_value == "laudo.pdf"
    assert [item.file_name for item in stored_files] == ["novo.pdf"]
    assert removed == (4,) and not old.exists()
    assert len(files_in(attachment_dir)) == 1


def test_refused_move_leaves_no_file(
    login, writes: dict[str, Mock], attachment_dir: Path
) -> None:
    """Se outra pessoa já mudou o ticket, os arquivos do envio não ficam."""
    writes["move_ticket"].return_value = False
    response = login().post(
        TREATMENT_URL,
        data={"action": "comentar"},
        files=[("attachments", ("novo.pdf", PDF, "application/pdf"))],
    )

    assert response.status_code == 400
    assert "O arquivo escolhido não foi gravado" in HtmlPage(response.text).text
    assert files_in(attachment_dir) == []


@pytest.mark.parametrize(("event_id", "status"), [(5, 200), (6, 404)])
def test_attachment_opens_only_in_its_event(
    login,
    monkeypatch: pytest.MonkeyPatch,
    attachment_dir: Path,
    event_id: int,
    status: int,
) -> None:
    """O arquivo abre no evento do ticket e não existe para os outros."""
    path = attachment_dir / ATTACHMENT["TX_REFERENCIA_ARQUIVO"]
    path.parent.mkdir(parents=True)
    path.write_bytes(PDF)
    row = {**ATTACHMENT, "ID_EVENTO": event_id}
    stub(monkeypatch, TicketHandler, get_attachment=row)

    assert login().get("/tickets/1/anexos/4").status_code == status


# --- Histórico ---


def test_reopened_ticket_shows_reason_and_evidence(login, stored: list[dict]) -> None:
    """O reaberto vem primeiro, com o motivo, e o anexo aparece onde foi enviado."""
    history = [
        operation("REABERTURA", ID_MOVIMENTACAO_TICKET=3, TX_CONTEUDO="Voltou"),
        operation("RELATO", ID_MOVIMENTACAO_TICKET=2, TX_CONTEUDO="Medido"),
        operation("ABERTURA_AUTOMATICA"),
    ]
    stored[0] = ticket_row(
        status="EM_ANDAMENTO",
        RETORNO="REABERTURA",
        HISTORICO=history,
        ANEXOS=[ATTACHMENT],
    )
    stored.append(ticket_row(2, CO_PRIORIDADE="ALTA"))
    client = login()

    listing = client.get("/tickets").text
    assert listing.index("Ticket 1 ·") < listing.index("Ticket 2 ·")
    text = HtmlPage(client.get("/tickets/1").text).text
    assert "Reaberto Voltou" in text
    assert "Medido laudo.pdf Abertura automática" in text
