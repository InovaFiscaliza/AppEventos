"""Testes dos lotes de etiquetas: regras do cadastro e rotas da página do evento.

As regras são testadas em LabelBatchRegistration, LabelBatchHandler e
LabelRanges. As rotas só conferem o caminho até a regra: um sucesso e uma
recusa por rota. Quem pode chamar cada rota está em test_access.py.
"""

from contextlib import nullcontext
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError
from psycopg.errors import ForeignKeyViolation

from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import (
    Event,
    EventError,
    EventFormData,
    EventGroup,
)
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_batch_registration import LabelBatchRegistration
from src.modules.tagging.label_ranges import LabelRange, LabelRanges
from src.modules.tagging.models import (
    BatchOverlapError,
    LabelBatch,
    LabelBatchFormData,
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
# Evento como EventHandler.get_event o lê, para ligar e desligar.
EVENT = {"ID_EVENTO": 5, "ID_GRUPO_EVENTO": 3}
NEW = {
    "scope": "event",
    "label_acronyms": [" SAL "],
    "label_initial_numbers": ["00100"],
    "label_final_numbers": ["00200"],
}


@pytest.fixture
def batches(monkeypatch: pytest.MonkeyPatch) -> list[LabelBatch]:
    """Lotes devolvidos por list_batches, que cada teste pode alterar."""
    items = [WAITING, LINKED, OTHER, SHARED, WAITING_MORE, FORBIDDEN]
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: items)
    return items


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch, batches: list) -> dict[str, Mock]:
    """Substitui as gravações dos lotes, todas aceitas por padrão."""
    mocks = {
        "insert_batches": Mock(),
        "link_batch": Mock(return_value=True),
        "unlink_batch": Mock(return_value=True),
        "delete_batches": Mock(return_value=True),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(LabelBatchHandler, name, mock)
    return mocks


def form(**changes: object) -> LabelBatchFormData:
    """Formulário Novo lote com uma faixa, exceto os campos informados."""
    return LabelBatchFormData(**{**NEW, **changes})


# --- Regras do cadastro ---


@pytest.mark.parametrize(
    ("scope", "event_id", "group_id", "owner", "permission"),
    [
        # Num grupo, só o lote de sede deste evento se liga a ele.
        ("event", 5, 3, 5, "UM_LOCAL"),
        ("waiting", 5, 3, None, "UM_LOCAL"),
        ("all", 5, 3, None, "TODOS"),
        ("forbidden", 5, 3, None, "NAO_PERMITIDO"),
        # Na página do grupo, a sede fica aguardando o evento.
        ("waiting", None, 3, None, "UM_LOCAL"),
        # No evento isolado, todo lote é dele.
        ("all", 5, None, 5, "TODOS"),
    ],
)
def test_scope_defines_where_the_batch_is_valid(
    scope: str, event_id: int | None, group_id: int | None, owner, permission: str
) -> None:
    """O escopo escolhido define a permissão e o evento do lote."""
    (batch,) = LabelBatchRegistration().validate(form(scope=scope), event_id, group_id)

    assert (batch.event_group_id, batch.event_id, batch.permission_code) == (
        group_id,
        owner,
        permission,
    )
    assert (batch.acronym, batch.initial_number, batch.final_number) == (
        "SAL",
        100,
        200,
    )


@pytest.mark.parametrize(
    ("changes", "event_id", "group_id", "message"),
    [
        ({"scope": "x"}, 5, 3, "Informe onde o lote vale"),
        # Sede aguardando pede um grupo; "só neste evento", um evento.
        ({"scope": "waiting"}, 5, None, "Informe onde o lote vale"),
        ({"scope": "event"}, None, 3, "Informe onde o lote vale"),
        (
            {
                "label_acronyms": [],
                "label_initial_numbers": [],
                "label_final_numbers": [],
            },
            5,
            3,
            "ao menos",
        ),
    ],
)
def test_invalid_batch_is_refused(
    changes: dict, event_id: int | None, group_id: int | None, message: str
) -> None:
    """Escopo sem dono possível ou formulário sem faixas é recusado."""
    with pytest.raises(TaggingError, match=message):
        LabelBatchRegistration().validate(form(**changes), event_id, group_id)


def test_each_range_becomes_a_batch() -> None:
    """Cada faixa vira um lote com o próprio prefixo."""
    data = form(
        label_acronyms=["RIO", ""],
        label_initial_numbers=["731", "00001"],
        label_final_numbers=["", "500"],
    )

    created = LabelBatchRegistration().validate(data, 5, 3)

    assert [
        (batch.acronym, batch.initial_number, batch.final_number) for batch in created
    ] == [
        ("RIO", 731, 731),
        (None, 1, 500),
    ]


def test_overlap_is_reported_with_the_occupying_batch(writes: dict) -> None:
    """A recusa diz qual lote já ocupa a faixa."""
    batch = LabelBatch(3, 5, "UM_LOCAL", 100, 200)
    writes["insert_batches"].side_effect = BatchOverlapError(batch, WAITING)

    with pytest.raises(TaggingError, match=r"se sobrepõe à do lote RIO \(00001"):
        LabelBatchRegistration().register(form(), 5, 3)


@pytest.mark.parametrize(
    ("operation", "batch_id", "method", "args"),
    [
        ("link", 1, "link_batch", (WAITING, 5)),
        ("unlink", 2, "unlink_batch", (2, 5)),
    ],
)
def test_link_and_unlink(
    writes: dict, operation: str, batch_id: int, method: str, args: tuple
) -> None:
    """A sede aguardando se liga ao evento; a ligada a ele volta a aguardar."""
    getattr(LabelBatchRegistration(), operation)(batch_id, EVENT)

    writes[method].assert_called_once_with(*args)


@pytest.mark.parametrize(
    ("batch_id", "event_id", "deleted"),
    [
        # A lixeira do modelo leva todas as faixas dele, a arte junto.
        (1, 5, [1, 5]),
        (2, 5, [2]),
        (1, None, [1, 5]),
    ],
)
def test_model_trash_deletes_every_range_of_the_model(
    writes: dict, batch_id: int, event_id: int | None, deleted: list[int]
) -> None:
    """A lixeira do modelo apaga todas as faixas dele, e a arte com elas."""
    LabelBatchRegistration().delete_model(batch_id, event_id, 3)

    writes["delete_batches"].assert_called_once_with(deleted)


@pytest.mark.parametrize(
    ("event_id", "deleted"),
    [
        # Na página do evento, só os lotes ligados a ele; na do grupo, todos.
        (5, [2]),
        (None, [1, 2, 3, 5, 6]),
    ],
)
def test_global_trash(
    writes: dict, batches: list, event_id: int | None, deleted: list[int]
) -> None:
    """A lixeira geral apaga os lotes do evento, ou todos os do grupo."""
    batches.remove(SHARED)

    count = LabelBatchRegistration().delete_all(event_id, 3)

    assert count == len(deleted)
    writes["delete_batches"].assert_called_once_with(deleted)


@pytest.mark.parametrize(
    ("operation", "args", "message"),
    [
        ("link", (2, EVENT), "não aguarda um evento"),
        ("link", (4, EVENT), "não aguarda um evento"),
        ("unlink", (3, EVENT), "não é de sede deste evento"),
        ("delete_model", (3, 5, 3), "é de outro evento"),
        ("delete_model", (99, 5, 3), "não existe mais"),
        # Etiqueta usada em teste impede a exclusão, inclusive a geral.
        ("delete_model", (4, None, 3), "etiquetas usadas em testes no lote ALL"),
        ("delete_all", (None, 3), "etiquetas usadas em testes no lote ALL"),
        ("delete_all", (7, 3), "Não há lotes para excluir"),
    ],
)
def test_refused_operation_changes_nothing(
    writes: dict, operation: str, args: tuple, message: str
) -> None:
    """Lote de outro dono, inexistente ou com etiquetas usadas não muda."""
    with pytest.raises(TaggingError, match=message):
        getattr(LabelBatchRegistration(), operation)(*args)
    for mock in writes.values():
        mock.assert_not_called()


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
        LabelBatchRegistration().delete_model(2, 5, 3)


def test_database_failure_is_unavailable(writes: dict) -> None:
    """Banco fora do ar vira recusa de serviço indisponível."""
    writes["insert_batches"].side_effect = OperationalError()

    with pytest.raises(TaggingError) as error:
        LabelBatchRegistration().register(form(), 5, 3)
    assert error.value.unavailable


def test_event_with_labels_keeps_its_group(monkeypatch: pytest.MonkeyPatch) -> None:
    """Trocar de grupo poderia repetir números de etiquetas."""
    update = Mock()
    # O evento validado sai do grupo 3 (vira evento isolado).
    moved_event = Event(
        name="Show",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 2),
        latitude=Decimal("-15.793900"),
        longitude=Decimal("-47.882800"),
        municipality_ibge_code=5300108,
        state="DF",
        responsible_fiscal_id=7,
        has_labeling_test=True,
        notes=None,
        inspection_action_code=1,
        inspection_action="ACAO_2026_00001",
        event_group_id=None,
        id=5,
    )
    monkeypatch.setattr(EventHandler, "has_labels", lambda *_: True)
    monkeypatch.setattr(EventHandler, "update_event", update)
    monkeypatch.setattr(
        EventRegistration,
        "_validate",
        lambda *_: (moved_event, {7}, (None, []), None, None),
    )
    event = {"ID_EVENTO": 5, "ID_GRUPO_EVENTO": 3}

    with pytest.raises(EventError, match="não pode mudar de grupo"):
        EventRegistration().update(event, EventFormData(), 7)
    update.assert_not_called()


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
    monkeypatch.setattr(LabelBatchHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(LabelBatchHandler, "_select_batch", select)
    monkeypatch.setattr(LabelBatchHandler, "_insert_row", insert)

    with pytest.raises(BatchOverlapError, match="do lote RIO"):
        LabelBatchHandler().insert_batches(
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
    monkeypatch.setattr(LabelBatchHandler, "_select_batch", lambda *_, **__: [row])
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

    monkeypatch.setattr(TaggingHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(
        TaggingHandler, "_select_row", lambda *_, **__: {"ID_GRUPO_EVENTO": 3}
    )
    monkeypatch.setattr(TaggingHandler, "_select_batch", select)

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
        "VR_LATITUDE": None,
        "VR_LONGITUDE": None,
        "MUNICIPIO": "Rio de Janeiro (RJ)",
        "ID_FISCAL_RESPONSAVEL": 7,
        "IC_TESTE_ETIQUETAGEM": 1,
        "ID_GRUPO_EVENTO": 3,
        "TX_OBSERVACAO": None,
        "EQUIPE": [7],
        "CO_ACAO_INSPECAO": None,
        "TX_ACAO_INSPECAO": None,
        "IC_ATIVO": 1,
    }


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, sign_in, event: dict, writes: dict):
    """Cria um cliente no modo pedido, sem acessar o banco."""
    monkeypatch.setattr(EventHandler, "get_event", lambda *_: event)
    monkeypatch.setattr(
        EventHandler, "list_event_groups", lambda *_: [EventGroup(3, "Copa")]
    )
    monkeypatch.setattr(FiscalHandler, "list_fiscais_for_event", lambda *_: [])

    def _login(role: str = "admin") -> TestClient:
        # O coordenador edita o evento, mas não altera os lotes.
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


def test_only_elevated_role_manages_batches_while_editing(login) -> None:
    """Na edição, o modo elevado liga, desliga, muda a arte e exclui; o coordenador não."""
    actions = batch_actions(login().get(URL, params={"edit": 1}).text)
    assert {
        "",
        "/excluir",
        "/1/ligar",
        "/1/excluir",
        "/2/desligar",
        "/4/arte",
    } <= actions
    # Lote de outra sede não aparece; o de etiquetas usadas só muda de arte.
    assert not [path for path in actions if path.startswith("/3/")]
    assert "/4/excluir" not in actions

    # O coordenador edita o evento, mas não vê os lotes que não pode ligar.
    page = login("fiscal").get(URL, params={"edit": 1}).text
    assert not batch_actions(page)
    assert "00001 a 02000" not in page


def test_batch_read_failure_does_not_block_the_event(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem os lotes, o evento abre e a seção diz que falhou."""
    client = login()
    monkeypatch.setattr(
        LabelBatchHandler, "list_batches", Mock(side_effect=OperationalError())
    )
    page = client.get(URL)
    assert page.status_code == 200
    assert "Não foi possível carregar os lotes" in page.text


def test_new_batch_is_saved(login, writes) -> None:
    """O Novo lote é gravado e volta ao evento em edição."""
    response = login().post(f"{URL}/lotes", data=NEW, follow_redirects=False)

    # Os lotes ficam no modo de edição, para onde a página volta.
    assert (response.status_code, response.headers["location"]) == (
        303,
        "../5?edit=1",
    )
    writes["insert_batches"].assert_called_once()


def test_refused_batch_reopens_the_form(login, writes) -> None:
    """A recusa volta com o motivo, o Novo lote aberto e os valores digitados."""
    response = login().post(
        f"{URL}/lotes", data={**NEW, "label_final_numbers": ["00050"]}
    )

    assert response.status_code == 400
    page = HtmlPage(response.text)
    assert "vem antes da primeira" in page.text
    assert "label_final_numbers" not in page.hidden_fields
    assert page.fields["label_final_numbers"] == ["00050"]


@pytest.mark.parametrize(
    ("operation", "batch_id", "method", "title"),
    [
        ("ligar", 1, "link_batch", "Lote ligado"),
        ("desligar", 2, "unlink_batch", "Lote desligado"),
    ],
)
def test_batch_operation(login, writes, operation, batch_id, method, title) -> None:
    """A operação é gravada e o evento volta em edição, com o resultado."""
    response = login().post(f"{URL}/lotes/{batch_id}/{operation}")

    writes[method].assert_called_once()
    assert str(response.url).endswith(f"{URL}?edit=1")
    assert title in HtmlPage(response.text, within="aviso").text


@pytest.mark.parametrize(
    ("path", "notice"),
    [("lotes/1/excluir", "Etiquetas excluídas"), ("lotes/excluir", "1 lote")],
)
def test_trash(login, writes, path: str, notice: str) -> None:
    """A lixeira do modelo e a geral voltam ao evento em edição, com o aviso."""
    response = login().post(f"{URL}/{path}")

    writes["delete_batches"].assert_called_once()
    assert str(response.url).endswith(f"{URL}?edit=1")
    assert notice in response.text


def test_refused_operation_shows_the_reason(login, writes) -> None:
    """A recusa de uma operação aparece na página, sem gravar."""
    response = login().post(f"{URL}/lotes/3/excluir")

    assert "é de outro evento" in response.text
    writes["delete_batches"].assert_not_called()


def test_inactive_event_does_not_receive_batches(login, writes, event) -> None:
    """Evento desativado não recebe lotes nem mostra os botões deles."""
    event["IC_ATIVO"] = 0
    client = login()
    assert client.post(f"{URL}/lotes", data=NEW).status_code == 409
    assert "/lotes" not in client.get(URL).text
    for mock in writes.values():
        mock.assert_not_called()
