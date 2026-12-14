"""Testes dos lotes de etiquetas na página do evento."""

from contextlib import nullcontext
from datetime import date
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError
from psycopg.errors import ForeignKeyViolation

from src.main import app
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import (
    EventFormData,
    EventGroup,
    EventPermissions,
    RegistrationError,
)
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.label_ranges import LabelRange, LabelRanges
from src.modules.tagging.models import BatchOverlapError, LabelBatch, TaggingError
from src.modules.tagging.tagging_handler import TaggingHandler

URL = "/consulta/evento/5"
WAITING = LabelBatch(3, None, "UM_LOCAL", 1, 2000, "RIO", "#F47B20", id=1)
LINKED = LabelBatch(3, 5, "UM_LOCAL", 2001, 4000, "BHZ", id=2, event_name="Copa")
OTHER = LabelBatch(3, 6, "UM_LOCAL", 4001, 5500, "BRS", id=3, event_name="Copa BSB")
SHARED = LabelBatch(3, None, "TODOS", 17001, 21000, "ALL", id=4, used=12)
NEW = {
    "scope": "event",
    "label_codes": [" SAL "],
    "label_firsts": ["00100"],
    "label_lasts": ["00200"],
}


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
def writes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui as gravações dos lotes, todas aceitas por padrão."""
    mocks = {
        "insert_batches": Mock(),
        "link_batch": Mock(return_value=True),
        "unlink_batch": Mock(return_value=True),
        "delete_batch": Mock(return_value=True),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(LabelBatchHandler, name, mock)
    return mocks


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, event: dict, writes: dict):
    """Cria um cliente no modo pedido, sem acessar o banco."""
    monkeypatch.setattr(EventHandler, "get_event", lambda *_: event)
    monkeypatch.setattr(
        EventHandler, "list_event_groups", lambda *_: [EventGroup(3, "Copa")]
    )
    monkeypatch.setattr(FiscalHandler, "sync_fiscal", lambda *_: 7)
    monkeypatch.setattr(FiscalHandler, "list_fiscais_for_event", lambda *_: [])
    monkeypatch.setattr(
        LabelBatchHandler,
        "list_batches",
        lambda *_: [WAITING, LINKED, OTHER, SHARED],
    )

    def _login(role: str = "admin") -> TestClient:
        # O coordenador edita o evento, mas não altera os lotes.
        access = EventPermissions({role: role}, role, {5: True}, [])
        monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)
        return TestClient(
            app, headers={"X-User-Name": "Fiscal", "X-User-Email": "f@example.test"}
        )

    return _login


# --- Tela ---


def test_everyone_sees_batches_and_only_elevated_manage(login) -> None:
    """Todos leem os lotes; os botões dependem do modo e da situação do lote."""
    page = login("fiscal").get(URL).text
    for text in ("00001 a 02000", "Aguardando o evento da sede", "Vale só em Copa BSB"):
        assert text in page
    assert "12 de 4000 usadas" in page
    assert "/lotes" not in page

    page = login().get(URL).text
    assert "/lotes/1/ligar" in page and "/lotes/1/excluir" in page
    assert "/lotes/2/desligar" in page
    # Lote de outra sede não tem ações; o de etiquetas usadas só muda de arte.
    assert "/lotes/3/" not in page
    assert "/lotes/4/arte" in page and "/lotes/4/excluir" not in page


def test_batches_are_hidden_while_editing_the_event(login) -> None:
    """Na edição, os botões dos lotes descartariam o que foi digitado."""
    assert 'id="lotes-evento"' not in login().get(URL, params={"edit": 1}).text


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


# --- Cadastro ---


@pytest.mark.parametrize(
    ("scope", "event_id", "permission"),
    [
        ("event", 5, "UM_LOCAL"),
        ("waiting", None, "UM_LOCAL"),
        ("all", None, "TODOS"),
        ("forbidden", None, "NAO_PERMITIDO"),
    ],
)
def test_save_batch_in_group(
    login, writes, scope: str, event_id: int | None, permission: str
) -> None:
    """Num grupo, só o lote deste evento se liga a ele."""
    response = login().post(
        f"{URL}/lotes", data={**NEW, "scope": scope}, follow_redirects=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == "../5"
    writes["insert_batches"].assert_called_once_with(
        [LabelBatch(3, event_id, permission, 100, 200, "SAL")]
    )


def test_save_batch_in_isolated_event(login, writes, event) -> None:
    """No evento isolado, todo lote é dele, qualquer que seja a permissão."""
    event["ID_GRUPO_EVENTO"] = None
    client = login()

    client.post(f"{URL}/lotes", data={**NEW, "scope": "all", "label_codes": [""]})
    writes["insert_batches"].assert_called_once_with(
        [LabelBatch(None, 5, "TODOS", 100, 200)]
    )
    refused = client.post(f"{URL}/lotes", data={**NEW, "scope": "waiting"})
    assert refused.status_code == 400


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"scope": "x"}, "Informe onde o lote vale"),
        ({"label_codes": [], "label_firsts": [], "label_lasts": []}, "ao menos uma"),
        ({"label_firsts": ["-1"]}, "só com números"),
        ({"label_codes": ["x" * 31]}, "até 30 caracteres"),
    ],
)
def test_invalid_batch_is_not_saved(login, writes, changes, message) -> None:
    """Um campo inválido reabre o formulário com o motivo e os valores."""
    response = login().post(f"{URL}/lotes", data={**NEW, **changes})

    assert response.status_code == 400
    assert message in response.text
    assert '<details class="consulta-lote-novo" open>' in response.text
    kept = 'name="label_lasts" value="00200"' in response.text
    assert kept or "label_lasts" in changes
    writes["insert_batches"].assert_not_called()


def test_overlapping_batch_is_refused(login, writes) -> None:
    """A recusa diz qual lote já ocupa a faixa."""
    batch = LabelBatch(3, 5, "UM_LOCAL", 100, 200)
    writes["insert_batches"].side_effect = BatchOverlapError(batch, WAITING)
    response = login().post(f"{URL}/lotes", data=NEW)

    assert response.status_code == 400
    assert "00100 a 00200 se sobrepõe à do lote RIO (00001 a 02000)" in response.text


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


def test_each_range_becomes_a_batch(login, writes) -> None:
    """Cada faixa vira um lote com o próprio prefixo."""
    data = {
        "scope": "event",
        "label_codes": ["RIO", ""],
        "label_firsts": ["731", "00001"],
        "label_lasts": ["", "500"],
    }
    login().post(f"{URL}/lotes", data=data)
    (batches,) = writes["insert_batches"].call_args.args
    assert [(batch.code, batch.first, batch.last) for batch in batches] == [
        ("RIO", 731, 731),
        (None, 1, 500),
    ]


@pytest.mark.parametrize(
    ("codes", "firsts", "lasts", "message"),
    [
        ([""], ["doze"], ["20"], "só com números"),
        ([""], ["9"], ["3"], "vem antes da primeira"),
        ([""], ["9999999999"], [""], "grande demais"),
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


# --- Ligar, desligar e excluir ---


@pytest.mark.parametrize(
    ("operation", "batch_id", "method", "args"),
    [
        ("ligar", 1, "link_batch", (WAITING, 5)),
        ("desligar", 2, "unlink_batch", (2, 5)),
        ("excluir", 1, "delete_batch", (1, None)),
        ("excluir", 2, "delete_batch", (2, 5)),
    ],
)
def test_change_batch(login, writes, operation, batch_id, method, args) -> None:
    """A operação é gravada e a página do evento mostra o resultado."""
    response = login().post(f"{URL}/lotes/{batch_id}/{operation}")

    writes[method].assert_called_once_with(*args)
    assert str(response.url).endswith(URL)
    assert "aviso-sucesso" in response.text


@pytest.mark.parametrize(
    ("operation", "batch_id", "message"),
    [
        ("ligar", 2, "não aguarda um evento"),
        ("ligar", 4, "não aguarda um evento"),
        ("desligar", 3, "não é de sede deste evento"),
        ("excluir", 3, "é de outro evento"),
        ("excluir", 99, "não existe mais"),
    ],
)
def test_refused_change(login, writes, operation, batch_id, message) -> None:
    """Lote de outra sede, do grupo ou inexistente não é alterado."""
    response = login().post(f"{URL}/lotes/{batch_id}/{operation}")

    assert message in response.text
    for mock in writes.values():
        mock.assert_not_called()


def test_used_batch_is_not_deleted(login, writes) -> None:
    """O banco recusa apagar um lote com etiquetas em testes."""
    writes["delete_batch"].side_effect = ForeignKeyViolation()
    response = login().post(f"{URL}/lotes/4/excluir")
    assert "já tem etiquetas usadas" in response.text


def test_only_elevated_role_changes_batches_of_active_event(
    login, writes, event
) -> None:
    """Nem o coordenador altera lotes, e evento desativado não os recebe."""
    client = login("fiscal")
    assert client.post(f"{URL}/lotes", data=NEW).status_code == 403
    assert client.post(f"{URL}/lotes/1/ligar").status_code == 403

    event["IC_ATIVO"] = 0
    client = login()
    assert client.post(f"{URL}/lotes", data=NEW).status_code == 409
    assert "/lotes" not in client.get(URL).text
    for mock in writes.values():
        mock.assert_not_called()


# --- Efeito no teste e no evento ---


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


def test_event_with_labels_keeps_its_group(
    monkeypatch: pytest.MonkeyPatch, event: dict
) -> None:
    """Trocar de grupo poderia repetir números de etiquetas."""
    update = Mock()
    monkeypatch.setattr(EventHandler, "has_labels", lambda *_: True)
    monkeypatch.setattr(EventHandler, "update_event", update)
    monkeypatch.setattr(
        EventRegistration,
        "_validate",
        lambda *_: ({"ID_GRUPO_EVENTO": None}, {7}, (None, []), None, None),
    )

    with pytest.raises(RegistrationError, match="não pode mudar de grupo"):
        EventRegistration().update(event, EventFormData(), 7)
    update.assert_not_called()
