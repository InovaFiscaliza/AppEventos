"""Testes dos lotes de etiquetas: regras e rotas da página do evento.

As regras são testadas em LabelBatchRegistration, LabelBatchHandler e
LabelRanges. As rotas só conferem o caminho até a regra. Quem pode chamar cada
rota está em test_access.py.
"""

from contextlib import nullcontext
from dataclasses import replace
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from doubles import stub
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg.errors import ForeignKeyViolation

from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventGroup
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_batch_registration import LabelBatchRegistration
from src.modules.tagging.label_ranges import LabelRange, LabelRanges
from src.modules.tagging.models import (
    BatchOverlapError,
    LabelBatch,
    TaggingError,
)
from src.modules.tagging.tagging_handler import TaggingHandler

URL = "/consulta/evento/5"
# Lotes do grupo 3 vistos pelo evento 5: sede aguardando (com duas faixas do
# mesmo modelo), sede deste evento, sede de outro evento e lote geral usado.
WAITING = LabelBatch(3, None, "UM_LOCAL", 1, 2000, "RIO", "#F47B20", id=1)
LINKED = LabelBatch(3, 5, "UM_LOCAL", 2001, 4000, "BHZ", id=2, event_name="Copa")
OTHER = LabelBatch(3, 6, "UM_LOCAL", 4001, 5500, "BRS", id=3, event_name="Copa BSB")
SHARED = LabelBatch(3, None, "TODOS", 17001, 21000, "ALL", id=4, used=12)
WAITING_MORE = LabelBatch(3, None, "UM_LOCAL", 6001, 7000, "RIO", id=5)
FORBIDDEN = LabelBatch(3, None, "NAO_PERMITIDO", 21001, 25000, "NÃO USE", id=6)
# Faixa digitada no formulário do evento.
NEW = {
    "label_scopes": ["event"],
    "label_acronyms": [" SAL "],
    "label_initial_numbers": ["00100"],
    "label_final_numbers": ["00200"],
}


@pytest.fixture
def batches(monkeypatch: pytest.MonkeyPatch) -> list[LabelBatch]:
    """Lotes devolvidos por list_batches, que cada teste pode alterar."""
    items = [WAITING, LINKED, OTHER, SHARED, WAITING_MORE, FORBIDDEN]
    stub(monkeypatch, LabelBatchHandler, list_batches=items)
    return items


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch, batches: list) -> dict[str, Mock]:
    """Substitui as gravações dos lotes, todas aceitas por padrão."""
    mocks = {
        "delete_batches": Mock(return_value=True),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(LabelBatchHandler, name, mock)
    return mocks


# --- Exclusão ---


def test_trash_deletes_the_model_or_everything(writes: dict, batches: list) -> None:
    """A lixeira do modelo leva todas as faixas dele; a geral, as de todas as sedes."""
    LabelBatchRegistration().delete_model(1, None, 3)
    writes["delete_batches"].assert_called_once_with([1, 5])

    batches.remove(SHARED)
    assert LabelBatchRegistration().delete_all(None, 3) == 5
    writes["delete_batches"].assert_called_with([1, 2, 3, 5, 6])


@pytest.mark.parametrize(
    ("operation", "args", "message"),
    [
        ("delete_model", (99, None, 3), "não existe mais"),
        # Etiqueta usada em teste impede a exclusão, inclusive a geral.
        ("delete_model", (4, None, 3), "etiquetas usadas em testes no lote ALL"),
        ("delete_all", (None, 3), "etiquetas usadas em testes no lote ALL"),
    ],
)
def test_refused_deletion_changes_nothing(
    writes: dict, operation: str, args: tuple, message: str
) -> None:
    """Lote inexistente ou com etiquetas usadas não é apagado."""
    with pytest.raises(TaggingError, match=message):
        getattr(LabelBatchRegistration(), operation)(*args)
    writes["delete_batches"].assert_not_called()


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (ForeignKeyViolation(), "passou a ter etiquetas usadas"),
        (lambda _ids: False, "O lote mudou enquanto a página estava aberta"),
    ],
)
def test_deletion_refused_by_the_database(writes: dict, failure, message: str) -> None:
    """Etiqueta usada depois da leitura, ou lote já apagado, não muda nada."""
    writes["delete_batches"].side_effect = failure

    with pytest.raises(TaggingError, match=message):
        LabelBatchRegistration().delete_model(2, None, 3)


