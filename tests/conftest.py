"""Fixtures compartilhados pelos testes."""

from collections.abc import Callable, Iterable
from pathlib import Path

import pytest
from doubles import EVENT, FISCAL_ID, STORED, FakeRecords, install_lookups
from fastapi.testclient import TestClient

from src.infra.db_handler import DbRow
from src.main import app
from src.modules.events.event_access import EventAccess
from src.modules.events.models import DEFAULT_ROLE, ROLES, EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler

# Cabeçalhos que o proxy envia para um usuário identificado.
IDENTITY = {"X-User-Name": "Fiscal", "X-User-Email": "f@example.test"}


@pytest.fixture(autouse=True)
def no_home_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """A página inicial, aonde muitos fluxos voltam, não lê os eventos do banco."""
    monkeypatch.setattr("src.web.layout.router.home_events", lambda _: {})
    monkeypatch.setattr("src.web.events.router.event_overview", lambda _: None)


@pytest.fixture
def sign_in(monkeypatch: pytest.MonkeyPatch) -> Callable[..., TestClient]:
    """Cria clientes identificados, com as permissões pedidas e sem banco.

    A função devolvida recebe o modo em uso (``role``), a equipe
    (``{evento: coordena}``), os eventos ativos do seletor e o ID do fiscal
    sincronizado.
    """

    def _sign_in(
        role: str = "admin",
        team: dict[int, bool] | None = None,
        events: Iterable[DbRow] = (),
        fiscal_id: int = 7,
    ) -> TestClient:
        roles = {DEFAULT_ROLE: ROLES[DEFAULT_ROLE], role: ROLES.get(role, role)}
        access = EventPermissions(roles, role, dict(team or {}), list(events))
        monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)
        monkeypatch.setattr(FiscalHandler, "sync_fiscal", lambda *_: fiscal_id)
        return TestClient(app, headers=IDENTITY)

    return _sign_in


@pytest.fixture
def attachment_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Usa uma pasta temporária como pasta de anexos."""
    monkeypatch.setattr("src.infra.file_store.ATTACHMENTS_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def team_client(monkeypatch: pytest.MonkeyPatch, sign_in, attachment_dir) -> TestClient:
    """Fiscal 42, da equipe do evento 5, com o evento escolhido e sem banco."""
    install_lookups(monkeypatch)
    client = sign_in("fiscal", {5: False}, [EVENT], FISCAL_ID)
    client.post("/contexto", data={"event_id": 5}, follow_redirects=False)
    return client


@pytest.fixture
def records(monkeypatch: pytest.MonkeyPatch) -> FakeRecords:
    """Registros em memória, com o 7 gravado no evento 5 em cada módulo."""
    fake = FakeRecords({handler: dict(row) for handler, row in STORED.items()})
    fake.install(monkeypatch)
    return fake
