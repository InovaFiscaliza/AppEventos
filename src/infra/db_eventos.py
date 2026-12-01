"""Configura a conexão ao PostgreSQL e o DbHandler do esquema de eventos."""

import os

from psycopg.conninfo import make_conninfo
from sqlalchemy.engine import URL, make_url

from src.config import DB_CFG
from src.infra.db_handler import DbHandler
from src.infra.logging_utils import log

DATABASE_URL = os.environ.get("DATABASE_URL") or URL.create(
    "postgresql+psycopg",
    username=DB_CFG["user"],
    password=DB_CFG["password"],
    host=DB_CFG["address"],
    port=DB_CFG["port"],
    database=DB_CFG["database"],
)


def conninfo() -> str:
    """Converte a configuração compartilhada em parâmetros libpq para o handler.

    Args:
        None.

    Returns:
        str: Parâmetros de conexão no formato da libpq.
    """
    url = make_url(DATABASE_URL)
    parametros = dict(url.query)
    parametros.update(url.translate_connect_args(username="user", database="dbname"))
    return make_conninfo(**parametros)


class DbEventos(DbHandler):
    """Acessa o esquema SC_EVENTOS com a conexão e o log da aplicação.

    A conexão é aberta sob demanda e liberada ao fim de cada operação ou transação.

    Args:
        None.

    Returns:
        DbEventos: Handler configurado, ainda sem conexão aberta.
    """

    def __init__(self) -> None:
        # O log acumula os erros em memória, por isso cada handler tem o seu.
        super().__init__(
            "SC_EVENTOS",
            log("appeventos_db", verbose={"error": True}, target_screen=True),
            conninfo=conninfo(),
            reuse_connection=False,
        )
