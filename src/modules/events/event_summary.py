"""Resume eventos para a lista de consulta."""

from collections.abc import Iterable
from contextlib import closing
from datetime import date, datetime
from zoneinfo import ZoneInfo

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler

_TIMEZONE = ZoneInfo("America/Sao_Paulo")


class EventSummary:
    """Monta os cartões da lista de eventos com local, período e situação.

    Args:
        None.

    Returns:
        EventSummary: Resumidor de eventos, sem estado próprio.
    """

    def summarize(self, ids: Iterable[int]) -> list[DbRow]:
        """Lê os dados dos eventos exibidos na lista de consulta.

        Args:
            ids (Iterable[int]): Eventos que o fiscal pode consultar.

        Returns:
            list[DbRow]: ID, nome, local, período e situação, por ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        ids = list(ids)
        if not ids:
            return []
        with closing(EventHandler()) as handler:
            events = handler.list_summaries(ids)

        today = datetime.now(_TIMEZONE).date()
        return [
            {
                "ID_EVENTO": event["ID_EVENTO"],
                "NO_EVENTO": event["NO_EVENTO"],
                "location": event["MUNICIPIO"] or "Local não informado",
                "period": self.format_period(event["DT_INICIO"], event["DT_FIM"]),
                "status": self.get_status(event["DT_INICIO"], event["DT_FIM"], today),
            }
            for event in events
        ]

    @staticmethod
    def format_period(start: date | None, end: date | None) -> str:
        """Descreve o período do evento.

        Args:
            start (date | None): Data de início.
            end (date | None): Data de fim.

        Returns:
            str: Uma data, um intervalo ou "Período não informado".
        """
        dates = [f"{day:%d/%m/%Y}" for day in (start, end) if day]
        # dict.fromkeys evita repetir a data de um evento de um dia.
        return " a ".join(dict.fromkeys(dates)) or "Período não informado"

    @staticmethod
    def get_status(start: date | None, end: date | None, today: date) -> str:
        """Situa o evento em relação à data atual.

        Os valores também compõem classes CSS da lista (`consulta-<situação>`).

        Args:
            start (date | None): Data de início.
            end (date | None): Data de fim.
            today (date): Data de referência.

        Returns:
            str: "previsto", "andamento", "encerrado" ou vazio quando faltam datas.
        """
        if start and today < start:
            return "previsto"
        if end and today > end:
            return "encerrado"
        return "andamento" if start and end else ""
