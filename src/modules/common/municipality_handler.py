"""Lê os municípios (TB_MUNICIPIO) oferecidos no local de um registro."""

from src.infra.db_handler import DbRow
from src.infra.events_db import EventsDb


class MunicipalityHandler(EventsDb):
    """Lê os municípios para os registros com local próprio (emissão, incidente).

    Os handlers dos módulos herdam esta classe para usar a mesma conexão.

    Args:
        None.

    Returns:
        MunicipalityHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Listas do formulário ---

    def list_municipalities(self, event_id: int) -> list[DbRow]:
        """Lista os municípios da UF do evento, para o local do registro.

        O registro é feito perto do evento: a lista inteira do país teria
        mais de 5.500 opções.

        Args:
            event_id (int): Evento de trabalho.

        Returns:
            list[DbRow]: `CO_MUNICIPIO_IBGE`, `NO_MUNICIPIO` e `SG_UF` em ordem
                de nome. Vazia se o evento não existir ou não tiver UF.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            event = self._select_row(
                "TB_EVENTO", {"ID_EVENTO": event_id}, columns=("SG_UF",)
            )
            if event is None or event["SG_UF"] is None:
                return []
            return self._select_batch(
                "TB_MUNICIPIO",
                {"SG_UF": event["SG_UF"]},
                columns=("CO_MUNICIPIO_IBGE", "NO_MUNICIPIO", "SG_UF"),
                order_by=(("NO_MUNICIPIO", "ASC"),),
            )

    def get_municipality(self, code: int) -> DbRow | None:
        """Lê um município de qualquer UF.

        Um ponto perto da divisa pode cair num município de outra UF, que
        o mapa identifica mas a lista do evento não traz.

        Args:
            code (int): CO_MUNICIPIO_IBGE.

        Returns:
            DbRow | None: `CO_MUNICIPIO_IBGE`, `NO_MUNICIPIO` e `SG_UF`; None se
                o código não estiver cadastrado.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            "TB_MUNICIPIO",
            {"CO_MUNICIPIO_IBGE": code},
            columns=("CO_MUNICIPIO_IBGE", "NO_MUNICIPIO", "SG_UF"),
        )
