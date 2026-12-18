"""Testes da edição do grupo de eventos: nome, faixas, sedes e lotes novos."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from psycopg import OperationalError
from psycopg.errors import UniqueViolation

from src.modules.events.event_group_registration import EventGroupRegistration
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventError, EventGroup, EventGroupEditData
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import (
    BatchOverlapError,
    LabelBatch,
    LabelBatchChanges,
    TaggingError,
)

# Sede ligada ao evento 5, sede aguardando e lote geral do grupo 3.
SEAT = LabelBatch(3, 5, "UM_LOCAL", 1, 500, "SAL", id=1, event_name="Salvador")
WAITING = LabelBatch(3, None, "UM_LOCAL", 501, 1000, "RCF", id=2)
SHARED = LabelBatch(3, None, "TODOS", 17001, 21000, "ALL", id=3)


def edit(*rows: tuple, **fields: object) -> EventGroupEditData:
    """Formulário da edição com as faixas (id, prefixo, primeira, última, sede).

    Os campos nomeados substituem os montados das faixas.
    """
    values = {
        "name": "Copa do Mundo",
        "has_labeling_test": "1",
        "batch_ids": [str(row[0]) for row in rows],
        "batch_acronyms": [row[1] for row in rows],
        "batch_initial_numbers": [row[2] for row in rows],
        "batch_final_numbers": [row[3] for row in rows],
        "batch_event_ids": [row[4] for row in rows],
    }
    return EventGroupEditData(**{**values, **fields})


UNCHANGED = (
    (1, "SAL", "00001", "00500", "5"),
    (2, "RCF", "00501", "01000", ""),
    (3, "ALL", "17001", "21000", ""),
)


@pytest.fixture
def handlers(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Substitui as leituras e a gravação; devolve o mock da gravação."""
    monkeypatch.setattr(EventHandler, "find_event_group", lambda *_: None)
    monkeypatch.setattr(EventHandler, "list_group_event_ids", lambda *_: {5, 6})
    monkeypatch.setattr(
        LabelBatchHandler, "list_batches", lambda *_: [SEAT, WAITING, SHARED]
    )
    update = Mock(return_value=True)
    monkeypatch.setattr(EventHandler, "update_event_group", update)
    return update


def saved_changes(update: Mock) -> LabelBatchChanges:
    """Mudanças enviadas à gravação."""
    group, changes = update.call_args.args
    assert group.id == 3
    return changes


# --- Regras ---


def test_unchanged_page_only_saves_name(handlers: Mock) -> None:
    """Sem mudança nas faixas, só o grupo é gravado; o nome é normalizado."""
    group = EventGroupRegistration().update(
        3, edit(*UNCHANGED, name="  Copa  do Mundo ", has_labeling_test="0")
    )

    assert group == EventGroup(3, "Copa do Mundo", False)
    assert saved_changes(handlers) == LabelBatchChanges()


def test_changed_ranges_seats_and_deletions(handlers: Mock) -> None:
    """Só o que mudou vai para a gravação: faixa, prefixo, sede e exclusões."""
    data = edit(
        (1, "SAL", "1", "600", ""),
        (2, "REC", "00700", "01000", "6"),
        (3, "ALL", "17001", "21000", "9"),
        deleted_batch_ids=["3"],
    )

    EventGroupRegistration().update(3, data)

    changes = saved_changes(handlers)
    assert [
        (b.id, b.acronym, b.initial_number, b.final_number, b.event_id)
        for b in changes.updated
    ] == [
        (1, "SAL", 1, 600, None),
        (2, "REC", 700, 1000, 6),
    ]
    assert changes.deleted_ids == [3] and changes.added == []


@pytest.mark.parametrize(
    ("scope", "seat_event_id", "event_id", "permission"),
    [
        ("all", "", None, "TODOS"),
        ("forbidden", "", None, "NAO_PERMITIDO"),
        # O regional vale num evento do grupo, ou aguarda o cadastro dele.
        ("regional", "5", 5, "UM_LOCAL"),
        ("regional", "", None, "UM_LOCAL"),
    ],
)
def test_new_batches_come_with_the_edit(
    handlers: Mock, scope: str, seat_event_id: str, event_id, permission: str
) -> None:
    """O Novo lote do formulário é gravado junto, no evento escolhido."""
    data = edit(
        *UNCHANGED,
        scope=scope,
        seat_event_id=seat_event_id,
        label_acronyms=["BHZ"],
        label_initial_numbers=["02001"],
        label_final_numbers=["04000"],
    )

    EventGroupRegistration().update(3, data)

    (added,) = saved_changes(handlers).added
    assert (
        added.event_group_id,
        added.event_id,
        added.permission_code,
        added.acronym,
    ) == (
        3,
        event_id,
        permission,
        "BHZ",
    )


