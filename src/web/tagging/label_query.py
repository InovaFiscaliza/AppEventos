"""Consulta de etiquetas: de qual equipamento é a vista em campo e quais já foram usadas."""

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
    event_id: int, events: list[DbRow], number: str | None, acronym: str
) -> dict:
    """Coleta: procura a etiqueta, ou lista as usadas, nos lotes que valem no evento.

    São os do evento e os que valem em todo o grupo dele.

    Args:
        event_id (int): Evento consultado.
        events (list[DbRow]): Eventos ativos, com `ID_EVENTO` e `NO_EVENTO`.
        number (str | None): O que foi digitado; vazio lista as etiquetas usadas
            e None, sem busca, só mostra o formulário.
        acronym (str): Prefixo escolhido na lista.

    Returns:
        dict: `label_models` (os lotes, por modelo), `label_acronyms` (prefixos
            para a lista) e, conforme a busca, `matches` (label_result) e
            `searched_label`; `used_labels` (used_label) e `label_total`, quantas
            existem; ou `error`. Só `form_unavailable` se o banco falhar.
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
        if number is None:
            return context
        names = {row["ID_EVENTO"]: row["NO_EVENTO"] for row in events}
        if not number.strip():
            batches = [b for b in batches if LabelSearch.has_acronym(b, acronym)]
            return {
                **context,
                "used_labels": _read_used_labels(batches, event_id, names),
                "label_total": sum(
                    batch.final_number - batch.initial_number + 1 for batch in batches
                ),
            }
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
            "type": _equipment_type(test),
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


def used_label(
    batch: LabelBatch,
    code: str,
    test: DbRow,
    event_id: int,
    event_names: dict[int, str],
) -> dict:
    """Manipulação: prepara uma linha da lista de etiquetas usadas.

    Args:
        batch (LabelBatch): Lote da etiqueta.
        code (str): Número como gravado no teste.
        test (DbRow): Linha de TaggingHandler.list_labeled_tests.
        event_id (int): Evento consultado.
        event_names (dict[int, str]): Nome dos eventos ativos, pelo ID.

    Returns:
        dict: `acronym`, `number` (com cinco dígitos), `is_forbidden`, `type`,
            `entity`, `location` e `other_event`, o nome do outro evento do grupo
            em que ela foi usada, ou None se foi neste.
    """
    other = None
    if test["ID_EVENTO"] != event_id:
        other = event_names.get(test["ID_EVENTO"], "um evento desativado")
    return {
        "acronym": batch.acronym or "",
        "number": f"{int(code):05d}",
        "is_forbidden": batch.permission_code == "NAO_PERMITIDO",
        "type": _equipment_type(test),
        "entity": test["NO_ENTIDADE"],
        "location": test["DE_LOCAL"],
        "other_event": other,
    }


def _equipment_type(test: DbRow) -> str:
    """Manipulação: nome do equipamento, o digitado se o tipo for "Outros".

    Args:
        test (DbRow): Teste com `TX_OBSERVACAO` e as colunas do tipo.

    Returns:
        str: Tipo do equipamento.
    """
    return (
        tagging_observation(test).get("tpEquipamento")
        or test["DE_TIPO_EQUIPAMENTO"]
        or test["CO_TIPO_EQUIPAMENTO"]
    )


def _read_used_labels(
    batches: list[LabelBatch], event_id: int, event_names: dict[int, str]
) -> list[dict]:
    """Coleta: lê as etiquetas usadas dos lotes e o equipamento de cada uma.

    Args:
        batches (list[LabelBatch]): Lotes que valem no evento, já filtrados.
        event_id (int): Evento consultado.
        event_names (dict[int, str]): Nome dos eventos ativos, pelo ID.

    Returns:
        list[dict]: Itens de used_label em ordem de número.

    Raises:
        psycopg.Error: Se a consulta ao PostgreSQL falhar.
    """
    by_id = {batch.id: batch for batch in batches if batch.id}
    with closing(TaggingHandler()) as handler:
        used = handler.list_used_labels(list(by_id), None)
        rows = handler.list_labeled_tests(
            list({row["ID_TESTE_ETIQUETAGEM"] for row in used})
        )
    tests = {row["ID_TESTE_ETIQUETAGEM"]: row for row in rows}
    return [
        used_label(
            by_id[row["ID_LOTE_ETIQUETA"]],
            row["CO_ETIQUETA"],
            tests[row["ID_TESTE_ETIQUETAGEM"]],
            event_id,
            event_names,
        )
        for row in sorted(used, key=lambda row: int(row["CO_ETIQUETA"]))
        # O teste pode ter sido excluído entre as duas leituras.
        if row["ID_TESTE_ETIQUETAGEM"] in tests
    ]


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
