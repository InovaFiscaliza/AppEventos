"""Testes da página inicial."""

import re
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, Mock
from urllib.parse import urljoin

import pytest
from doubles import stub
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import Connection
from psycopg.pq import TransactionStatus

from src.main import app
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventGroup, EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch
from src.web.events.event_overview import event_overview
from src.web.layout.work_event import home_events


def work_event(page: str) -> list[str]:
    """Evento escolhido no seletor do cabeçalho; vazio quando não há."""
    return HtmlPage(page, within="evento").fields["event_id"]


def offered_roles(page: str) -> dict[str, str]:
    """Modos oferecidos no menu do usuário, pelo identificador."""
    return HtmlPage(page).options.get("role", {})


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Cria um cliente HTTP para os testes."""
    stub(monkeypatch, FiscalHandler, list_fiscais_for_event=[])
    return TestClient(app)


def test_page_files_are_served(client: TestClient) -> None:
    """Os estilos, as fontes, o script e as imagens da página existem."""
    page = client.get("/").text
    assets = re.findall(r'(?:href|src)="([^"]*/static/[^"]+)"', page)
    stylesheets = [path for path in assets if ".css" in path]
    assert stylesheets and any(".js" in path for path in assets)

    for path in assets:
        assert client.get(path).status_code == 200, path
    for stylesheet in stylesheets:
        for font in re.findall(r'url\("([^"]+\.woff2)"\)', client.get(stylesheet).text):
            assert client.get(urljoin(stylesheet, font)).status_code == 200, font


def test_styles_follow_the_visual_standard() -> None:
    """Tamanhos de texto e códigos de ícone só existem no catálogo do layout."""
    problems = []
    for path in (Path(__file__).parents[1] / "src/web").rglob("*.*"):
        if path.suffix not in {".css", ".html", ".js"} or "tema_" in path.name:
            continue
        comments = r"/\*.*?\*/|\{#.*?#\}|(?m:^ *//.*?$)"
        text = re.sub(comments, "", path.read_text(), flags=re.DOTALL)
        pattern = r"[✎⚠✕✖]|>[×+]\s*<|\"[×+]\"|font-size: *[\d.]+(?:px|rem|em);"
        if not path.name.startswith("layout-"):
            pattern += r"|\"\\f[0-9a-f]{3}\""
        problems += [f"{path.name}: {found}" for found in re.findall(pattern, text)]
    assert not problems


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
    stub(monkeypatch, FiscalHandler, sync_fiscal=42)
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
    stub(monkeypatch, Connection, connect=connect)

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

    stub(monkeypatch, EventHandler, _select_raw=select_raw)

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
    stub(monkeypatch, FiscalHandler, sync_fiscal=sync)
    events = [{"ID_EVENTO": 1, "NO_EVENTO": "Evento autorizado"}]
    fetch_access = Mock(
        return_value=EventPermissions(
            {"fiscal": "Fiscal"}, "fiscal", {1: False}, events
        )
    )
    stub(monkeypatch, EventAccess, fetch=fetch_access)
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
    stub(
        monkeypatch,
        FiscalHandler,
        sync_fiscal=lambda self, profile: (
            42 if profile["email"] == "primeiro@example.test" else 43
        ),
    )
    access = EventPermissions(
        {"fiscal": "Fiscal"},
        "fiscal",
        {1: False},
        [{"ID_EVENTO": 1, "NO_EVENTO": "Evento compartilhado"}],
    )
    stub(monkeypatch, EventAccess, fetch=access)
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
    stub(monkeypatch, FiscalHandler, sync_fiscal=sync)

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
    stub(monkeypatch, EventHandler, list_summaries=rows)
    groups = [EventGroup(3, "Copa do Mundo")]
    stub(monkeypatch, EventHandler, list_event_groups=groups)
    return rows


def test_home_offers_own_events_first(summaries: Mock, sign_in) -> None:
    """Todos os eventos são oferecidos: os da equipe, os outros e os encerrados."""
    page = sign_in("fiscal", {4: True, 3: False}, WORK_EVENTS).get("/").text

    offered = re.findall(r'href="http://testserver/eventos/(\d+)"', page)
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
        "REGISTROS": {
            "tagging": {"tests": 12, "devices": 30, "approved_devices": 26},
            "utes": {"event": 2, "group": 1, "bands": 77},
            "emissions": {"PENDENTE": 2, "RELATADA": 5},
            "issues": {"PENDENTE": 1},
            "tickets": {"CRIADA": 2, "EM_ANDAMENTO": 1, "RELATADO": 1, "CONFERIDO": 4},
        },
        **changes,
    }


@pytest.fixture
def overview(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Liga a página do evento, lida de overview_row em vez do banco."""
    monkeypatch.setattr("src.web.events.router.event_overview", event_overview)
    row = Mock(return_value=overview_row())
    stub(monkeypatch, EventHandler, get_event_overview=row)
    batches = [
        LabelBatch(3, 4, "UM_LOCAL", 1, 500, "SAL", id=1, used=12),
        LabelBatch(3, 3, "UM_LOCAL", 501, 900, "REC", id=2),
        LabelBatch(3, None, "TODOS", 1001, 3000, "ALL", id=3, used=3),
        LabelBatch(3, None, "NAO_PERMITIDO", 3001, 3100, "NÃO USE", id=4),
    ]
    stub(monkeypatch, LabelBatchHandler, list_batches=batches)
    return row


