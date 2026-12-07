"""Resume eventos para a lista de consulta."""

from collections.abc import Iterable
from contextlib import closing
from datetime import date, datetime
from zoneinfo import ZoneInfo

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventFilters

_TIMEZONE = ZoneInfo("America/Sao_Paulo")


class EventSummary:
    """Monta os cartões da lista de eventos com local, período e situação.

    Args:
        None.

    Returns:
        EventSummary: Resumidor de eventos, sem estado próprio.
    """

    def summarize(self, ids: Iterable[int] | None = None) -> list[DbRow]:
        """Lê os dados dos eventos exibidos na lista de consulta.

        Args:
            ids (Iterable[int] | None): Eventos a resumir, ou None para todos.

        Returns:
            list[DbRow]: ID, nome, local, UF, coordenador, datas, período e
                situação, por ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        ids = None if ids is None else list(ids)
        if ids == []:
            return []
        with closing(EventHandler()) as handler:
            events = handler.list_summaries(ids)

        today = datetime.now(_TIMEZONE).date()
        return [
            {
                "ID_EVENTO": event["ID_EVENTO"],
                "NO_EVENTO": event["NO_EVENTO"],
                "location": event["MUNICIPIO"] or "Local não informado",
                "state": event["SG_UF"],
                "coordinator": event["COORDENADOR"],
                "start_date": event["DT_INICIO"],
                "end_date": event["DT_FIM"],
                "period": self.format_period(event["DT_INICIO"], event["DT_FIM"]),
                "status": self.get_status(event["DT_INICIO"], event["DT_FIM"], today),
            }
            for event in events
        ]

    @staticmethod
    def list_states(summaries: list[DbRow]) -> list[str]:
        """Lista as UFs dos eventos, para as opções do filtro.

        Args:
            summaries (list[DbRow]): Eventos resumidos por `summarize`.

        Returns:
            list[str]: Siglas sem repetição, em ordem alfabética.
        """
        return sorted({str(event["state"]) for event in summaries if event["state"]})

    @staticmethod
    def filter(summaries: list[DbRow], filters: EventFilters) -> list[DbRow]:
        """Aplica os filtros da consulta aos eventos resumidos.

        O filtro de datas mantém os eventos cujo período se sobrepõe ao
        procurado. Um evento com só uma das datas é tratado como de um dia, e
        um evento sem datas sai da lista quando há filtro de datas.

        Args:
            summaries (list[DbRow]): Eventos resumidos por `summarize`.
            filters (EventFilters): Filtros informados.

        Returns:
            list[DbRow]: Eventos que atendem a todos os filtros, na mesma ordem.
        """
        return [event for event in summaries if EventSummary._matches(event, filters)]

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

    @staticmethod
    def _matches(event: DbRow, filters: EventFilters) -> bool:
        """Indica se um evento resumido atende aos filtros.

        Args:
            event (DbRow): Evento resumido por `summarize`.
            filters (EventFilters): Filtros informados.

        Returns:
            bool: True quando o evento atende a todos os filtros.
        """
        if filters.state and event["state"] != filters.state:
            return False
        if not (filters.start_date or filters.end_date):
            return True
        start = event["start_date"] or event["end_date"]
        end = event["end_date"] or event["start_date"]
        if start is None:
            return False
        return not (
            (filters.start_date and end < filters.start_date)
            or (filters.end_date and start > filters.end_date)
        )
