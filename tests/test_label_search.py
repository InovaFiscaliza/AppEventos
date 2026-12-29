"""Testes da consulta de etiqueta: de qual equipamento é o número visto em campo."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage

from src.modules.events.event_handler import EventHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_search import LabelSearch
from src.modules.tagging.models import LabelBatch, TaggingError
from src.modules.tagging.tagging_handler import TaggingHandler

URL = "/consulta/etiqueta"
EVENTS = [
    {"ID_EVENTO": 5, "NO_EVENTO": "Copa - Salvador"},
    {"ID_EVENTO": 6, "NO_EVENTO": "Copa - Recife"},
]
# Salvador e Recife repetem a numeração com prefixos diferentes.
SALVADOR = LabelBatch(3, 5, "UM_LOCAL", 1, 500, "SAL", id=1)
RECIFE = LabelBatch(3, 6, "UM_LOCAL", 1, 900, "REC", id=2, event_name="Copa - Recife")
TODOS = LabelBatch(3, None, "TODOS", 17001, 21000, "ALL", id=3)
PROIBIDO = LabelBatch(3, None, "NAO_PERMITIDO", 21001, 25000, "DO NOT USE", id=4)
BATCHES = [RECIFE, SALVADOR, TODOS, PROIBIDO]


def stored_test(test_id: int, event_id: int, **changes: object) -> dict:
    """Resultado de TaggingHandler.get_test."""
    return {
        "ID_TESTE_ETIQUETAGEM": test_id,
        "ID_EVENTO": event_id,
        "CO_TIPO_EQUIPAMENTO": "ROTEADOR",
        "DE_TIPO_EQUIPAMENTO": "Roteador",
        "ENTIDADE": {"NO_ENTIDADE": "Globo"},
        "DE_LOCAL": "Cabine 01",
        "IC_EQUIPAMENTO_HOMOLOGADO": 1,
        "QT_EQUIPAMENTO": 2,
        "TX_OBSERVACAO": {
            "codHomologacao": "01234-20-01234",
            "textObservacao": "TP-Link Archer C6",
        },
        "DH_CRIACAO": datetime(2026, 6, 20, 22, 30, tzinfo=UTC),
        "ETIQUETAS": ["00015", "00016"],
        "FISCAIS": [42],
        "ANEXOS": [
            {
                "ID_TESTE_ETIQUETAGEM_ANEXO": attachment_id,
                "NO_ARQUIVO": name,
                "DE_TIPO_CONTEUDO": kind,
                "QT_TAMANHO_BYTES": 10,
                "DH_CRIACAO": datetime(2026, 6, 20, 22, 30, tzinfo=UTC),
            }
            for attachment_id, name, kind in (
                (1, "frente.jpg", "image/jpeg"),
                (2, "laudo.pdf", "application/pdf"),
            )
        ],
        **changes,
    }


TESTS = {
    91: stored_test(91, 5),
    92: stored_test(92, 6),
    93: stored_test(93, 6),
    94: stored_test(94, 5, QT_EQUIPAMENTO=1, TX_OBSERVACAO=None),
}
USED = [
    {"ID_LOTE_ETIQUETA": batch, "CO_ETIQUETA": code, "ID_TESTE_ETIQUETAGEM": test_id}
    # O código é o texto digitado no teste, com ou sem zeros à esquerda.
    for batch, code, test_id in (
        (1, "15", 91),
        (2, "00700", 92),
        (3, "17001", 93),
        (4, "21001", 94),
    )
]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, sign_in) -> TestClient:
    """Fiscal de fora da equipe, com o evento de Salvador escolhido."""
    monkeypatch.setattr(EventHandler, "get_event", lambda *_: {"ID_GRUPO_EVENTO": 3})
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: BATCHES)
    monkeypatch.setattr(
        TaggingHandler,
        "list_used_labels",
        lambda _, ids, __: [row for row in USED if row["ID_LOTE_ETIQUETA"] in ids],
    )
    monkeypatch.setattr(TaggingHandler, "get_test", lambda _, i: TESTS[i])
    monkeypatch.setattr(TaggingHandler, "list_fiscal_names", lambda *_: ["Ana Lima"])
    client = sign_in("fiscal", {}, EVENTS)
    client.post("/contexto", data={"event_id": 5})
    return client


# --- Regras ---


@pytest.mark.parametrize(
    ("text", "chosen", "expected"),
    [
        ("00123", "", ("", 123)),
        (" 123 ", "SAL", ("SAL", 123)),
        ("SAL 00123", "REC", ("SAL", 123)),
        ("do-not-use-21001", "", ("do-not-use", 21001)),
        ("COPA26 00123", "", ("COPA26", 123)),
    ],
)
def test_reads_prefix_and_number(text: str, chosen: str, expected: tuple) -> None:
    """O número vem com ou sem o prefixo, e o digitado vence o da lista."""
    assert LabelSearch.parse(text, chosen) == expected


@pytest.mark.parametrize("text", ["SAL", "", "123 A", "12345678901²"])
def test_refuses_text_without_number(text: str) -> None:
    """Sem um número no fim, não há o que procurar."""
    with pytest.raises(TaggingError, match="Informe o número da etiqueta"):
        LabelSearch.parse(text)


@pytest.mark.parametrize(
    ("acronym", "number", "expected"),
    [
        ("", 15, [SALVADOR]),  # Recife também tem a 15, mas não vale aqui
        ("sal", 15, [SALVADOR]),
        ("REC", 15, []),
        ("", 700, []),
        ("", 17001, [TODOS]),
        ("Do-not use", 21001, [PROIBIDO]),
        ("SAL", 700, []),
        ("", 99999, []),
    ],
)
def test_finds_batches(acronym: str, number: int, expected: list) -> None:
    """Só valem as etiquetas do evento e as de todo o grupo, nunca as de outra sede."""
    assert LabelSearch.find_batches(BATCHES, acronym, number, 5) == expected


# --- Página ---


def test_registered_label_shows_its_equipment(client: TestClient) -> None:
    """A etiqueta diz o equipamento, quem testou, quando, e leva ao teste."""
    page = HtmlPage(client.get(URL, params={"number": "00015", "acronym": "SAL"}).text)

    for snippet in (
        "SAL 00015",
        "Etiqueta registrada",
        "Roteador",
        "Globo",
        "Cabine 01",
        "01234-20-01234",
        "TP-Link Archer C6",
        "2 equipamentos: 00015, 00016",
        "20/06/2026 às 19:30",
        "Ana Lima",
    ):
        assert snippet in page.text
    detail = "/consulta/teste-e-etiquetagem/91"
    assert page.link_targets["Ver o teste completo"] == detail
    # Só as imagens viram foto; o laudo fica no teste.
    assert f"{detail}/anexos/1" in page.links and f"{detail}/anexos/2" not in page.links
    assert page.fields["number"] == ["00015"] and page.fields["acronym"] == ["SAL"]


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("SAL 16", "Sem teste registrado"),
        ("REC 16", "Etiqueta não encontrada"),
        ("17001", "Registrada em outro evento"),
        ("21001", "Equipamento não permitido"),
        ("21002", "Etiqueta de uso não permitido"),
        ("99999", "Etiqueta não encontrada"),
        ("SAL 700", "Etiqueta não encontrada"),
        ("SAL", "Informe o número da etiqueta"),
        ("15", "Etiqueta registrada"),
    ],
)
def test_answers_each_situation(client: TestClient, number: str, expected: str) -> None:
    """Cada situação da etiqueta tem uma resposta própria."""
    assert expected in HtmlPage(client.get(URL, params={"number": number}).text).text


def test_opens_test_of_another_event_of_the_group(client: TestClient) -> None:
    """O teste de outro evento não abre por link: o botão troca o evento e o abre."""
    page = HtmlPage(client.get(URL, params={"number": "17001"}).text)
    assert "Ver o teste em Copa - Recife" in page.buttons
    assert not [path for path in page.links if "/teste-e-etiquetagem/" in path]

    response = client.post(
        "/contexto", data={"event_id": 6, "test_id": 93}, follow_redirects=False
    )
    assert response.headers["location"].endswith("/consulta/teste-e-etiquetagem/93")
    assert HtmlPage(client.get(URL).text, within="evento").fields["event_id"] == ["6"]


def test_lists_the_ranges_of_the_event(client: TestClient) -> None:
    """A página mostra as faixas que valem no evento, sem as de outras sedes."""
    page = HtmlPage(client.get(URL).text)
    assert "SAL 00001 a 00500 Só neste evento" in page.text
    assert "ALL 17001 a 21000 Vale em todo o grupo" in page.text
    assert "DO NOT USE 21001 a 25000 Uso não permitido" in page.text
    assert "00900" not in page.text
    assert list(page.options["acronym"]) == ["", "SAL", "ALL", "DO NOT USE"]


def test_event_without_labels(client: TestClient, monkeypatch) -> None:
    """Sem lotes no evento nem no grupo, não há busca."""
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: [])
    page = HtmlPage(client.get(URL).text)
    assert "Este evento não tem etiquetas cadastradas." in page.text
    assert "Consultar" not in page.buttons