def test_case_change_of_own_name_is_accepted(
    handlers: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O próprio nome com outras maiúsculas não conta como repetido."""
    same = EventGroup(3, "copa do mundo", True)
    monkeypatch.setattr(EventHandler, "find_event_group", lambda *_: same)

    EventGroupRegistration().update(3, edit(*UNCHANGED))

    assert handlers.call_args.args[0] == EventGroup(3, "Copa do Mundo", True)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (edit(*UNCHANGED, name=" "), "Informe o nome"),
        (edit(*UNCHANGED, has_labeling_test="x"), "teste de etiquetagem"),
        (edit((1, "SAL", "9", "1", "5")), "vem antes da primeira"),
        (edit((1, "SAL", "1", "500", "8")), "Escolha um evento ativo do grupo"),
        (edit((9, "X", "1", "2", "")), "O grupo mudou"),
        (edit(*UNCHANGED, deleted_batch_ids=["7"]), "O grupo mudou"),
        (edit(*UNCHANGED, batch_event_ids=[""]), "chegaram incompletas"),
        (
            edit(*UNCHANGED, scope="event", label_initial_numbers=["1"]),
            "onde o lote vale",
        ),
        (
            edit(
                *UNCHANGED,
                scope="regional",
                seat_event_id="8",
                label_initial_numbers=["1"],
            ),
            "Escolha um evento ativo do grupo para o lote regional",
        ),
    ],
)
def test_invalid_edit_is_refused(
    handlers: Mock, data: EventGroupEditData, message: str
) -> None:
    """Campo inválido ou lista que não corresponde ao grupo não grava nada."""
    with pytest.raises(EventError, match=message):
        EventGroupRegistration().update(3, data)
    handlers.assert_not_called()


def test_name_of_other_group_is_refused(
    handlers: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O nome de outro grupo é recusado, sem gravar."""
    other = EventGroup(4, "Copa do Mundo")
    monkeypatch.setattr(EventHandler, "find_event_group", lambda *_: other)

    with pytest.raises(EventError, match='Já existe o grupo "Copa do Mundo".'):
        EventGroupRegistration().update(3, edit(*UNCHANGED))
    handlers.assert_not_called()


@pytest.mark.parametrize(
    ("result", "message", "unavailable"),
    [
        (False, "O grupo mudou", False),
        (UniqueViolation(), "Já existe o grupo", False),
        (TaggingError("deixaria de fora etiquetas"), "deixaria de fora", False),
        (BatchOverlapError(SEAT, WAITING), "se sobrepõe à do lote RCF", False),
        (OperationalError(), "Não foi possível gravar", True),
    ],
)
def test_write_refusals(
    handlers: Mock, result: object, message: str, unavailable: bool
) -> None:
    """As recusas da gravação viram mensagem; o banco fora do ar, falha."""
    if isinstance(result, Exception):
        handlers.side_effect = result
    else:
        handlers.return_value = result

    with pytest.raises(EventError, match=message) as error:
        EventGroupRegistration().update(3, edit(*UNCHANGED))
    assert error.value.unavailable is unavailable


# --- Gravação ---


class FakeDb:
    """Lotes e etiquetas usadas em memória, para EventHandler."""

    def __init__(self, used: dict[int, list[str]] | None = None) -> None:
        self.rows = {
            batch.id: {
                **batch.columns(),
                "ID_LOTE_ETIQUETA": batch.id,
                "ID_ARTE_ETIQUETA": None,
            }
            for batch in (SEAT, WAITING, SHARED)
        }
        self.used = used or {}
        self.updated: list[tuple] = []
        self.deleted: list[int] = []
        self.inserted: list[dict] = []

    def select(self, table, where=None, **_options):
        where = dict(where or {})
        if table == "TB_GRUPO_EVENTO":
            return [{"ID_GRUPO_EVENTO": 3}]
        if table == "TB_ETIQUETA":
            codes = self.used.get(where["ID_LOTE_ETIQUETA"], [])
            return [{"CO_ETIQUETA": code} for code in codes]
        rows = list(self.rows.values())
        if "ID_LOTE_ETIQUETA__in" in where:
            rows = [
                r
                for r in rows
                if r["ID_LOTE_ETIQUETA"] in where["ID_LOTE_ETIQUETA__in"]
            ]
        if "NU_INICIAL__lte" in where:
            rows = [
                r
                for r in rows
                if r["NU_INICIAL"] <= where["NU_INICIAL__lte"]
                and r["NU_FINAL"] >= where["NU_FINAL__gte"]
            ]
        return [dict(r) for r in rows]

    def update(self, table, data, where):
        if table == "TB_ETIQUETA_LOTE":
            self.rows[where["ID_LOTE_ETIQUETA"]].update(data)
            self.updated.append((where["ID_LOTE_ETIQUETA"], data))
        return 1

    def delete(self, table, where):
        for batch_id in where.get("ID_LOTE_ETIQUETA__in", []):
            self.rows.pop(batch_id)
            self.deleted.append(batch_id)
        return 1

    def insert(self, table, data, **_options):
        self.inserted.append(data)
        return {"ID_LOTE_ETIQUETA": 99}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch):
    """Liga EventHandler a um FakeDb, com etiquetas usadas por lote."""

    def _fake(used: dict[int, list[str]] | None = None) -> FakeDb:
        db = FakeDb(used)
        monkeypatch.setattr(EventHandler, "_unit_of_work", lambda _: nullcontext())
        for method, function in {
            "_select_batch": db.select,
            "_update_row": db.update,
            "_delete_batch": db.delete,
            "_insert_row": db.insert,
        }.items():
            monkeypatch.setattr(
                EventHandler, method, lambda _h, *a, _f=function, **k: _f(*a, **k)
            )
        return db

    return _fake


