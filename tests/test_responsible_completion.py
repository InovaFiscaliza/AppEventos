"""Verifica a complementação do cadastro mínimo do responsável pelo eFiscaliza."""

from unittest.mock import MagicMock, Mock

import pytest
from doubles import stub
from psycopg import Connection, OperationalError
from psycopg.pq import TransactionStatus

from src.modules.events import event_registration
from src.modules.events.event_registration import EventRegistration
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.utils.efiscaliza_api import InspectionAction, ResponsibleProfile

PROFILE = ResponsibleProfile("Antônio Carlos", "antonio@example.test", "GR01")
ACTION = InspectionAction(
    "ACAO_2026_00169", ("Antônio Carlos",), (), "", None, None, PROFILE
)
# Condição de fiscal mínimo: só o nome preenchido.
MINIMAL = {
    "ID_FISCAL": 7,
    "NA_FISCAL_EMAIL": None,
    "NA_JOB_TITLE": None,
    "NA_DEPARTMENT": None,
    "NA_LOCATION": None,
}


@pytest.fixture
def handler(monkeypatch: pytest.MonkeyPatch) -> FiscalHandler:
    """Cria o FiscalHandler sobre uma sessão PostgreSQL simulada."""
    session = MagicMock(spec=Connection)
    session.closed = session.broken = False
    session.info.transaction_status = TransactionStatus.IDLE
    stub(monkeypatch, Connection, connect=lambda *_, **__: session)
    fiscal_handler = FiscalHandler()
    fiscal_handler._select_row = Mock(return_value=None)
    fiscal_handler._update_row = Mock(return_value=1)
    return fiscal_handler


def test_minimal_fiscal_receives_email_and_department(handler: FiscalHandler) -> None:
    """Grava e-mail e lotação só se o fiscal continuar com apenas o nome."""
    assert handler.complete_minimal_fiscal(7, "antonio@example.test", "GR01")

    handler._update_row.assert_called_once_with(
        "TB_FISCAL",
        {"NA_FISCAL_EMAIL": "antonio@example.test", "NA_DEPARTMENT": "GR01"},
        MINIMAL,
        touch_field="DT_UPDATED_AT",
    )


def test_email_of_another_fiscal_is_not_reused(handler: FiscalHandler) -> None:
    """Não grava nada quando o e-mail já pertence a outro fiscal."""
    handler._select_row.return_value = {"ID_FISCAL": 9}

    assert not handler.complete_minimal_fiscal(7, "Antonio@Example.test", "GR01")

    assert handler._select_row.call_args.args[1] == {
        "NA_FISCAL_EMAIL__lower_eq": "Antonio@Example.test"
    }
    handler._update_row.assert_not_called()


@pytest.fixture
def fiscal_handler(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Substitui o FiscalHandler usado pelo cadastro de eventos."""
    instance = Mock()
    instance.get_fiscal.return_value = {"ID_FISCAL": 7, "NO_FISCAL": "ANTONIO  carlos"}
    monkeypatch.setattr(
        event_registration, "FiscalHandler", Mock(return_value=instance)
    )
    return instance


def test_event_responsible_is_completed(fiscal_handler: Mock) -> None:
    """Completa o responsável do evento que é o responsável da ação."""
    EventRegistration._complete_responsible(7, ACTION)

    fiscal_handler.complete_minimal_fiscal.assert_called_once_with(
        7, "antonio@example.test", "GR01"
    )


def test_completion_failure_does_not_undo_event(
    fiscal_handler: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    """A falha ao completar o fiscal fica no log, sem erro para o cadastro."""
    fiscal_handler.complete_minimal_fiscal.side_effect = OperationalError("falha")

    EventRegistration._complete_responsible(7, ACTION)

    assert "Falha ao completar o cadastro do fiscal responsável." in caplog.text
