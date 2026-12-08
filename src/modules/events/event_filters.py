"""Filtros da lista de eventos da consulta: leitura dos campos e aplicação."""

import unicodedata
from dataclasses import dataclass
from datetime import date

from src.modules.events.models import Event


@dataclass(frozen=True)
class EventFilters:
    """Filtros da lista de eventos da consulta.

    Args:
        name (str | None): Trecho do nome do evento, sem diferença de
            maiúsculas nem de acentos.
        state (str | None): Sigla da UF do município do evento.
        start_date (date | None): Início do período procurado.
        end_date (date | None): Fim do período procurado.
        active (bool | None): True só ativos, False só desativados
            (IC_ATIVO = 0) e None os dois.

    Returns:
        EventFilters: Filtros; os campos None não restringem a lista.
    """

    name: str | None = None
    state: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    active: bool | None = None

    @classmethod
    def parse(
        cls, *, name: str, state: str, start_date: str, end_date: str, active: str
    ) -> tuple["EventFilters", str | None]:
        """Converte os campos recebidos do formulário de pesquisa.

        Args:
            name (str): Trecho do nome, ou texto vazio.
            state (str): Sigla da UF, ou texto vazio.
            start_date (str): Data inicial em formato ISO, ou texto vazio.
            end_date (str): Data final em formato ISO, ou texto vazio.
            active (str): "1" só ativos, "0" só desativados; outro valor, os dois.

        Returns:
            tuple[EventFilters, str | None]: Filtros válidos e a mensagem do
                problema encontrado, se houver. Uma data inválida é ignorada.
        """
        dates = []
        error = None
        for value in (start_date, end_date):
            try:
                dates.append(date.fromisoformat(value) if value else None)
            except ValueError:
                dates.append(None)
                error = "Informe as datas no formato dd/mm/aaaa."
        start, end = dates
        if start and end and start > end:
            error = "A data inicial do filtro é posterior à final."
        filters = cls(
            name=name.strip() or None,
            state=state.strip().upper() or None,
            start_date=start,
            end_date=end,
            active={"1": True, "0": False}.get(active),
        )
        return filters, error

    @property
    def is_applied(self) -> bool:
        """Indica se algum filtro foi informado.

        Args:
            None.

        Returns:
            bool: True quando há ao menos um filtro.
        """
        return any((self.name, self.state, self.start_date, self.end_date)) or (
            self.active is not None
        )

    def apply(self, events: list[Event]) -> list[Event]:
        """Mantém só os eventos que atendem a todos os filtros.

        O filtro de datas mantém os eventos cujo período se sobrepõe ao
        procurado. Um evento com só uma das datas é tratado como de um dia, e
        um evento sem datas sai da lista quando há filtro de datas.

        Args:
            events (list[Event]): Eventos da lista de consulta.

        Returns:
            list[Event]: Eventos que atendem aos filtros, na mesma ordem.
        """
        return [event for event in events if self._is_match(event)]

    @staticmethod
    def list_states(events: list[Event]) -> list[str]:
        """Lista as UFs dos eventos, para as opções do filtro de estado.

        Args:
            events (list[Event]): Eventos da lista de consulta.

        Returns:
            list[str]: Siglas sem repetição, em ordem alfabética.
        """
        return sorted({event.state for event in events if event.state})

    def _is_match(self, event: Event) -> bool:
        """Indica se um evento atende aos filtros.

        Args:
            event (Event): Evento da lista de consulta.

        Returns:
            bool: True quando o evento atende a todos os filtros.
        """
        if self.active is not None and event.is_active != self.active:
            return False
        if self.name and _comparable(self.name) not in _comparable(event.name):
            return False
        if self.state and event.state != self.state:
            return False
        if not (self.start_date or self.end_date):
            return True
        start = event.start_date or event.end_date
        end = event.end_date or event.start_date
        if start is None or end is None:
            return False
        return not (
            (self.start_date and end < self.start_date)
            or (self.end_date and start > self.end_date)
        )


def _comparable(text: str) -> str:
    """Prepara um texto para comparação sem maiúsculas nem acentos.

    Args:
        text (str): Texto digitado ou gravado, como "São João".

    Returns:
        str: Texto comparável, como "sao joao".
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(
        char for char in decomposed if not unicodedata.combining(char)
    ).casefold()
