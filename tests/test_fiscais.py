"""Testes do menu Fiscais: diretório e troca dos perfis Administrador e Desenvolvedor."""

from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

from src.modules.fiscais.fiscal_directory import FiscalDirectory
from src.modules.fiscais.fiscal_filters import FiscalFilters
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
    monkeypatch.setattr(FiscalHandler, "update_roles", update)

    with pytest.raises(FiscalRolesError, match=message):
        FiscalDirectory().update_roles(editor_id, 9, roles)

    update.assert_not_called()


def test_update_roles_refuses_unknown_fiscal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Um fiscal que não existe é informado ao usuário."""
    monkeypatch.setattr(FiscalHandler, "update_roles", lambda *_: None)

    with pytest.raises(FiscalRolesError, match="O fiscal não foi encontrado."):
        FiscalDirectory().update_roles(1, 9, [])


def test_update_roles_reports_database_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A falha do banco vira um erro de indisponibilidade."""

    def fail(*_: object) -> None:
        raise OperationalError("fora do ar")

    monkeypatch.setattr(FiscalHandler, "update_roles", fail)

    with pytest.raises(FiscalRolesError) as error:
        FiscalDirectory().update_roles(1, 9, ["admin"])

    assert error.value.unavailable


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
    monkeypatch.setattr(FiscalHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(
        FiscalHandler, "_select_batch", lambda _, table, *a, **k: rows[table]
    )
    monkeypatch.setattr(FiscalHandler, "_upsert_row", upsert)
    monkeypatch.setattr(FiscalHandler, "_update_row", update)

    name = FiscalHandler().update_roles(9, wanted)

    assert name == "Célia Souza"
    assert [call.args[1]["FK_ROLE"] for call in upsert.call_args_list] == granted
    assert [call.args[2]["FK_ROLE"] for call in update.call_args_list] == revoked
    assert all(call.args[1] == {"IS_ACTIVE": False} for call in update.call_args_list)


# --- Regras: filtros ---


@pytest.mark.parametrize(
    ("fields", "names"),
    [
        ({"search": "celia"}, ["Célia Souza"]),
        ({"search": "BRUNO@X"}, ["Bruno Dev"]),
        ({"department": "GR01"}, ["Ana Admin", "Célia Souza"]),
        ({"role": "admin"}, ["Ana Admin"]),
        ({"role": "fiscal"}, ["Célia Souza"]),
        ({"role": "desconhecido"}, ["Ana Admin", "Bruno Dev", "Célia Souza"]),
    ],
)
def test_filters(fields: dict[str, str], names: list[str]) -> None:
    """Nome ou e-mail sem acento nem caixa, lotação e perfil filtram a lista."""
    filters = FiscalFilters.parse(
        **{"search": "", "department": "", "role": "", **fields}
    )

    assert [item.name for item in filters.apply(FISCAIS)] == names


# --- Rotas ---


@pytest.fixture
def login(sign_in, monkeypatch: pytest.MonkeyPatch):
    """Cliente no modo pedido, com o diretório de exemplo."""
    monkeypatch.setattr(FiscalDirectory, "list_fiscais", lambda _: FISCAIS)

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


def test_directory_keeps_filters(login) -> None:
    """Os filtros aplicados reduzem a lista e voltam no formulário de perfis."""
    page = HtmlPage(login().get("/fiscais?department=GR01&role=fiscal").text)

    assert "1 de 3" in page.statuses[0]
    assert page.data_values("data-nome") == ["Célia Souza"]
    assert page.fields["department"] == ["GR01", "GR01"]


def test_save_roles_redirects_with_notice(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Salvar grava os perfis marcados e volta à lista filtrada com o aviso."""
    update = MagicMock(return_value="Célia Souza")
    monkeypatch.setattr(FiscalDirectory, "update_roles", update)
    client = login()

    response = client.post(
        "/fiscais/9/perfis",
        data={"roles": ["admin", "developer"], "department": "GR01"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"].endswith("/fiscais?department=GR01")
    update.assert_called_once_with(OWN_ID, 9, ["admin", "developer"])
    notice = HtmlPage(client.get(response.headers["location"]).text, within="aviso")
    assert "Célia Souza agora tem: Administrador, Desenvolvedor." in notice.text


def test_save_roles_shows_refusal(login) -> None:
    """A recusa da regra aparece no aviso, sem gravar nada."""
    client = login()

    response = client.post("/fiscais/7/perfis", data={"roles": ["admin"]})

    notice = HtmlPage(response.text, within="aviso")
    assert "Os perfis não foram alterados" in notice.text
    assert "Seus próprios perfis só podem ser alterados" in notice.text


def test_fiscal_mode_sees_explanation(login) -> None:
    """Fora do modo elevado, a página explica como obter acesso."""
    response = login("fiscal").get("/fiscais")

    assert response.status_code == 403
    assert "ative-o no menu do usuário" in HtmlPage(response.text).text
