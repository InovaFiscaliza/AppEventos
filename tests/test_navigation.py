"""Testes dos menus: opções de cada módulo e página destacada."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

from src.modules.fiscais.fiscal_directory import FiscalDirectory
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.issues.issue_handler import IssueHandler

EVENTS = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
# Opções dos módulos, na ordem do menu.
REGISTRATION = {
    "Teste e etiquetagem": "/cadastro/teste-e-etiquetagem",
    "Emissão suspeita": "/cadastro/emissao-suspeita",
    "Incidente": "/cadastro/incidente",
    "UTE": "/cadastro/ute",
}
QUERY = {
    # O evento não é um tipo de consulta: ele é mostrado no Início.
    "Teste e etiquetagem": "/consulta/teste-e-etiquetagem",
    "Etiqueta": "/consulta/etiqueta",
    "Emissão suspeita": "/consulta/emissao-suspeita",
    "Incidente": "/consulta/incidente",
    "UTE": "/consulta/ute",
}


@pytest.fixture(autouse=True)
def team(monkeypatch: pytest.MonkeyPatch) -> None:
    """Equipe vazia nos formulários e diretório vazio na página Fiscais."""
    monkeypatch.setattr(FiscalHandler, "list_fiscais_for_event", lambda *_: [])
    monkeypatch.setattr(FiscalDirectory, "list_fiscais", lambda _: [])


def client_of(sign_in, role: str, has_work_event: bool) -> TestClient:
    """Cliente da equipe do evento 5, com ou sem ele como evento de trabalho."""
    client = sign_in(role, {5: False}, EVENTS)
    if has_work_event:
        client.post("/contexto", data={"event_id": 5})
    return client


@pytest.mark.parametrize("role", ["admin", "fiscal"])
def test_registration_menu(sign_in, role: str) -> None:
    """O Cadastro mostra os registros do evento; sem um, pede a escolha dele."""
    page = HtmlPage(client_of(sign_in, role, True).get("/cadastro").text)
    assert page.menus["Tipos de cadastro"] == REGISTRATION

    page = HtmlPage(client_of(sign_in, role, False).get("/cadastro").text)
    assert "Tipos de cadastro" not in page.menus
    assert "Em qual evento você vai registrar?" in page.text


@pytest.mark.parametrize("team", [{5: False}, {}], ids=["team", "outsider"])
def test_query_menu(sign_in, monkeypatch: pytest.MonkeyPatch, team: dict) -> None:
    """A Consulta traz os registros do evento escolhido; sem um, pede a escolha."""
    monkeypatch.setattr(IssueHandler, "list_issues", Mock(side_effect=OperationalError))
    client = sign_in("fiscal", team, EVENTS)
    for path in ("/consulta", "/consulta/incidente"):
        page = HtmlPage(client.get(path).text)
        assert "Tipos de consulta" not in page.menus
        assert "Qual evento você quer consultar?" in page.text

    client.post("/contexto", data={"event_id": 5})
    for path in ("/consulta", "/consulta/incidente"):
        page = HtmlPage(client.get(path).text)
        assert page.menus["Tipos de consulta"] == QUERY


@pytest.mark.parametrize(
    ("role", "team", "chooses", "is_offered"),
    [
        ("fiscal", {5: False}, True, True),
        ("fiscal", {5: False}, False, True),
        ("fiscal", {}, False, False),
        ("fiscal", {6: True}, True, False),
        ("admin", {}, True, True),
    ],
)
def test_registration_link_only_for_the_team(
    sign_in, role: str, team: dict, chooses: bool, is_offered: bool
) -> None:
    """No evento de outra equipe, o menu não oferece o Cadastro."""
    client = sign_in(role, team, [*EVENTS, {"ID_EVENTO": 6, "NO_EVENTO": "Outro"}])
    if chooses:
        client.post("/contexto", data={"event_id": 5})
    page = HtmlPage(client.get("/").text)

    for menu in ("Menu principal", "Módulos do sistema"):
        assert ("Cadastro" in page.menus[menu]) is is_offered


def test_event_option_asks_event_or_group(sign_in) -> None:
    """O cadastro de evento pergunta se é um evento ou um grupo."""
    page = HtmlPage(sign_in("admin").get("/cadastro/evento").text)

    assert "O que você quer cadastrar?" in page.text
    assert {"/eventos/novo", "/cadastro/grupo-de-eventos"} <= page.links


@pytest.mark.parametrize("role", ["admin", "fiscal"])
def test_home_leads_to_search_and_groups(sign_in, role: str) -> None:
    """A pesquisa de eventos e os grupos ficam no Início, para todos."""
    page = HtmlPage(sign_in(role, {}, EVENTS).get("/").text)

    assert {"/consulta/evento/lista", "/consulta/grupo-de-eventos"} <= page.links


@pytest.mark.parametrize(
    ("path", "module"),
    [
        ("/", "Início"),
        ("/cadastro", "Cadastro"),
        ("/cadastro/evento", "Cadastro"),
        ("/eventos/novo", "Cadastro"),
        ("/cadastro/incidente", "Cadastro"),
        ("/consulta", "Consulta"),
        ("/consulta/incidente", "Consulta"),
        ("/tickets", "Tickets"),
        ("/fiscais", "Fiscais"),
    ],
)
def test_side_menu_highlights_current_module(sign_in, path: str, module: str) -> None:
    """O menu lateral destaca o módulo da página aberta."""
    page = HtmlPage(sign_in("admin").get(path).text)

    assert page.current["Módulos do sistema"] == module


@pytest.mark.parametrize(
    ("role", "fiscais"),
    [("admin", "/fiscais"), ("developer", "/fiscais"), ("fiscal", None)],
)
def test_fiscais_link_only_in_elevated_mode(
    sign_in, role: str, fiscais: str | None
) -> None:
    """O cabeçalho e o menu lateral só oferecem Fiscais no modo elevado."""
    page = HtmlPage(sign_in(role).get("/").text)

    assert page.menus["Menu principal"].get("Fiscais") == fiscais
    assert page.menus["Módulos do sistema"].get("Fiscais") == fiscais


def test_unknown_registration_type_is_not_found(sign_in) -> None:
    """Um tipo de cadastro inexistente devolve 404."""
    assert sign_in("admin").get("/cadastro/desconhecido").status_code == 404
