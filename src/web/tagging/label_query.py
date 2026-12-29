"""Consulta de uma etiqueta vista em campo: de qual equipamento ela é."""

import logging
from contextlib import closing

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.events.event_handler import EventHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_search import LabelMatch, LabelSearch
from src.modules.tagging.models import LabelBatch, TaggingError
from src.modules.tagging.tagging_handler import TaggingHandler
from src.web.common.record_form import TIMEZONE, attachment_items
from src.web.tagging.tagging_pages import tagging_observation

logger = logging.getLogger(__name__)


def label_query_context(
    event_id: int, events: list[DbRow], number: str, acronym: str
) -> dict:
    """Coleta: procura a etiqueta nos lotes que valem no evento.

    São os do evento e os que valem em todo o grupo dele.

    Args:
        event_id (int): Evento consultado.
        events (list[DbRow]): Eventos ativos, com `ID_EVENTO` e `NO_EVENTO`.
        number (str): O que foi digitado; vazio só mostra o formulário.
        acronym (str): Prefixo escolhido na lista.

    Returns:
        dict: `label_models` (os lotes, por modelo), `label_acronyms` (prefixos
            para a lista) e, com um número, `matches` (label_result) e
            `searched_label`, ou `error`. Só `form_unavailable` se o banco falhar.
    """
    try:
        with closing(EventHandler()) as handler:
            event = handler.get_event(event_id)
        with closing(LabelBatchHandler()) as handler:
            batches = handler.list_batches(event_id, event and event["ID_GRUPO_EVENTO"])
        batches = [batch for batch in batches if batch.is_valid_in(event_id)]
        context: dict = {
            "label_models": LabelBatch.group_by_model(batches),
            "label_acronyms": list(
                dict.fromkeys(batch.acronym for batch in batches if batch.acronym)
            ),
        }
        if not number.strip():
            return context
        try:
            wanted, value = LabelSearch.parse(number, acronym)
        except TaggingError as error:
            return {**context, "error": str(error)}
        found = LabelSearch.find_batches(batches, wanted, value, event_id)
        with closing(TaggingHandler()) as handler:
            used = handler.list_used_labels([b.id for b in found if b.id], None)
            matches = LabelSearch.match_tests(found, value, used)
            tests = {
                match.test_id: _read_test(handler, match.test_id)
                for match in matches
                if match.test_id
            }
    except Error:
        logger.exception("Falha ao procurar a etiqueta.")
        return {"form_unavailable": True}
    names = {row["ID_EVENTO"]: row["NO_EVENTO"] for row in events}
    return {
        **context,
        "searched_label": f"{wanted} {value:05d}".strip(),
        "matches": [
            label_result(match, tests.get(match.test_id), event_id, names)
            for match in matches
        ],
    }


def label_result(
    match: LabelMatch, test: DbRow | None, event_id: int, event_names: dict[int, str]
) -> dict:
    """Manipulação: prepara uma etiqueta achada e o equipamento dela.

    Args:
        match (LabelMatch): Lote, número e teste.
        test (DbRow | None): Resultado de _read_test; None sem teste.
        event_id (int): Evento consultado.
        event_names (dict[int, str]): Nome dos eventos ativos, pelo ID.

    Returns:
        dict: `batch`, `number` (com cinco dígitos), `status` e, com teste,
            `equipment`. O status é "registrada" (teste deste evento),
            "outro_evento" (teste de outro evento do grupo) ou "sem_teste".
    """
    result: dict = {"batch": match.batch, "number": f"{match.number:05d}"}
    if test is None:
        return {**result, "status": "sem_teste"}
    is_here = test["ID_EVENTO"] == event_id
    observation = tagging_observation(test)
    attachments = attachment_items(test["ANEXOS"], "ID_TESTE_ETIQUETAGEM_ANEXO")
    return {
        **result,
        "status": "registrada" if is_here else "outro_evento",
        "equipment": {
            "test_id": test["ID_TESTE_ETIQUETAGEM"],
            "event_id": test["ID_EVENTO"],
            # None: evento desativado, que não pode ser aberto.
            "event_name": event_names.get(test["ID_EVENTO"]),
            "type": observation.get("tpEquipamento")
            or test["DE_TIPO_EQUIPAMENTO"]
            or test["CO_TIPO_EQUIPAMENTO"],
            "quantity": test["QT_EQUIPAMENTO"],
            "is_approved": test["IC_EQUIPAMENTO_HOMOLOGADO"] == 1,
            "approval_number": observation.get("codHomologacao"),
            "notes": observation.get("textObservacao"),
            "entity": test["ENTIDADE"]["NO_ENTIDADE"] if test["ENTIDADE"] else None,
            "location": test["DE_LOCAL"],
            "labels": test["ETIQUETAS"],
            "fiscais": test["NOMES_FISCAIS"],
            "created_at": test["DH_CRIACAO"].astimezone(TIMEZONE),
            # A foto só abre no evento escolhido, como os outros anexos.
            "photos": [item for item in attachments if item["thumbnail"] and is_here],
        },
    }


def _read_test(handler: TaggingHandler, test_id: int) -> DbRow | None:
    """Coleta: lê o teste com os nomes de quem participou.

    Args:
        handler (TaggingHandler): Handler com a sessão aberta.
        test_id (int): ID_TESTE_ETIQUETAGEM.

    Returns:
        DbRow | None: O de TaggingHandler.get_record, com `NOMES_FISCAIS`; None se
            o teste foi excluído durante a consulta.
    """
    test = handler.get_record(test_id)
    if test is None:
        return None
    return {**test, "NOMES_FISCAIS": handler.list_fiscal_names(test["FISCAIS"])}
