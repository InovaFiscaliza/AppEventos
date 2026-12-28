"""Testes dos menus: opções de cada módulo e página destacada."""

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage

from src.modules.fiscais.fiscal_directory import FiscalDirectory
from src.modules.fiscais.fiscal_handler import FiscalHandler

EVENTS = [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}]
# Opções dos módulos, na ordem do menu.
REGISTRATION = {
    "Evento": "/cadastro/evento",
    "Teste e etiquetagem": "/cadastro/teste-e-etiquetagem",
    "Emissão suspeita": "/cadastro/emissao-suspeita",
    "Incidente": "/cadastro/incidente",
    "UTE": "/cadastro/ute",
}
QUERY = {
    "Evento": "/consulta/evento",
    "Teste e etiquetagem": "/consulta/teste-e-etiquetagem",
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


def available(options: dict[str, str], *labels: str) -> dict[str, str | None]:
    """Opções do menu com só as pedidas liberadas, na ordem original."""
    return {label: path if label in labels else None for label, path in options.items()}


@pytest.mark.parametrize(
    ("role", "has_work_event", "expected"),
    [
        # Novo evento: só no modo elevado e com o seletor vazio.
        ("admin", False, available(REGISTRATION, "Evento")),
        ("fiscal", False, available(REGISTRATION)),
        # Registros: só com evento de trabalho.
        ("admin", True, available(REGISTRATION, *list(REGISTRATION)[1:])),
        ("fiscal", True, available(REGISTRATION, *list(REGISTRATION)[1:])),
    ],
)
def test_registration_menu(
    sign_in, role: str, has_work_event: bool, expected: dict
) -> None:
    """O Cadastro libera cada opção conforme o modo e o evento de trabalho."""
    page = HtmlPage(client_of(sign_in, role, has_work_event).get("/cadastro").text)

    assert page.menus["Tipos de cadastro"] == expected


@pytest.mark.parametrize(
    ("has_work_event", "expected"),
    [(False, available(QUERY, "Evento")), (True, QUERY)],
)
def test_query_menu(sign_in, has_work_event: bool, expected: dict) -> None:
    """Sem evento de trabalho, só a consulta de eventos fica disponível."""
    client = client_of(sign_in, "fiscal", has_work_event)
    # Com evento de trabalho, /consulta abre o evento; o menu é o mesmo.
    page = HtmlPage(client.get("/consulta/incidente").text)

    assert page.menus["Tipos de consulta"] == expected


@pytest.mark.parametrize(
    ("path", "question", "options"),
    [
        (
            "/cadastro/evento",
            "O que você quer cadastrar?",
            {"/eventos/novo", "/cadastro/grupo-de-eventos"},
        ),
        (
            "/consulta/evento",
            "O que você quer consultar?",
            {"/consulta/evento/lista", "/consulta/grupo-de-eventos"},
        ),
    ],
)
def test_event_option_asks_event_or_group(
    sign_in, path: str, question: str, options: set[str]
) -> None:
    """Em Cadastro e em Consulta, Evento pergunta se são eventos ou grupos."""
    page = HtmlPage(sign_in("admin").get(path).text)

    assert question in page.text
    assert options <= page.links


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