# --- Faixas e sobreposição ---


@pytest.mark.parametrize(
    ("codes", "firsts", "lasts", "message"),
    [
        ([""], ["doze"], ["20"], "só com números"),
        ([""], ["9"], ["3"], "vem antes da primeira"),
        ([""], ["9999999999"], [""], "grande demais"),
        (["x" * 31], ["1"], [""], "até 30 caracteres"),
        (["", ""], ["1"], ["2"], "incompletas"),
        ([""] * 201, ["1"] * 201, [""] * 201, "limite é de 200"),
    ],
)
def test_invalid_range_is_refused(codes, firsts, lasts, message: str) -> None:
    """A mensagem diz o que corrigir."""
    with pytest.raises(TaggingError, match=message):
        LabelRanges.parse(codes, firsts, lasts)


def test_form_does_not_repeat_numbers() -> None:
    """Num formulário, nem o prefixo permite repetir o número."""
    LabelRanges.check_disjoint([LabelRange("A", 11, 20), LabelRange("B", 1, 10)])
    with pytest.raises(TaggingError, match="00010 está em mais de uma faixa"):
        LabelRanges.check_disjoint([LabelRange("A", 10, 20), LabelRange("B", 1, 10)])


def test_overlap_is_checked_under_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """O dono é bloqueado antes da conferência, e a faixa ocupada não é gravada."""
    calls: list = []
    occupied = {**WAITING.columns(), "ID_LOTE_ETIQUETA": 1}

    def select(_self, table, where, **options):
        calls.append((table, where, options.get("for_update", False)))
        return [occupied] if table == "TB_ETIQUETA_LOTE" else [{}]

    insert = Mock()
    stub(
        monkeypatch,
        LabelBatchHandler,
        _unit_of_work=lambda _: nullcontext(),
        _select_batch=select,
        _insert_row=insert,
    )

    with pytest.raises(BatchOverlapError, match="do lote RIO"):
        LabelBatchHandler()._add_label_batches(
            [LabelBatch(3, 5, "UM_LOCAL", 2000, 2100, "RIO")]
        )

    assert calls[0] == ("TB_GRUPO_EVENTO", {"ID_GRUPO_EVENTO": 3}, True)
    assert calls[1][1] == {
        "ID_GRUPO_EVENTO": 3,
        "NU_INICIAL__lte": 2100,
        "NU_FINAL__gte": 2000,
    }
    insert.assert_not_called()


@pytest.mark.parametrize(
    ("new", "existing", "is_refused"),
    [
        # Sedes diferentes repetem números, desde que o prefixo mude.
        (("UM_LOCAL", 5, "RIO"), ("UM_LOCAL", 6, "SAL"), False),
        (("UM_LOCAL", 5, "RIO"), ("UM_LOCAL", None, "SAL"), False),
        (("UM_LOCAL", 5, None), ("UM_LOCAL", 6, "SAL"), False),
        (("UM_LOCAL", 5, "rio"), ("UM_LOCAL", 6, "RIO"), True),
        (("UM_LOCAL", 5, None), ("UM_LOCAL", 6, None), True),
        # No mesmo evento, o teste acha a etiqueta só pelo número.
        (("UM_LOCAL", 5, "RIO"), ("UM_LOCAL", 5, "SAL"), True),
        (("UM_LOCAL", 5, "RIO"), ("TODOS", None, "ALL"), True),
        (("NAO_PERMITIDO", None, "X"), ("UM_LOCAL", 6, "SAL"), True),
    ],
)
def test_prefix_allows_repeated_numbers_between_events(
    monkeypatch: pytest.MonkeyPatch, new: tuple, existing: tuple, is_refused: bool
) -> None:
    """O número só se repete onde não há como confundir as etiquetas."""
    (permission, event_id, code), (other_permission, other_event, other_code) = (
        new,
        existing,
    )
    batch = LabelBatch(3, event_id, permission, 1, 10, code)
    other = LabelBatch(3, other_event, other_permission, 5, 20, other_code)
    row = {**other.columns(), "ID_LOTE_ETIQUETA": 9}
    stub(monkeypatch, LabelBatchHandler, _select_batch=[row])
    if is_refused:
        with pytest.raises(BatchOverlapError):
            LabelBatchHandler()._check_overlap(batch)
    else:
        LabelBatchHandler()._check_overlap(batch)