def changed(batch: LabelBatch, **values: object) -> LabelBatch:
    """Cópia do lote com os valores pedidos."""
    return LabelBatch(**{**batch.__dict__, **values})


def test_prefix_of_used_batch_can_be_corrected(fake) -> None:
    """O prefixo muda mesmo com etiquetas usadas: os números continuam."""
    db = fake({1: ["00015"]})
    changes = LabelBatchChanges(updated=[changed(SEAT, acronym="SSA")])

    assert EventHandler().update_event_group(EventGroup(3, "Copa", True), changes)
    assert db.rows[1]["SG_LOTE"] == "SSA"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (LabelBatchChanges(updated=[changed(SEAT, initial_number=20)]), "como a 00015"),
        (LabelBatchChanges(updated=[changed(SEAT, event_id=None)]), "mudar de evento"),
        (LabelBatchChanges(deleted_ids=[1]), "não pode ser excluído"),
    ],
)
def test_used_labels_limit_the_edit(
    fake, changes: LabelBatchChanges, message: str
) -> None:
    """Etiqueta usada não fica fora da faixa, não muda de sede nem é apagada."""
    db = fake({1: ["00015"]})

    with pytest.raises(TaggingError, match=message):
        EventHandler().update_event_group(EventGroup(3, "Copa", True), changes)
    assert db.updated == [] and db.deleted == []


def test_ranges_may_swap_numbers(fake) -> None:
    """A sobreposição é conferida no fim: duas faixas podem trocar números."""
    db = fake()
    changes = LabelBatchChanges(
        updated=[
            changed(SEAT, initial_number=501, final_number=1000),
            changed(WAITING, initial_number=1, final_number=500),
        ]
    )

    assert EventHandler().update_event_group(EventGroup(3, "Copa", True), changes)
    assert db.rows[1]["NU_INICIAL"] == 501 and db.rows[2]["NU_INICIAL"] == 1


def test_overlap_after_the_edit_is_refused(fake) -> None:
    """A faixa que invade a de outro lote do grupo é recusada."""
    fake()
    changes = LabelBatchChanges(updated=[changed(SEAT, final_number=17500)])

    with pytest.raises(BatchOverlapError):
        EventHandler().update_event_group(EventGroup(3, "Copa", True), changes)


@pytest.mark.parametrize(
    "new",
    [
        # O mesmo prefixo nunca repete números no grupo.
        LabelBatch(3, None, "UM_LOCAL", 600, 700, "RCF"),
        # Outro prefixo só repete se nunca valer no mesmo evento.
        LabelBatch(3, 5, "UM_LOCAL", 600, 700, "OUTRO"),
    ],
)
def test_new_batch_meets_the_edited_one(fake, new: LabelBatch) -> None:
    """O lote novo é conferido contra as faixas como ficam depois da edição."""
    db = fake()
    # A sede RCF (00501 a 01000), que aguardava, passa ao evento 5 na mesma edição.
    changes = LabelBatchChanges(updated=[changed(WAITING, event_id=5)], added=[new])

    with pytest.raises(BatchOverlapError, match="do lote RCF"):
        EventHandler().update_event_group(EventGroup(3, "Copa", True), changes)
    assert db.inserted == []


def test_missing_batch_saves_nothing(fake) -> None:
    """Se um lote sumiu, nenhuma mudança do grupo é gravada."""
    db = fake()
    changes = LabelBatchChanges(updated=[changed(SEAT, id=42)], deleted_ids=[2])

    assert not EventHandler().update_event_group(EventGroup(3, "Copa", True), changes)
    assert db.updated == [] and db.deleted == []


def test_deleted_and_added_batches(fake) -> None:
    """Exclusões e lotes novos são gravados na mesma edição."""
    db = fake()
    new = LabelBatch(3, None, "NAO_PERMITIDO", 21001, 25000, "NAO")
    changes = LabelBatchChanges(deleted_ids=[2], added=[new])

    assert EventHandler().update_event_group(EventGroup(3, "Copa", True), changes)
    assert db.deleted == [2]
    assert [row["NU_INICIAL"] for row in db.inserted] == [21001]
