"""Testes dos menus: opções de cada módulo e página destacada."""

from unittest.mock import Mock

import pytest
from doubles import stub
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
    stub(monkeypatch, FiscalHandler, list_fiscais_for_event=[])
    stub(monkeypatch, FiscalDirectory, list_fiscais=[])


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
    assert "Registrando no evento Carnaval" in page.text

    page = HtmlPage(client_of(sign_in, role, False).get("/cadastro").text)
    assert "Tipos de cadastro" not in page.menus
    assert "Em qual evento você vai registrar?" in page.text


@pytest.mark.parametrize("team", [{5: False}, {}], ids=["team", "outsider"])
def test_query_menu(sign_in, monkeypatch: pytest.MonkeyPatch, team: dict) -> None:
    """A Consulta traz os registros do evento escolhido; sem um, pede a escolha."""
    stub(monkeypatch, IssueHandler, list_records=Mock(side_effect=OperationalError))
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

    assert ("Opções de Cadastro" in page.menus) is is_offered
    assert ("Cadastro" in page.menus["Módulos do sistema"]) is is_offered


def test_header_goes_straight_to_each_type(sign_in) -> None:
    """Os submenus do cabeçalho trazem, em toda página, as opções dos módulos."""
    page = HtmlPage(client_of(sign_in, "fiscal", True).get("/cadastro").text)

    assert page.menus["Opções de Cadastro"] == REGISTRATION
    assert page.menus["Opções de Consulta"] == QUERY


def test_event_option_opens_the_chosen_event(sign_in) -> None:
    """Evento abre a página do escolhido; sem um, leva à escolha."""
    client = client_of(sign_in, "fiscal", False)
    for chosen, target in ((False, "/"), (True, "/eventos/5")):
        if chosen:
            client.post("/contexto", data={"event_id": 5})
        page = HtmlPage(client.get("/consulta").text)
        for menu in ("Menu principal", "Módulos do sistema"):
            assert page.menus[menu]["Evento"].endswith(target)
