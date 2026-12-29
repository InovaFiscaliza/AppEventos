"""Testes da edição do grupo de eventos: nome, faixas, sedes e lotes novos."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from doubles import stub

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
    stub(
        monkeypatch,
        EventHandler,
        find_event_group=None,
        list_group_event_ids={5, 6},
        list_tested_events=[],
    )
    stub(monkeypatch, LabelBatchHandler, list_batches=[SEAT, WAITING, SHARED])
    update = Mock(return_value=True)
    stub(monkeypatch, EventHandler, update_event_group=update)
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


def new_ranges(*rows: tuple[str, str, str]) -> dict[str, list[str]]:
    """Faixas novas (permissão, evento, prefixo), cada uma com dez números."""
    return {
        "label_scopes": [row[0] for row in rows],
        "label_event_ids": [row[1] for row in rows],
        "label_acronyms": [row[2] for row in rows],
        "label_initial_numbers": [str(2001 + 10 * i) for i in range(len(rows))],
        "label_final_numbers": [str(2010 + 10 * i) for i in range(len(rows))],
    }


def test_new_ranges_of_any_permission_come_with_the_edit(handlers: Mock) -> None:
    """Numa edição entram faixas de todas as permissões, cada uma no lugar dela."""
    rows = [
        ("all", "", "ALL"),
        ("forbidden", "", "NAO"),
        # A de um local vale num evento do grupo, ou aguarda o cadastro dele.
        ("waiting", "5", "BHZ"),
        ("waiting", "", "BRS"),
        ("waiting", "6", "BHZ"),
    ]

    EventGroupRegistration().update(3, edit(*UNCHANGED, **new_ranges(*rows)))

    added = saved_changes(handlers).added
    assert {batch.event_group_id for batch in added} == {3}
    assert [(b.event_id, b.permission_code, b.acronym) for b in added] == [
        (None, "TODOS", "ALL"),
        (None, "NAO_PERMITIDO", "NAO"),
        (5, "UM_LOCAL", "BHZ"),
        (None, "UM_LOCAL", "BRS"),
        (6, "UM_LOCAL", "BHZ"),
    ]


def test_group_keeps_the_test_its_events_have(
    handlers: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O grupo não perde o teste enquanto um evento dele o tiver."""
    stub(monkeypatch, EventHandler, list_tested_events=["Copa - Salvador"])

    with pytest.raises(EventError, match="evento dele com teste: Copa - Salvador"):
        EventGroupRegistration().update(3, edit(*UNCHANGED, has_labeling_test="0"))
    handlers.assert_not_called()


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
        (edit(*UNCHANGED, **new_ranges(("event", "", "X"))), "onde cada faixa"),
        (
            edit(*UNCHANGED, **new_ranges(("waiting", "8", "X"))),
            "Escolha um evento ativo do grupo para a faixa X",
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
    stub(monkeypatch, EventHandler, find_event_group=other)

    with pytest.raises(EventError, match='Já existe o grupo "Copa do Mundo".'):
        EventGroupRegistration().update(3, edit(*UNCHANGED))
    handlers.assert_not_called()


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
        if table == "TB_EVENTO":
            return [{"ID_FISCAL_RESPONSAVEL": 1}] if "IC_ATIVO" in where else []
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
        return {"ID_GRUPO_EVENTO": 9, "ID_LOTE_ETIQUETA": 99, **data}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch):
    """Liga EventHandler a um FakeDb, com etiquetas usadas por lote."""

    def _fake(used: dict[int, list[str]] | None = None) -> FakeDb:
        db = FakeDb(used)
        stub(monkeypatch, EventHandler, _unit_of_work=lambda _: nullcontext())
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


def test_new_group_is_written_with_its_batches(fake) -> None:
    """Os lotes do cadastro são gravados no grupo recém-criado."""
    db = fake()
    batch = LabelBatch(None, None, "TODOS", 30001, 31000, "ALL")

    group = EventHandler().insert_event_group(EventGroup(None, "Copa", True), [batch])

    assert group.id == 9
    assert [(r["ID_GRUPO_EVENTO"], r["NU_INICIAL"]) for r in db.inserted[1:]] == [
        (9, 30001)
    ]


def test_new_event_takes_the_waiting_batches(fake, monkeypatch) -> None:
    """O lote escolhido passa ao evento novo; se já tiver um, nada é gravado."""
    db = fake()
    stub(monkeypatch, EventHandler, _insert_returning=7, _insert_team=None)
    event = Mock(event_group_id=3)

    EventHandler().insert_event(event, {1}, [], [2])
    assert db.updated == [(2, {"ID_EVENTO": 7})]
    with pytest.raises(TaggingError, match="já é de outro evento"):
        EventHandler().insert_event(event, {1}, [], [2])


def test_edited_event_returns_batches_to_the_group(fake, monkeypatch) -> None:
    """O lote desmarcado só é desligado; o já usado em testes não sai do evento."""
    stub(monkeypatch, EventHandler, _list_team_ids=[1], _insert_team=None)
    event = Mock(id=5, event_group_id=3, responsible_fiscal_id=1)
    db = fake()
    assert EventHandler().update_event(event, {1}, [], [2], [1])
    assert db.updated == [(1, {"ID_EVENTO": None}), (2, {"ID_EVENTO": 5})]
    assert not db.deleted

    db = fake({1: ["00015"]})
    with pytest.raises(TaggingError, match="já tem etiquetas usadas"):
        EventHandler().update_event(event, {1}, [], [], [1])
    assert not db.updated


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
