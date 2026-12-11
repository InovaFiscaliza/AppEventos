"""Verifica a complementação do cadastro mínimo do responsável pelo eFiscaliza."""

from unittest.mock import MagicMock, Mock

import pytest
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
    """Cria o FiscalHandler sobre uma sessão PostgreSQL simulada.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui a abertura da sessão real.

    Returns:
        FiscalHandler: Handler com leitura e gravação substituídas por Mock.
    """
    session = MagicMock(spec=Connection)
    session.closed = session.broken = False
    session.info.transaction_status = TransactionStatus.IDLE
    monkeypatch.setattr(Connection, "connect", Mock(return_value=session))
    fiscal_handler = FiscalHandler()
    fiscal_handler._select_row = Mock(return_value=None)
    fiscal_handler._update_row = Mock(return_value=1)
    return fiscal_handler


def test_minimal_fiscal_receives_email_and_department(handler: FiscalHandler) -> None:
    """Grava e-mail e lotação só se o fiscal continuar com apenas o nome.

    Args:
        handler (FiscalHandler): Handler com o banco simulado.

    Returns:
        None.
    """
    assert handler.complete_minimal_fiscal(7, "antonio@example.test", "GR01")

    handler._update_row.assert_called_once_with(
        "TB_FISCAL",
        {"NA_FISCAL_EMAIL": "antonio@example.test", "NA_DEPARTMENT": "GR01"},
        MINIMAL,
        touch_field="DT_UPDATED_AT",
    )


def test_fiscal_already_filled_is_ignored(handler: FiscalHandler) -> None:
    """O UPDATE condicionado não encontra o fiscal que já tem dados de cadastro.

    Args:
        handler (FiscalHandler): Handler com o banco simulado.

    Returns:
        None.
    """
    handler._update_row.return_value = 0

    assert not handler.complete_minimal_fiscal(7, "antonio@example.test", "GR01")


def test_email_of_another_fiscal_is_not_reused(handler: FiscalHandler) -> None:
    """Não grava nada quando o e-mail já pertence a outro fiscal.

    Args:
        handler (FiscalHandler): Handler com o banco simulado.

    Returns:
        None.
    """
    handler._select_row.return_value = {"ID_FISCAL": 9}

    assert not handler.complete_minimal_fiscal(7, "Antonio@Example.test", "GR01")

    assert handler._select_row.call_args.args[1] == {
        "NA_FISCAL_EMAIL__lower_eq": "Antonio@Example.test"
    }
    handler._update_row.assert_not_called()


def test_without_email_only_department_is_written(handler: FiscalHandler) -> None:
    """Sem e-mail, grava só a lotação e não procura outro fiscal.

    Args:
        handler (FiscalHandler): Handler com o banco simulado.

    Returns:
        None.
    """
    assert handler.complete_minimal_fiscal(7, None, "GR01")

    handler._select_row.assert_not_called()
    assert handler._update_row.call_args.args[1] == {"NA_DEPARTMENT": "GR01"}


@pytest.fixture
def fiscal_handler(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Substitui o FiscalHandler usado pelo cadastro de eventos.

    Args:
        monkeypatch (pytest.MonkeyPatch): Substitui a classe no módulo.

    Returns:
        Mock: Instância simulada, com o responsável "Antonio Carlos" gravado.
    """
    instance = Mock()
    instance.get_fiscal.return_value = {"ID_FISCAL": 7, "NO_FISCAL": "ANTONIO  carlos"}
    monkeypatch.setattr(
        event_registration, "FiscalHandler", Mock(return_value=instance)
    )
    return instance


def test_event_responsible_is_completed(fiscal_handler: Mock) -> None:
    """Completa o responsável do evento que é o responsável da ação.

    Args:
        fiscal_handler (Mock): FiscalHandler simulado.

    Returns:
        None.
    """
    EventRegistration._complete_responsible(7, ACTION)

    fiscal_handler.complete_minimal_fiscal.assert_called_once_with(
        7, "antonio@example.test", "GR01"
    )


@pytest.mark.parametrize(
    ("fiscal_id", "action", "name"),
    [
        (None, ACTION, "Antônio Carlos"),
        (7, None, "Antônio Carlos"),
        (7, InspectionAction("ACAO", ("Antônio Carlos",), ()), "Antônio Carlos"),
        (7, ACTION, "Outro fiscal"),
    ],
)
def test_other_responsible_is_not_completed(
    fiscal_handler: Mock,
    fiscal_id: int | None,
    action: InspectionAction | None,
    name: str,
) -> None:
    """Ignora evento sem responsável, ação sem perfil ou responsável diferente.

    Args:
        fiscal_handler (Mock): FiscalHandler simulado.
        fiscal_id (int | None): Responsável gravado no evento.
        action (InspectionAction | None): Ação consultada.
        name (str): Nome do responsável gravado em TB_FISCAL.

    Returns:
        None.
    """
    fiscal_handler.get_fiscal.return_value = {"ID_FISCAL": 7, "NO_FISCAL": name}

    EventRegistration._complete_responsible(fiscal_id, action)

    fiscal_handler.complete_minimal_fiscal.assert_not_called()


def test_completion_failure_does_not_undo_event(
    fiscal_handler: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    """A falha ao completar o fiscal fica no log, sem erro para o cadastro.

    Args:
        fiscal_handler (Mock): FiscalHandler simulado.
        caplog (pytest.LogCaptureFixture): Captura o log do cadastro.

    Returns:
        None.
    """
    fiscal_handler.complete_minimal_fiscal.side_effect = OperationalError("falha")

    EventRegistration._complete_responsible(7, ACTION)

    assert "Falha ao completar o cadastro do fiscal responsável." in caplog.text
