"""Verifica a persistência do login com o driver PostgreSQL simulado."""

from unittest.mock import MagicMock

import pytest
from psycopg import OperationalError
from psycopg.pq import TransactionStatus

from src.infra import db_eventos, db_handler
from src.modules.fiscais.fiscal_handler import FiscalHandler


@pytest.mark.parametrize("retornou_id", [True, False])
def test_sincronizacao_retorna_id_e_fecha_transacao(monkeypatch, retornou_id):
    conexao = MagicMock(closed=False, broken=False)
    conexao.info.transaction_status = TransactionStatus.IDLE
    cursor = conexao.cursor.return_value.__enter__.return_value
    fiscal = [{"ID_FISCAL": 42}]
    cursor.fetchone.return_value = fiscal[0] if retornou_id else None
    cursor.fetchall.return_value = fiscal
    monkeypatch.setattr(db_handler.psycopg.Connection, "connect", MagicMock(return_value=conexao))
    monkeypatch.setattr(db_eventos, "conninfo", lambda: "dbname=teste")

    assert FiscalHandler().sincronizar_fiscal({
        "email": "Fiscal@example.test",
        "nome": "Fiscal Teste",
        "departamento": None,
        "cargo": "Cargo",
        "local": "Local",
    }) == 42

    primeira_consulta = cursor.execute.call_args_list[0]
    sql_gravacao, parametros = primeira_consulta.args
    assert 'INSERT INTO "SC_EVENTOS"."TB_FISCAL"' in sql_gravacao.as_string()
    assert 'ON CONFLICT (lower("NA_FISCAL_EMAIL"))' in sql_gravacao.as_string()
    assert 'IS DISTINCT FROM' in sql_gravacao.as_string()
    assert parametros == ("Fiscal@example.test", "Fiscal Teste", None, "Cargo", "Local", None)
    assert cursor.execute.call_count == (1 if retornou_id else 2)
    if not retornou_id:
        sql_busca, parametros = cursor.execute.call_args.args
        assert 'WHERE lower("NA_FISCAL_EMAIL") = lower(%s)' in sql_busca.as_string()
        assert parametros == ("Fiscal@example.test", 1)
    conexao.commit.assert_called_once()
    conexao.close.assert_called_once()


def test_falha_na_gravacao_e_registrada_como_upsert(monkeypatch, capsys):
    """Verifica o rollback e a operação registrada no log quando a gravação falha."""
    conexao = MagicMock(closed=False, broken=False)
    conexao.info.transaction_status = TransactionStatus.IDLE
    cursor = conexao.cursor.return_value.__enter__.return_value
    conexao.cursor.return_value.__exit__.return_value = False
    cursor.execute.side_effect = OperationalError("falha simulada")
    monkeypatch.setattr(db_handler.psycopg.Connection, "connect", MagicMock(return_value=conexao))
    monkeypatch.setattr(db_eventos, "conninfo", lambda: "dbname=teste")

    with pytest.raises(OperationalError):
        FiscalHandler().sincronizar_fiscal({
            "email": "fiscal@example.test", "nome": "Fiscal Teste",
            "departamento": None, "cargo": None, "local": None,
        })

    assert "event=db_upsert_failed" in capsys.readouterr().out
    conexao.rollback.assert_called_once()
    conexao.commit.assert_not_called()
