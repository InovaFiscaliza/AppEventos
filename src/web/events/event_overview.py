"""Página inicial de um evento (período, local, equipe, grupo e etiquetas) e capa do grupo."""

import logging
from contextlib import closing
from datetime import date, datetime

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.common.models import (
    RECORD_PENDING,
    RECORD_SETTLED,
    TICKET_CLOSED,
    TICKET_IN_PROGRESS,
    TICKET_PENDING,
    TICKET_REPORTED,
)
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
            `numbers` (event_numbers), `group`, `siblings` (EventSummary) e `label_models` (lotes que valem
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
        "numbers": event_numbers(
            event["REGISTROS"], valid, bool(event["IC_TESTE_ETIQUETAGEM"])
        ),
        "group": event["GRUPO"],
        "siblings": [EventSummary.from_row(row) for row in event["EVENTOS_GRUPO"]],
        "label_models": LabelBatch.group_by_model(valid),
    }


def event_numbers(
    records: dict[str, dict[str, int]], batches: list[LabelBatch], has_test: bool
) -> list[dict]:
    """Manipulação: resume em números os registros, os tickets e as etiquetas.

    Args:
        records (dict[str, dict[str, int]]): Resultado de
            EventHandler.count_records.
        batches (list[LabelBatch]): Lotes que valem no evento.
        has_test (bool): Se o evento tem teste de etiquetagem. Sem ele, os
            testes, os dispositivos e as etiquetas só aparecem se houver algum.

    Returns:
        list[dict]: Quadros na ordem da tela, com `title`, `icon` (classe
            `icone-*`), `total` e `parts`, os pares (rótulo, quantidade) que
            somam o total; vazia nos testes, que não têm situação. As faixas
            autorizadas vêm no quadro das UTEs, mas não entram no total de atos.
            O das etiquetas traz também `used`, as já usadas de cada parte, e
            `total_used`, a soma delas.
    """
    tickets = records["tickets"]
    ticket_parts = [
        ("Pendentes", tickets.get(TICKET_PENDING, 0)),
        ("Em andamento", tickets.get(TICKET_IN_PROGRESS, 0)),
        ("Relatados", tickets.get(TICKET_REPORTED, 0)),
        ("Concluídos", tickets.get(TICKET_CLOSED, 0)),
    ]
    tagging = records["tagging"]
    tests = _number_box("Testes de etiquetagem", "teste-e-etiquetagem", [])
    tests["total"] = tagging["tests"]
    # Um teste pode ter vários equipamentos.
    devices = _number_box(
        "Dispositivos registrados",
        "dispositivo",
        [
            ("Homologados", tagging["approved_devices"]),
            ("Não homologados", tagging["devices"] - tagging["approved_devices"]),
        ],
    )
    ute_parts = [("Só deste evento", records["utes"]["event"])]
    if "group" in records["utes"]:
        ute_parts.append(("De todo o grupo", records["utes"]["group"]))
    utes = _number_box("Atos de UTE", "ute", ute_parts)
    utes["parts"] = [*ute_parts, ("Faixas autorizadas", records["utes"]["bands"])]
    labels = _labels_box(batches)
    return [
        *([tests, devices] if has_test or tests["total"] else []),
        _number_box(
            "Emissões suspeitas",
            "emissao-suspeita",
            _record_parts(records["emissions"], "Concluídas"),
        ),
        _number_box(
            "Incidentes", "incidente", _record_parts(records["issues"], "Concluídos")
        ),
        _number_box("Tickets", "tickets", ticket_parts),
        utes,
        *([labels] if has_test or labels["total"] else []),
    ]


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


def _number_box(title: str, icon: str, parts: list[tuple[str, int]]) -> dict:
    """Manipulação: monta um quadro de event_numbers.

    Args:
        title (str): Título do quadro.
        icon (str): Final da classe `icone-*`.
        parts (list[tuple[str, int]]): Rótulo e quantidade de cada parte.

    Returns:
        dict: `title`, `icon`, `total` (soma das partes) e `parts`.
    """
    total = sum(quantity for _, quantity in parts)
    return {"title": title, "icon": icon, "total": total, "parts": parts}


def _record_parts(counts: dict[str, int], settled_label: str) -> list[tuple[str, int]]:
    """Manipulação: separa as emissões ou os incidentes pela situação.

    Args:
        counts (dict[str, int]): Quantidade por CO_SITUACAO (TB_SITUACAO).
        settled_label (str): Rótulo dos já concluídos, no gênero do registro.

    Returns:
        list[tuple[str, int]]: Pendentes e concluídos.
    """
    return [
        ("Pendentes", counts.get(RECORD_PENDING, 0)),
        (settled_label, counts.get(RECORD_SETTLED, 0)),
    ]


def _labels_box(batches: list[LabelBatch]) -> dict:
    """Manipulação: soma as etiquetas, e as já usadas, pela permissão de uso.

    As usadas de um lote do grupo contam os testes de todos os eventos dele, que
    dividem a mesma numeração.

    Args:
        batches (list[LabelBatch]): Lotes que valem no evento.

    Returns:
        dict: Quadro de _number_box com `used` e `total_used`. As partes são as
            só do evento, as de todo o grupo e as proibidas, sem as que não
            existem.
    """
    totals: dict[str, int] = {}
    used: dict[str, int] = {}
    order = ("Só deste evento", "De todo o grupo", "Uso proibido")
    for batch in batches:
        if batch.permission_code == "NAO_PERMITIDO":
            label = order[2]
        else:
            label = order[1] if batch.event_id is None else order[0]
        quantity = batch.final_number - batch.initial_number + 1
        totals[label] = totals.get(label, 0) + quantity
        used[label] = used.get(label, 0) + batch.used
    parts = [(label, totals[label]) for label in order if label in totals]
    box = _number_box("Etiquetas em uso", "etiqueta", parts)
    return {**box, "used": used, "total_used": sum(used.values())}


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