def test_chosen_event_shows_its_data(overview: Mock, summaries: Mock, sign_in) -> None:
    """A página do evento traz os dados dele e leva às consultas, não aos cadastros."""
    client = sign_in("fiscal", {4: False}, WORK_EVENTS)

    page = client.get("/eventos/4")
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
    # Só o conteúdo: o cabeçalho tem os submenus de Cadastro e Consulta.
    content = HtmlPage(page.text.split("<main>")[1])
    assert "/cadastro/incidente" not in content.links
    assert content.links >= {
        "/consulta/teste-e-etiquetagem",
        "/consulta/emissao-suspeita",
        "/consulta/incidente",
        "/consulta/ute",
        "/consulta/etiqueta",
        "/tickets",
    }

    # O Início continua sendo a escolha, com o caminho de volta ao evento.
    page = HtmlPage(client.get("/").text)
    assert "Escolha um evento ou um grupo para começar." in page.text
    assert "Evento atual: Atual" in page.text and "Dia 6 de 11" not in page.text


def test_event_page_counts_records_by_status(
    overview: Mock, summaries: Mock, sign_in
) -> None:
    """Os números seguem as situações e só somam etiquetas que valem aqui."""
    text = HtmlPage(sign_in("fiscal", {}, WORK_EVENTS).get("/eventos/4").text).text

    for snippet in (
        "Testes de etiquetagem 12",
        "Dispositivos registrados 30 Homologados 26 Não homologados 4",
        "Atos de UTE 3 Só deste evento 2 De todo o grupo 1 Faixas autorizadas 77",
        "Emissões suspeitas 7 Pendentes 2 Concluídas 5",
        "Incidentes 1 Pendentes 1 Concluídos 0",
        "Tickets 8 Pendentes 2 Em andamento 1 Relatados 1 Concluídos 4",
        # A barra é só visual, e o "de", só do leitor de tela: o texto traz os dois.
        "Etiquetas em uso 15 / de 2.600 Só deste evento 12 / de 500",
        "De todo o grupo 3 / de 2.000 Uso proibido 0 / de 100",
    ):
        assert snippet in text


def test_inactive_event_opens_its_record(sign_in) -> None:
    """O evento que não pode ser escolhido abre a ficha e não troca o escolhido."""
    client = sign_in("fiscal", {}, WORK_EVENTS)
    client.get("/eventos/4")

    response = client.get("/eventos/77", follow_redirects=False)

    assert response.headers["location"] == "../consulta/evento/77"
    assert work_event(client.get("/").text) == ["4"]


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
    page = HtmlPage(client.get("/eventos/4").text)

    assert ("Editar" in page.link_targets) is can_edit
    assert ("Excluir" in page.buttons) is can_delete
    assert ("Somente consulta" in page.text) is (role == "fiscal" and not team)
