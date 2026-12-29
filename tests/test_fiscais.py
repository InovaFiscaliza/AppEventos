"""Testes do menu Fiscais: diretório e troca dos perfis Administrador e Desenvolvedor."""

from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest
from doubles import stub
from fastapi.testclient import TestClient
from html_page import HtmlPage

from src.modules.fiscais.fiscal_directory import FiscalDirectory
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.fiscais.models import Fiscal, FiscalRolesError

# Fiscal da sessão nos testes de rota.
OWN_ID = 7


def fiscal(fiscal_id: int, name: str, *roles: str, **fields: str) -> Fiscal:
    """Fiscal do diretório com os papéis pedidos."""
    return Fiscal(
        id=fiscal_id,
        name=name,
        email=fields.get("email"),
        job_title=None,
        department=fields.get("department"),
        location=None,
        roles=frozenset(roles),
    )


FISCAIS = [
    fiscal(OWN_ID, "Ana Admin", "admin", email="ana@x.test", department="GR01"),
    fiscal(8, "Bruno Dev", "developer", email="bruno@x.test", department="GR02"),
    fiscal(9, "Célia Souza", email="celia@x.test", department="GR01"),
]


# --- Regras: troca de perfis ---


@pytest.mark.parametrize(
    ("editor_id", "roles", "message"),
    [
        (1, ["root"], "Perfil desconhecido: root."),
        (9, ["admin"], "Seus próprios perfis só podem ser alterados"),
    ],
)
def test_update_roles_refuses(
    monkeypatch: pytest.MonkeyPatch, editor_id: int, roles: list[str], message: str
) -> None:
    """Perfil desconhecido e o próprio fiscal são recusados sem tocar no banco."""
    update = MagicMock()
    stub(monkeypatch, FiscalHandler, update_roles=update)

    with pytest.raises(FiscalRolesError, match=message):
        FiscalDirectory().update_roles(editor_id, 9, roles)

    update.assert_not_called()


# --- Handler: só grava o que muda ---


@pytest.mark.parametrize(
    ("active", "wanted", "granted", "revoked"),
    [
        ({1}, {"admin", "developer"}, [2], []),
        ({1, 2}, {"developer"}, [], [1]),
        ({1}, {"admin"}, [], []),
        (set(), set(), [], []),
    ],
    ids=["concede", "retira", "sem-mudanca", "nada"],
)
def test_handler_writes_only_changes(
    monkeypatch: pytest.MonkeyPatch,
    active: set[int],
    wanted: set[str],
    granted: list[int],
    revoked: list[int],
) -> None:
    """Concede com upsert, retira com IS_ACTIVE falso e não regrava o que já está."""
    rows = {
        "TB_FISCAL": [{"NO_FISCAL": "Célia Souza"}],
        "TB_ROLES": [
            {"ID_ROLE": 1, "NA_ROLE": "admin"},
            {"ID_ROLE": 2, "NA_ROLE": "developer"},
        ],
        "TB_FISCAL_ROLE": [{"FK_ROLE": role} for role in active],
    }
    upsert, update = MagicMock(), MagicMock()
    stub(
        monkeypatch,
        FiscalHandler,
        _unit_of_work=lambda _: nullcontext(),
        _select_batch=lambda _, table, *a, **k: rows[table],
        _upsert_row=upsert,
        _update_row=update,
    )

    name = FiscalHandler().update_roles(9, wanted)

    assert name == "Célia Souza"
    assert [call.args[1]["FK_ROLE"] for call in upsert.call_args_list] == granted
    assert [call.args[2]["FK_ROLE"] for call in update.call_args_list] == revoked
    assert all(call.args[1] == {"IS_ACTIVE": False} for call in update.call_args_list)


# --- Regras: filtros ---


# --- Rotas ---


@pytest.fixture
def login(sign_in, monkeypatch: pytest.MonkeyPatch):
    """Cliente no modo pedido, com o diretório de exemplo."""
    stub(monkeypatch, FiscalDirectory, list_fiscais=FISCAIS)

    def _login(role: str = "admin") -> TestClient:
        return sign_in(role, fiscal_id=OWN_ID)

    return _login


def test_directory_lists_fiscais_and_roles(login) -> None:
    """A lista mostra os perfis e só deixa editar os outros fiscais."""
    page = HtmlPage(login().get("/fiscais").text)

    assert "3 fiscais" in page.statuses[0]
    assert "Bruno Dev" in page.text and "Desenvolvedor" in page.text
    assert page.data_values("data-acao") == [
        "http://testserver/fiscais/8/perfis",
        "http://testserver/fiscais/9/perfis",
    ]
    assert page.data_values("data-perfis") == ["developer", ""]


def test_save_roles_redirects_with_notice(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Salvar grava os perfis marcados e volta à lista filtrada com o aviso."""
    update = MagicMock(return_value="Célia Souza")
    stub(monkeypatch, FiscalHandler, update_roles=update)
    client = login()

    response = client.post(
        "/fiscais/9/perfis",
        data={"roles": ["admin", "developer"], "department": "GR01"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"].endswith("/fiscais?department=GR01")
    update.assert_called_once_with(9, {"admin", "developer"})
    notice = HtmlPage(client.get(response.headers["location"]).text, within="aviso")
    assert "Célia Souza agora tem: Administrador, Desenvolvedor." in notice.text
