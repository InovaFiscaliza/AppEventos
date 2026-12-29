"""Testes da página inicial."""

import re
from datetime import date, timedelta
from html.parser import HTMLParser
from unittest.mock import MagicMock, Mock
from urllib.parse import urljoin, urlsplit

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import Connection, OperationalError
from psycopg.pq import TransactionStatus

from src.main import app
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventGroup, EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch
from src.web.events.event_overview import event_overview, event_timeline
from src.web.layout.work_event import home_events


class PageStructure(HTMLParser):
    """Reúne os elementos importantes do HTML renderizado."""

    def __init__(self) -> None:
        super().__init__()
        self.language: str | None = None
        self.elements: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        self.elements.append(tag)
        if tag == "html":
            self.language = attributes.get("lang")
        elif tag == "link" and attributes.get("rel") == "stylesheet":
            address = attributes.get("href")
            if address:
                self.stylesheets.append(address)
        elif tag == "script":
            address = attributes.get("src")
            if address:
                self.scripts.append(address)


def work_event(page: str) -> list[str]:
    """Evento escolhido no seletor do cabeçalho; vazio quando não há."""
    return HtmlPage(page, within="evento").fields["event_id"]


def offered_roles(page: str) -> dict[str, str]:
    """Modos oferecidos no menu do usuário, pelo identificador."""
    return HtmlPage(page).options.get("role", {})


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Cria um cliente HTTP para os testes."""
    monkeypatch.setattr(FiscalHandler, "list_fiscais_for_event", Mock(return_value=[]))
    return TestClient(app)


def test_index_shows_home_page(client: TestClient) -> None:
    """A página inicial deve renderizar o template."""
    response = client.get("/")

    assert response.status_code == 200
    assert response.template.filename.endswith("layout/templates/index.html")
    assert response.headers["content-type"].startswith("text/html")
    assert "AppEventos" in response.text
    assert work_event(response.text) == [""]

    page = PageStructure()
    page.feed(response.text)
    assert page.language == "pt-BR"
    assert {"html", "head", "body"}.issubset(page.elements)


def test_template_static_files_are_served(client: TestClient) -> None:
    """Os endereços do HTML devem servir CSS e JavaScript."""
    page = PageStructure()
    page.feed(client.get("/").text)

    assert [urlsplit(url).path for url in page.stylesheets] == [
        "/static/layout/css/tema_anatel.css",
        "/static/layout/css/tema_desempenho.css",
        "/static/layout/css/layout-12.css",
        "/static/layout/css/query.css",
    ]
    assert len(page.scripts) == 1

    for address in page.stylesheets:
        css = client.get(address)
        assert css.status_code == 200
        assert css.headers["content-type"].startswith("text/css")

    stylesheet = page.stylesheets[2]
    font_paths = re.findall(r'url\("([^"]+\.woff2)"\)', client.get(stylesheet).text)
    assert len(font_paths) == 4
    for path in font_paths:
        font = client.get(urljoin(stylesheet, path))
        assert font.status_code == 200
        assert font.content.startswith(b"wOF2")

    script = client.get(page.scripts[0])
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    for name in ("anatel_icon.svg", "profile_out.svg"):
        image = client.get(f"/static/layout/img/{name}")
        assert image.status_code == 200
        assert image.headers["content-type"] == "image/svg+xml"


@pytest.mark.parametrize("path", ["/pagina-inexistente", "/static/inexistente.css"])
def test_unknown_paths_return_404(client: TestClient, path: str) -> None:
    """Rotas e arquivos desconhecidos não devem retornar a página inicial."""
    assert client.get(path).status_code == 404


def test_index_rejects_post(client: TestClient) -> None:
    """A página inicial aceita apenas os métodos definidos pela rota."""
    response = client.post("/")

    assert response.status_code == 405
    assert "GET" in response.headers["allow"]


def test_background_request_keeps_the_session_cookie(sign_in) -> None:
    """Uma consulta que termina depois de um cadastro não apaga o aviso dele.

    Sem mudança na sessão, a resposta não devolve o cookie que recebeu.
    """
    client = sign_in("admin")
    assert "set-cookie" in client.get("/").headers

    response = client.post("/cadastro/etiquetas/previa", data={})

    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("role", ["admin", "developer"])
def test_event_context_respects_role(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    """Verifica vínculos, troca de perfil e revogação de acesso ao evento."""
    assert client.post("/contexto", data={"role": role}).status_code == 401
    monkeypatch.setattr(FiscalHandler, "sync_fiscal", Mock(return_value=42))
    client.headers.update(
        {"X-User-Name": "Fiscal Teste", "X-User-Email": "fiscal@example.test"}
    )
    roles = [{"NA_ROLE": role}]
    linked = [
        {"ID_EVENTO": 1, "NO_EVENTO": "Evento da equipe", "IC_COORDENACAO": 0},
        {"ID_EVENTO": 2, "NO_EVENTO": "Evento coordenado", "IC_COORDENACAO": 1},
    ]
    external = {"ID_EVENTO": 3, "NO_EVENTO": "Evento externo"}

    connection = MagicMock(spec=Connection)
    connection.closed = connection.broken = False
    connection.info.transaction_status = TransactionStatus.IDLE
    connect = Mock(return_value=connection)
    monkeypatch.setattr(Connection, "connect", connect)

    def select_raw(handler, query, params=(), **_):
        assert handler.in_transaction
        text = query.as_string()
        if '"TB_FISCAL_ROLE"' in text:
            assert '"IS_ACTIVE"' in text
            assert params == (42, True)
            return roles
        assert "ORDER BY" in text
        # Eventos excluídos (IC_ATIVO = 0) nunca são oferecidos.
        assert '"IC_ATIVO" = %s' in text and params[0] == 1
        if '"TB_EVENTO_FISCAL"' in text:
            assert params == (1, 42)
            return linked
        columns = ("ID_EVENTO", "NO_EVENTO")
        return [{c: row[c] for c in columns} for row in (*linked, external)]

    monkeypatch.setattr(EventHandler, "_select_raw", select_raw)

    # Todos os eventos ativos são oferecidos; só os da equipe aceitam registros.
    page = client.get("/")
    assert connect.call_count == 1
    connection.close.assert_called()
    events = HtmlPage(page.text, within="evento").options["event_id"]
    assert list(events) == ["", "1", "2", "3"]
    assert client.post("/contexto", data={"event_id": 4}).status_code == 403
    assert work_event(client.post("/contexto", data={"event_id": 3}).text) == ["3"]
    assert client.post("/cadastro/incidente").status_code == 403
    assert client.post("/contexto", data={"event_id": 1}).status_code == 200
    assert work_event(client.get("/").text) == ["1"]
    assert work_event(client.post("/contexto", data={"event_id": ""}).text) == [""]
    assert work_event(client.post("/contexto", data={"event_id": 1}).text) == ["1"]

    # Coordenar um evento não é um modo: a permissão vale só naquele evento.
    assert set(offered_roles(page.text)) == {"fiscal", role}
    assert client.post("/contexto", data={"role": "coordinator"}).status_code == 403

    page = client.post("/contexto", data={"role": role})
    assert work_event(page.text) == ["1"]
    assert work_event(client.post("/contexto", data={"event_id": 3}).text) == ["3"]

    roles.clear()
    page = client.get("/")
    # Sem o papel, o evento continua escolhido, mas só para consulta.
    assert work_event(page.text) == ["3"]
    assert role not in offered_roles(page.text)
    assert client.post("/contexto", data={"role": role}).status_code == 403
    assert client.post("/cadastro/incidente").status_code == 403


def test_index_syncs_identity_from_headers(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica a normalização e a sessão criada pelos cabeçalhos X-User-*."""
    sync = Mock(return_value=42)
    monkeypatch.setattr(FiscalHandler, "sync_fiscal", sync)
    events = [{"ID_EVENTO": 1, "NO_EVENTO": "Evento autorizado"}]
    fetch_access = Mock(
        return_value=EventPermissions(
            {"fiscal": "Fiscal"}, "fiscal", {1: False}, events
        )
    )
    monkeypatch.setattr(EventAccess, "fetch", fetch_access)
    assert client.get("/", headers={"X-User-Name": "Fiscal"}).status_code == 200
    sync.assert_not_called()

    response = client.get(
        "/",
        headers={
            "X-User-Name": "Fiscal César".encode(),
            "X-User-Email": "  FISCAL@example.test  ",
            "X-User-Job-Title": "Servidor",
            "X-User-Department": "Fiscalizacao",
            "X-User-Location": "Brasília".encode(),
            "X-User-Avatar-Url": "https://example.test/avatar.png",
        },
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Fiscal César" in response.text
    assert "Evento autorizado" in response.text
    assert "Cabeçalhos recebidos" not in response.text
    sync.assert_called_once_with(
        {
            "email": "fiscal@example.test",
            "name": "Fiscal César",
            "job_title": "Servidor",
            "department": "Fiscalizacao",
            "location": "Brasília",
            "avatar_url": "https://example.test/avatar.png",
        }
    )
    fetch_access.assert_called_once_with(42, "fiscal")

    assert client.post("/contexto", data={"event_id": 1}).status_code == 401


def test_identity_change_clears_active_event(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Evita reutilizar a seleção entre identidades no mesmo navegador."""
    monkeypatch.setattr(
        FiscalHandler,
        "sync_fiscal",
        lambda self, profile: 42 if profile["email"] == "primeiro@example.test" else 43,
    )
    access = EventPermissions(
        {"fiscal": "Fiscal"},
        "fiscal",
        {1: False},
        [{"ID_EVENTO": 1, "NO_EVENTO": "Evento compartilhado"}],
    )
    monkeypatch.setattr(EventAccess, "fetch", Mock(return_value=access))
    client.headers.update(
        {"X-User-Name": "Primeiro", "X-User-Email": "primeiro@example.test"}
    )
    assert work_event(client.post("/contexto", data={"event_id": 1}).text) == ["1"]
    client.headers.update(
        {"X-User-Name": "Segundo", "X-User-Email": "segundo@example.test"}
    )
    response = client.get("/")
    assert "Segundo" in response.text
    assert work_event(response.text) == [""]


@pytest.mark.parametrize(
    ("name", "email"),
    [
        ("", ""),
        ("A", ""),
        ("", "a@example.test"),
        ("A", "sem-arroba"),
        ("x" * 201, "a@example.test"),
        ("A", "x" * 250 + "@example.test"),
        ("A\x01", "a@example.test"),
    ],
)
def test_invalid_profile_is_treated_as_anonymous(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, name: str, email: str
) -> None:
    """Verifica que uma identidade ausente ou malformada não identifica o usuário."""
    sync = Mock(return_value=42)
    monkeypatch.setattr(FiscalHandler, "sync_fiscal", sync)

    response = client.get("/", headers={"X-User-Name": name, "X-User-Email": email})

    assert response.status_code == 200
    assert "Anônimo" in response.text
    sync.assert_not_called()


# --- Escolha do evento e página dele ---

TODAY = date.today()


def summary(event_id: int, name: str, start: int, end: int) -> dict:
    """Linha de list_summaries, com o período em dias a partir de hoje."""
    return {
        "ID_EVENTO": event_id,
        "NO_EVENTO": name,
        "DT_INICIO": TODAY + timedelta(days=start),
        "DT_FIM": TODAY + timedelta(days=end),
        "MUNICIPIO": "Salvador (BA)",
        "SG_UF": "BA",
        "COORDENADOR": None,
        "IC_ATIVO": 1,
        "ID_GRUPO_EVENTO": 3 if event_id == 3 else None,
    }


SUMMARIES = [
    summary(1, "Antigo", -400, -390),
    summary(2, "Encerrado há pouco", -30, -20),
    summary(3, "Futuro", 30, 40),
    summary(4, "Atual", -5, 5),
    summary(9, "De outra equipe", -5, 5),
]
WORK_EVENTS = [
    {key: row[key] for key in ("ID_EVENTO", "NO_EVENTO")} for row in SUMMARIES
]


@pytest.fixture
def summaries(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Liga os detalhes dos eventos, lidos de SUMMARIES em vez do banco."""
    monkeypatch.setattr("src.web.layout.router.home_events", home_events)
    rows = Mock(return_value=SUMMARIES)
    monkeypatch.setattr(EventHandler, "list_summaries", rows)
    groups = [EventGroup(3, "Copa do Mundo")]
    monkeypatch.setattr(EventHandler, "list_event_groups", lambda _: groups)
    return rows


def test_home_offers_own_events_first(summaries: Mock, sign_in) -> None:
    """Todos os eventos são oferecidos: os da equipe, os outros e os encerrados."""
    page = sign_in("fiscal", {4: True, 3: False}, WORK_EVENTS).get("/").text

    offered = re.findall(r'name="event_id" value="(\d+)"', page)
    assert offered == ["4", "3", "9", "2", "1"]
    text = HtmlPage(page).text
    assert "Salvador (BA)" in text and "Em andamento" in text
    assert "Você coordena" in text and "Você está na equipe" in text
    assert text.index("Futuro", text.index("Seus eventos")) < text.rindex(
        "De outra equipe"
    )
    # O grupo também é oferecido, com os eventos ativos dele.
    assert HtmlPage(page).link_targets.keys() >= {"Grupos de eventos"}
    assert "/consulta/grupo-de-eventos/3" in HtmlPage(page).links
    assert "Eventos encerrados (2)" in text


def test_home_works_without_details(summaries: Mock, sign_in) -> None:
    """Se os detalhes falharem, a escolha segue só com os nomes."""
    summaries.side_effect = OperationalError()
    page = sign_in("fiscal", {4: True}, WORK_EVENTS[3:]).get("/")

    assert page.status_code == 200
    assert 'name="event_id" value="4"' in page.text


def overview_row(**changes: object) -> dict:
    """Linha de get_event_overview: o evento 4, num grupo com o 3."""
    return {
        **SUMMARIES[3],
        "VR_LATITUDE": -12.97,
        "VR_LONGITUDE": -38.5,
        "ID_FISCAL_RESPONSAVEL": 8,
        "CO_ACAO_INSPECAO": 248368,
        "TX_ACAO_INSPECAO": "ACAO_2026_00162",
        "IC_TESTE_ETIQUETAGEM": 1,
        "TX_OBSERVACAO": "Portão 3",
        "ID_GRUPO_EVENTO": 3,
        "GRUPO": EventGroup(3, "Copa do Mundo"),
        "FISCAIS": [
            {"ID_FISCAL": 7, "NO_FISCAL": "Ana Lima"},
            {"ID_FISCAL": 8, "NO_FISCAL": "Bruno da Silva"},
        ],
        "EVENTOS_GRUPO": [SUMMARIES[2]],
        **changes,
    }


@pytest.fixture
def overview(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Liga a página do evento, lida de overview_row em vez do banco."""
    monkeypatch.setattr("src.web.layout.router.event_overview", event_overview)
    row = Mock(return_value=overview_row())
    monkeypatch.setattr(EventHandler, "get_event_overview", row)
    batches = [
        LabelBatch(3, 4, "UM_LOCAL", 1, 500, "SAL", id=1),
        LabelBatch(3, 3, "UM_LOCAL", 501, 900, "REC", id=2),
    ]
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: batches)
    return row


def test_chosen_event_shows_its_data(overview: Mock, summaries: Mock, sign_in) -> None:
    """A página do evento traz os dados dele, sem menu de registros nem consultas."""
    client = sign_in("fiscal", {4: False}, WORK_EVENTS)

    page = client.post("/contexto", data={"event_id": 4, "next_route": "index"})
    shown = HtmlPage(page.text)
    assert work_event(page.text) == ["4"]
    for snippet in (
        "Salvador (BA)",
        "Dia 6 de 11",
        "Bruno da Silva Coordenação",
        "ACAO_2026_00162",
        "Portão 3",
        "00001 a 00500",
        "Copa do Mundo",
        "Você está na equipe",
    ):
        assert snippet in shown.text
    # A etiqueta de outra sede do grupo não vale aqui.
    assert "00501" not in shown.text
    assert "/cadastro/incidente" not in shown.links
    assert "/consulta/incidente" not in shown.links

    page = client.post("/contexto", data={"event_id": "", "next_route": "index"})
    assert "Escolha um evento ou um grupo para começar." in page.text


@pytest.mark.parametrize(
    ("role", "team", "can_edit", "can_delete"),
    [
        ("fiscal", {}, False, False),
        ("fiscal", {4: False}, False, False),
        ("fiscal", {4: True}, True, False),
        ("admin", {}, True, True),
    ],
)
def test_event_page_offers_only_allowed_actions(
    overview: Mock, sign_in, role: str, team: dict, can_edit: bool, can_delete: bool
) -> None:
    """Editar e Excluir só aparecem para quem pode; a página é a mesma para todos."""
    client = sign_in(role, team, WORK_EVENTS)
    page = HtmlPage(client.post("/contexto", data={"event_id": 4}).text)

    assert ("Editar" in page.link_targets) is can_edit
    assert ("Excluir" in page.buttons) is can_delete
    assert ("Somente consulta" in page.text) is (role == "fiscal" and not team)


def test_event_page_with_minimum_data(overview: Mock, sign_in) -> None:
    """Sem datas, ponto, grupo e equipe, a página abre sem esses blocos."""
    empty = dict.fromkeys(
        ("DT_INICIO", "DT_FIM", "VR_LATITUDE", "VR_LONGITUDE", "MUNICIPIO", "GRUPO")
    )
    overview.return_value = overview_row(**empty, FISCAIS=[], EVENTOS_GRUPO=[])
    client = sign_in("fiscal", {}, WORK_EVENTS)
    page = HtmlPage(client.post("/contexto", data={"event_id": 4}).text)

    assert "Local não informado" in page.text
    assert "Nenhum fiscal na equipe." in page.text
    assert "Como chegar" not in page.text and "Grupo de eventos" not in page.text


def test_event_page_reports_database_failure(overview: Mock, sign_in) -> None:
    """Sem os dados, a página avisa e ainda deixa trocar de evento."""
    overview.side_effect = OperationalError("detalhe interno")
    client = sign_in("fiscal", {}, WORK_EVENTS)
    page = client.post("/contexto", data={"event_id": 4})

    assert page.status_code == 200 and "detalhe interno" not in page.text
    assert "Não foi possível carregar os dados do evento" in page.text
    assert "Trocar evento" in HtmlPage(page.text).buttons


@pytest.mark.parametrize(
    ("day", "text", "percent"),
    [
        (1, "Começa em 9 dias", 0),
        (9, "Começa amanhã", 0),
        (10, "Dia 1 de 4", 25),
        (13, "Dia 4 de 4", 100),
        (14, "Terminou ontem", 100),
        (20, "Terminou há 7 dias", 100),
    ],
)
def test_timeline(day: int, text: str, percent: int) -> None:
    """O período conta o primeiro e o último dia."""
    timeline = event_timeline(date(2026, 6, 10), date(2026, 6, 13), date(2026, 6, day))

    assert timeline is not None
    assert (timeline["text"], timeline["percent"]) == (text, percent)


@pytest.mark.parametrize(("role", "is_offered"), [("admin", True), ("fiscal", False)])
def test_only_elevated_mode_registers_events(
    sign_in, role: str, is_offered: bool
) -> None:
    """O cadastro de evento fica na página inicial, só no modo elevado."""
    client = sign_in(role, {4: False}, WORK_EVENTS)

    assert ("/cadastro/evento" in HtmlPage(client.get("/").text).links) is is_offered
