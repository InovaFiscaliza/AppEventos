"""Página inicial de um evento (período, local, equipe, grupo e etiquetas) e capa do grupo."""

import logging
from contextlib import closing
from datetime import date, datetime

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventSummary
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch
from src.web.common.record_form import TIMEZONE

logger = logging.getLogger(__name__)


def event_overview(event_id: int) -> dict | None:
    """Coleta: lê os dados que a página inicial mostra do evento escolhido.

    Args:
        event_id (int): Evento escolhido.

    Returns:
        dict | None: Resultado de overview_context; None se o evento não
            existir ou o banco falhar.
    """
    try:
        with closing(EventHandler()) as handler:
            event = handler.get_event_overview(event_id)
        if event is None:
            return None
        with closing(LabelBatchHandler()) as handler:
            batches = handler.list_batches(event_id, event["ID_GRUPO_EVENTO"])
    except Error:
        logger.exception("Falha ao ler o evento da página inicial.")
        return None
    return overview_context(event, batches, datetime.now(TIMEZONE).date())


def overview_context(event: DbRow, batches: list[LabelBatch], today: date) -> dict:
    """Manipulação: prepara o evento para exibição.

    Args:
        event (DbRow): Resultado de EventHandler.get_event_overview.
        batches (list[LabelBatch]): Lotes do evento e do grupo dele.
        today (date): Data de referência.

    Returns:
        dict: `event` (a linha lida), `status`, `timeline`, `team`
            (`name`, `initials` e `coordinates`, com o coordenador primeiro),
            `group`, `siblings` (EventSummary) e `label_models` (lotes que valem
            no evento, por modelo).
    """
    start, end = event["DT_INICIO"], event["DT_FIM"]
    team = [
        {
            "name": fiscal["NO_FISCAL"],
            "initials": _initials(fiscal["NO_FISCAL"]),
            "coordinates": fiscal["ID_FISCAL"] == event["ID_FISCAL_RESPONSAVEL"],
        }
        for fiscal in event["FISCAIS"]
    ]
    valid = [batch for batch in batches if batch.is_valid_in(event["ID_EVENTO"])]
    return {
        "event": event,
        "timeline": event_timeline(start, end, today),
        "team": sorted(team, key=lambda fiscal: not fiscal["coordinates"]),
        "group": event["GRUPO"],
        "siblings": [EventSummary.from_row(row) for row in event["EVENTOS_GRUPO"]],
        "label_models": LabelBatch.group_by_model(valid),
    }


def event_timeline(start: date | None, end: date | None, today: date) -> dict | None:
    """Manipulação: situa o dia de hoje no período do evento.

    Args:
        start (date | None): Primeiro dia.
        end (date | None): Último dia.
        today (date): Data de referência.

    Returns:
        dict | None: `status` (como em EventSummary.status), `text` ("Dia 3 de
            10") e `percent` já decorrido. None se faltar alguma das datas.
    """
    if start is None or end is None:
        return None
    if today < start:
        text = "Começa " + _distance((start - today).days, "amanhã", "em")
        return {"status": "previsto", "text": text, "percent": 0}
    if today > end:
        text = "Terminou " + _distance((today - end).days, "ontem", "há")
        return {"status": "encerrado", "text": text, "percent": 100}
    total = (end - start).days + 1
    day = (today - start).days + 1
    return {
        "status": "andamento",
        "text": f"Dia {day} de {total}",
        "percent": round(100 * day / total),
    }


def group_summary(events: list[EventSummary], today: date) -> dict:
    """Manipulação: resume os eventos de um grupo para a capa da página dele.

    Args:
        events (list[EventSummary]): Eventos ativos do grupo.
        today (date): Data de referência.

    Returns:
        dict: `start` e `end` (primeiro início e último fim), `timeline` (como
            em event_timeline, nesse período) e `places` (quantos municípios).
    """
    start = min((e.start_date for e in events if e.start_date), default=None)
    end = max((e.end_date for e in events if e.end_date), default=None)
    return {
        "start": start,
        "end": end,
        "timeline": event_timeline(start, end, today),
        "places": len({e.municipality for e in events if e.municipality}),
    }


def _distance(days: int, next_day: str, preposition: str) -> str:
    """Manipulação: escreve uma distância em dias.

    Args:
        days (int): Quantidade de dias, a partir de 1.
        next_day (str): Texto usado para um dia, como "amanhã".
        preposition (str): Palavra antes da quantidade, como "em" ou "há".

    Returns:
        str: "amanhã" ou "em 5 dias".
    """
    return next_day if days == 1 else f"{preposition} {days} dias"


def _initials(name: str) -> str:
    """Manipulação: iniciais do primeiro e do último nome.

    Args:
        name (str): Nome completo.

    Returns:
        str: Uma ou duas letras maiúsculas; vazio sem nome.
    """
    words = name.split()
    return "".join(word[0] for word in dict.fromkeys(words[:1] + words[-1:])).upper()
