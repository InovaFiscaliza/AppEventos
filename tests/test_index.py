"""Testes da página inicial."""

import re
from html.parser import HTMLParser
from unittest.mock import MagicMock, Mock
from urllib.parse import urljoin, urlsplit

import pytest
from fastapi.testclient import TestClient
from psycopg import Connection
from psycopg.pq import TransactionStatus

from src.main import app
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler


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
    assert '/static/layout/img/anatel_icon.svg" alt="Anatel"' in response.text
    assert 'alt="Anatel"' in response.text
    assert 'id="evento"' in response.text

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
        "/static/layout/css/appeventos_base.css",
        "/static/layout/css/layout.css",
    ]
    assert len(page.scripts) == 1

    for address in page.stylesheets:
        css = client.get(address)
        assert css.status_code == 200
        assert css.headers["content-type"].startswith("text/css")

    stylesheet = page.stylesheets[-1]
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


@pytest.mark.parametrize(
    "path",
    ["/usuarios", "/entrar", "/entrar/anatel", "/sair", "/api/usuarios/login-evento"],
)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_manual_registration_routes_were_removed(
    client: TestClient, path: str, method: str
) -> None:
    """As rotas do antigo cadastro manual de usuários não existem mais."""
    assert client.request(method, path).status_code == 404


def test_back_links_point_to_index(client: TestClient) -> None:
    """O botão Cancelar do formulário volta à página inicial."""
    new_event = client.get("/eventos/novo")
    assert 'href="http://testserver/">Cancelar</a>' in new_event.text


@pytest.mark.parametrize("role", ["admin", "developer"])
def test_event_context_respects_role(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    """Verifica vínculos, troca de perfil e revogação de acesso ao evento.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        monkeypatch (pytest.MonkeyPatch): Substitui a autenticação e as leituras do
            banco.
        role (str): Papel global ativo atribuído ao fiscal.

    Returns:
        None.
    """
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
        assert roles, "A lista completa exige um papel global ativo."
        columns = ("ID_EVENTO", "NO_EVENTO")
        return [{c: row[c] for c in columns} for row in (*linked, external)]

    monkeypatch.setattr(EventHandler, "_select_raw", select_raw)

    page = client.get("/")
    assert connect.call_count == 1
    connection.close.assert_called()
    assert "Evento da equipe" in page.text
    assert "Evento coordenado" in page.text
    assert "Evento externo" not in page.text
    assert client.post("/contexto", data={"event_id": 3}).status_code == 403
    assert client.post("/contexto", data={"event_id": 1}).status_code == 200
    assert 'value="1" selected' in client.get("/").text
    assert (
        'value="1" selected' not in client.post("/contexto", data={"event_id": ""}).text
    )
    assert 'value="1" selected' in client.post("/contexto", data={"event_id": 1}).text

    # Coordenar um evento não é um modo: a permissão vale só naquele evento.
    assert 'name="role" value="coordinator"' not in page.text
    assert client.post("/contexto", data={"role": "coordinator"}).status_code == 403

    page = client.post("/contexto", data={"role": role})
    assert "Evento externo" in page.text
    assert 'value="1" selected' in page.text
    assert 'value="3" selected' in client.post("/contexto", data={"event_id": 3}).text

    roles.clear()
    page = client.get("/")
    assert "Evento externo" not in page.text
    assert f'name="role" value="{role}"' not in page.text
    assert client.post("/contexto", data={"role": role}).status_code == 403
    assert client.post("/contexto", data={"event_id": 3}).status_code == 403


def test_index_syncs_identity_from_headers(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifica a normalização e a sessão criada pelos cabeçalhos X-User-*.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        monkeypatch (pytest.MonkeyPatch): Substitui o cadastro e a consulta de acesso.

    Returns:
        None.
    """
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
    """Evita reutilizar a seleção entre identidades no mesmo navegador.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        monkeypatch (pytest.MonkeyPatch): Substitui as consultas do banco.

    Returns:
        None.
    """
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
    assert 'value="1" selected' in client.post("/contexto", data={"event_id": 1}).text
    client.headers.update(
        {"X-User-Name": "Segundo", "X-User-Email": "segundo@example.test"}
    )
    response = client.get("/")
    assert "Segundo" in response.text
    assert 'value="1" selected' not in response.text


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
    """Verifica que uma identidade ausente ou malformada não identifica o usuário.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        monkeypatch (pytest.MonkeyPatch): Substitui o cadastro do fiscal.
        name (str): Valor de X-User-Name.
        email (str): Valor de X-User-Email.

    Returns:
        None.
    """
    sync = Mock(return_value=42)
    monkeypatch.setattr(FiscalHandler, "sync_fiscal", sync)

    response = client.get("/", headers={"X-User-Name": name, "X-User-Email": email})

    assert response.status_code == 200
    assert "Anônimo" in response.text
    sync.assert_not_called()


@pytest.mark.parametrize(
    ("path", "active"),
    [
        ("/", "Início"),
        ("/cadastro", "Cadastro"),
        ("/cadastro/evento", "Cadastro"),
        ("/cadastro/incidente", "Cadastro"),
        ("/eventos/novo", "Cadastro"),
        ("/consulta", "Consulta"),
        ("/consulta/incidente", "Consulta"),
    ],
)
def test_side_menu_highlights_current_module(
    client: TestClient, path: str, active: str
) -> None:
    """Verifica o botão do menu e o módulo destacado em cada página.

    Args:
        client (TestClient): Cliente HTTP da aplicação.
        path (str): Página aberta.
        active (str): Rótulo do único módulo destacado.

    Returns:
        None.
    """
    page = client.get(path).text
    assert 'id="botao-menu"' in page
    menu = page[page.index('<dialog id="menu-lateral"') : page.index("</dialog>")]
    assert re.findall(r'aria-current="page">([^<]+)</a>', menu) == [active]