def test_waiting_batch_is_not_usable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A leitura dos lotes do teste exclui os de sede ainda sem evento."""
    filters: list[dict] = []

    def select(_self, _table, where, **_):
        filters.append(where)
        return []

    stub(
        monkeypatch,
        TaggingHandler,
        _unit_of_work=lambda _: nullcontext(),
        _select_row={"ID_GRUPO_EVENTO": 3},
        _select_batch=select,
    )

    TaggingHandler().list_label_batches(5)

    assert filters == [
        {"ID_EVENTO": 5},
        {"ID_GRUPO_EVENTO": 3, "ID_EVENTO": None, "CO_PERMISSAO__ne": "UM_LOCAL"},
    ]


# --- Rotas da página do evento ---


@pytest.fixture
def event() -> dict:
    """Evento 5, do grupo 3, que cada teste pode alterar."""
    return {
        "ID_EVENTO": 5,
        "NO_EVENTO": "Copa",
        "DT_INICIO": date(2027, 6, 1),
        "DT_FIM": date(2027, 6, 30),
        "VR_LATITUDE": Decimal(-22),
        "VR_LONGITUDE": Decimal(-43),
        "MUNICIPIO": "Rio de Janeiro (RJ)",
        "CO_MUNICIPIO_IBGE": 3304557,
        "SG_UF": "RJ",
        "ID_FISCAL_RESPONSAVEL": 7,
        "IC_TESTE_ETIQUETAGEM": 1,
        "ID_GRUPO_EVENTO": 3,
        "TX_OBSERVACAO": None,
        "EQUIPE": [7],
        "CO_ACAO_INSPECAO": 248368,
        "TX_ACAO_INSPECAO": "ACAO_1",
        "IC_ATIVO": 1,
    }


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, sign_in, event: dict, writes: dict):
    """Cria um cliente no modo pedido, sem acessar o banco."""
    stub(
        monkeypatch,
        EventHandler,
        get_event=event,
        list_event_groups=lambda *_: [EventGroup(3, "Copa", True)],
        get_event_group=EventGroup(3, "Copa", True),
    )
    stub(monkeypatch, LabelBatchHandler, list_waiting_batches=[WAITING, WAITING_MORE])
    stub(monkeypatch, FiscalHandler, list_fiscais_for_event=[])

    def _login(role: str = "admin") -> TestClient:
        # O coordenador edita o evento, mas não altera as etiquetas.
        return sign_in(role, {5: True})

    return _login


def batch_actions(page: str) -> set[str]:
    """Ações dos lotes na página, sem o endereço do evento."""
    shown = HtmlPage(page)
    paths = shown.forms | shown.links
    return {path.removeprefix(f"{URL}/lotes") for path in paths if "/lotes" in path}


def test_everyone_sees_batches_read_only(login) -> None:
    """Todos leem os lotes que valem no evento, sem os botões da edição."""
    page = HtmlPage(login("fiscal").get(URL).text)
    for text in ("02001 a 04000", "17001 a 21000", "21001 a 25000"):
        assert text in page.text
    # Sede aguardando evento e sede de outro evento ficam na página do grupo.
    for text in ("00001 a 02000", "06001 a 07000", "04001 a 05500"):
        assert text not in page.text
    assert "12 de 4000 usadas" in page.text
    assert not batch_actions(login("fiscal").get(URL).text)
    assert not batch_actions(login().get(URL).text)


def test_group_labels_are_only_linked_while_editing(login, batches: list) -> None:
    """No evento de um grupo, a edição só marca etiquetas: nada se exclui dali."""
    batches[1] = replace(LINKED, used=1)
    text = login().get(URL, params={"edit": 1}).text
    page = HtmlPage(text)
    # As do evento e as sem evento; as do grupo todo e as de outra sede, não.
    assert set(page.options["linked_batch_ids"]) == {"1", "2", "5"}
    assert "já usada em testes" in page.options["linked_batch_ids"]["2"].lower()
    assert not batch_actions(text)
    # O coordenador edita o evento, mas não escolhe etiquetas.
    page = HtmlPage(login("fiscal").get(URL, params={"edit": 1}).text)
    assert "linked_batch_ids" not in page.options
    assert "02001 a 04000" in page.text


FORM = {
    "name": "Copa",
    "start_date": "2027-06-01",
    "end_date": "2027-06-30",
    "latitude": "-22",
    "longitude": "-43",
    "responsible_fiscal_id": "7",
    "fiscal_ids": ["7"],
    "has_labeling_test": "1",
    "in_group": "1",
    "event_group_id": "3",
    "inspection_action_code": "248368",
}


@pytest.mark.parametrize(
    ("role", "changes", "expected"),
    [
        # Salvar sem mexer nas etiquetas não exige faixa nova.
        ("admin", {"linked_batch_ids": ["2"], "own_batch_ids": ["2"]}, (0, [], [])),
        ("admin", {"linked_batch_ids": ["1"], "own_batch_ids": ["2"]}, (0, [1], [2])),
        ("admin", {**NEW, "linked_batch_ids": ["2"]}, (1, [2], [])),
        # Com o teste em Não, as etiquetas ficam como estão.
        ("admin", {"own_batch_ids": ["2"], "has_labeling_test": "0"}, (0, [], [])),
        ("fiscal", {**NEW, "own_batch_ids": ["2"]}, (0, [], [])),
    ],
)
def test_event_edit_saves_its_labels(
    login, monkeypatch, role: str, changes: dict, expected: tuple
) -> None:
    """Um só envio liga, desliga e cadastra; só o modo elevado muda etiquetas."""
    update = Mock(return_value=True)
    stub(monkeypatch, EventHandler, update_event=update)
    response = login(role).post(URL, data={**FORM, **changes}, follow_redirects=False)

    assert response.status_code == 303
    batches, linked, unlinked = update.call_args.args[2:]
    assert (len(batches), linked, unlinked) == expected


def test_refused_edit_keeps_the_choice(login, monkeypatch) -> None:
    """A recusa volta com a escolha feita, e a etiqueta não enviada segue marcada."""
    update = Mock(side_effect=TaggingError("já é de outro evento"))
    stub(monkeypatch, EventHandler, update_event=update)
    client = login()

    def checked(**changes: object) -> list[str]:
        response = client.post(URL, data={**FORM, **changes})
        assert response.status_code == 400
        assert "já é de outro evento" in response.text
        boxes = response.text.split('name="linked_batch_ids" value="')[1:]
        return [box[0] for box in boxes if " checked" in box.split(">")[0]]

    assert checked(linked_batch_ids=["1"], own_batch_ids=["2"]) == ["1"]
    assert checked(has_labeling_test="0") == ["2"]


@pytest.mark.parametrize(
    ("path", "notice"),
    [("lotes/1/excluir", "Etiquetas excluídas"), ("lotes/excluir", "1 lote")],
)
def test_only_isolated_event_deletes_labels(
    login, writes, batches: list, event: dict, path: str, notice: str
) -> None:
    """Fora de grupo, as lixeiras excluem; num grupo ou desativado, são recusadas."""
    client = login()
    assert client.post(f"{URL}/{path}").status_code == 409
    event.update(ID_GRUPO_EVENTO=None, IC_ATIVO=0)
    assert client.post(f"{URL}/{path}").status_code == 409
    writes["delete_batches"].assert_not_called()

    event["IC_ATIVO"] = 1
    batches[:] = [LabelBatch(None, 5, "UM_LOCAL", 1, 10, "RIO", id=1)]
    assert batch_actions(client.get(URL, params={"edit": 1}).text) == {
        "/1/arte",
        "/1/excluir",
        "/excluir",
    }
    response = client.post(f"{URL}/{path}")
    writes["delete_batches"].assert_called_once_with([1])
    assert str(response.url).endswith(f"{URL}?edit=1")
    assert notice in response.text
