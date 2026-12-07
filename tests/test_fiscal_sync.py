"""Verifica a persistência do login com o driver PostgreSQL simulado."""

from unittest.mock import MagicMock

import pytest
from psycopg import OperationalError
from psycopg.pq import TransactionStatus

from src.infra import db_handler, events_db
from src.modules.fiscais.fiscal_handler import FiscalHandler

PROFILE = {
    "email": "Fiscal@example.test",
    "name": "Fiscal Teste",
    "department": None,
    "job_title": "Cargo",
    "location": "Local",
}
VALUES = ("Fiscal@example.test", "Fiscal Teste", None, "Cargo", "Local", None)


@pytest.mark.parametrize(
    ("scenario", "updated", "existing", "inserted", "queries"),
    [
        ("changed", True, None, None, ["UPDATE"]),
        ("unchanged", False, True, None, ["UPDATE", "SELECT"]),
        ("new", False, False, True, ["UPDATE", "SELECT", "INSERT"]),
        (
            "new_concurrent",
            False,
            False,
            False,
            ["UPDATE", "SELECT", "INSERT", "SELECT"],
        ),
    ],
)
def test_sync_returns_id_and_closes_transaction(
    monkeypatch, scenario, updated, existing, inserted, queries
):
    """Só um e-mail novo chega ao INSERT, que consome um valor da sequência."""
    connection = MagicMock(closed=False, broken=False)
    connection.info.transaction_status = TransactionStatus.IDLE
    cursor = connection.cursor.return_value.__enter__.return_value
    fiscal = {"ID_FISCAL": 42}
    # fetchone atende UPDATE e INSERT; fetchall atende as leituras por e-mail.
    cursor.fetchone.side_effect = [
        fiscal if returned else None
        for returned in (updated, inserted)
        if returned is not None
    ]
    reads = [[fiscal] if existing else []]
    if scenario == "new_concurrent":
        reads.append([fiscal])
    cursor.fetchall.side_effect = reads
    monkeypatch.setattr(
        db_handler.psycopg.Connection, "connect", MagicMock(return_value=connection)
    )
    monkeypatch.setattr(events_db, "conninfo", lambda: "dbname=teste")

    assert FiscalHandler().sync_fiscal(PROFILE) == 42

    calls = [call.args for call in cursor.execute.call_args_list]
    assert [sql.as_string().split()[0] for sql, _ in calls] == queries

    update_sql, params = calls[0]
    text = update_sql.as_string()
    assert 'UPDATE "SC_EVENTOS"."TB_FISCAL"' in text
    assert 'WHERE lower("NA_FISCAL_EMAIL") = lower(%s)' in text
    assert '"DT_UPDATED_AT" = CURRENT_TIMESTAMP' in text
    assert "IS DISTINCT FROM" in text
    assert params == (*VALUES, "Fiscal@example.test", *VALUES)

    for lookup_sql, params in calls[1:]:
        text = lookup_sql.as_string()
        if text.startswith("SELECT"):
            assert 'WHERE lower("NA_FISCAL_EMAIL") = lower(%s)' in text
            assert params == ("Fiscal@example.test", 1)
        else:
            assert 'INSERT INTO "SC_EVENTOS"."TB_FISCAL"' in text
            assert 'ON CONFLICT (lower("NA_FISCAL_EMAIL"))' in text
            assert params == VALUES
    connection.commit.assert_called_once()
    connection.close.assert_called_once()


def test_write_failure_is_logged_as_upsert(monkeypatch, caplog):
    """Verifica o rollback e a operação registrada no log quando a gravação falha."""
    connection = MagicMock(closed=False, broken=False)
    connection.info.transaction_status = TransactionStatus.IDLE
    cursor = connection.cursor.return_value.__enter__.return_value
    connection.cursor.return_value.__exit__.return_value = False
    cursor.execute.side_effect = OperationalError("falha simulada")
    monkeypatch.setattr(
        db_handler.psycopg.Connection, "connect", MagicMock(return_value=connection)
    )
    monkeypatch.setattr(events_db, "conninfo", lambda: "dbname=teste")

    with pytest.raises(OperationalError):
        FiscalHandler().sync_fiscal(
            {
                "email": "fiscal@example.test",
                "name": "Fiscal Teste",
                "department": None,
                "job_title": None,
                "location": None,
            }
        )

    assert "operation=upsert" in caplog.text and "falha simulada" not in caplog.text
    connection.rollback.assert_called_once()
    connection.commit.assert_not_called()
