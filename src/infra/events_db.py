"""Configura a conexão ao PostgreSQL e o DbHandler do esquema de eventos."""

import os

from psycopg.conninfo import make_conninfo
from sqlalchemy.engine import URL, make_url

from src.config import DB_CFG
from src.infra.db_handler import DbHandler, DbRow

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
    params = dict(url.query)
    params.update(url.translate_connect_args(username="user", database="dbname"))
    return make_conninfo(**params)


class EventsDb(DbHandler):
    """Acessa o esquema SC_EVENTOS com a conexão e o log da aplicação.

    A conexão é aberta sob demanda e liberada ao fim de cada operação ou transação.

    Args:
        None.

    Returns:
        EventsDb: Handler configurado, ainda sem conexão aberta.
    """

    def __init__(self) -> None:
        """Configura o handler para o esquema SC_EVENTOS, sem abrir conexão.

        Args:
            None.

        Returns:
            None.
        """
        super().__init__("SC_EVENTOS", conninfo=conninfo(), reuse_connection=False)

    def _list_domain(self, table: str, name: str) -> list[DbRow]:
        """Lista uma tabela de domínio em ordem de descrição.

        Args:
            table (str): Tabela, como `TB_LICENCA`.
            name (str): Corpo das colunas `CO_` e `DE_`, como `LICENCA`.

        Returns:
            list[DbRow]: Código e descrição de cada linha.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            table,
            columns=(f"CO_{name}", f"DE_{name}"),
            order_by=((f"DE_{name}", "ASC"),),
        )
