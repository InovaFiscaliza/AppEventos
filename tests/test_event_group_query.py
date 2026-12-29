"""Testes da consulta e da edição de grupos de eventos."""

from datetime import date
from unittest.mock import Mock

import pytest
from doubles import stub
from html_page import HtmlPage

from src.modules.events.event_group_registration import EventGroupRegistration
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventGroup
from src.modules.tagging.label_art_registration import LabelArtRegistration
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch

URL = "/consulta/grupo-de-eventos"
COPA = EventGroup(3, "Copa do Mundo", True)
CARNAVAL = EventGroup(4, "Carnaval", False)
# Lote de uma sede (evento 5) e um que vale em todo o grupo.
SEDE = LabelBatch(3, 5, "UM_LOCAL", 1, 500, "SAL", id=1)
TODOS = LabelBatch(3, None, "TODOS", 17001, 21000, "ALL", id=2)


def summary(event_id: int, name: str, group_id: int | None, active: int = 1) -> dict:
    """Linha de EventHandler.list_summaries."""
    return {
        "ID_EVENTO": event_id,
        "NO_EVENTO": name,
        "DT_INICIO": date(2027, 6, 1),
        "DT_FIM": date(2027, 7, 1),
        "MUNICIPIO": None,
        "SG_UF": None,
        "COORDENADOR": None,
        "IC_ATIVO": active,
        "ID_GRUPO_EVENTO": group_id,
    }


SUMMARIES = [
    summary(5, "Copa - Salvador", 3),
    summary(6, "Copa - Recife", 3, active=0),
    summary(7, "São João", None),
]


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, sign_in):
    """Cria um cliente no modo pedido, com grupos, eventos e lotes em memória."""
    groups = {group.id: group for group in (COPA, CARNAVAL)}
    stub(
        monkeypatch,
        EventHandler,
        list_event_groups=lambda _: list(groups.values()),
        get_event_group=lambda _, i: groups.get(i),
        list_summaries=SUMMARIES,
    )
    stub(monkeypatch, LabelBatchHandler, list_batches=[SEDE, TODOS])
    return sign_in


def test_group_page_shows_events_and_batches(login) -> None:
    """O fiscal vê a página do grupo, com período, eventos e lotes, sem editar."""
    html = login("fiscal").get(f"{URL}/3?edit=1").text
    page = HtmlPage(html)
    assert "Editar" not in page.link_targets and "name" not in page.fields
    assert "01/06/2027" in page.text and "01/07/2027" in page.text
    assert "Copa - Salvador" in page.text and "Eventos desativados (1)" in page.text
    assert "Copa - Recife" in html and "São João" not in html
    assert "Vale em todo o grupo" in page.text
    assert not [path for path in page.links if path.endswith("/arte")]


def test_save_renames_group(login, monkeypatch: pytest.MonkeyPatch) -> None:
    """A correção do nome volta à página do grupo com o aviso."""
    update = Mock(return_value=EventGroup(3, "Copa do Mundo 2027", True))
    stub(monkeypatch, EventGroupRegistration, update=update)

    response = login().post(
        f"{URL}/3",
        data={"name": "Copa do Mundo 2027", "has_labeling_test": "1"},
        follow_redirects=False,
    )

    assert response.status_code == 303 and response.headers["location"] == "3"
    assert update.call_args.args[0] == 3
    assert update.call_args.args[1].name == "Copa do Mundo 2027"


def test_group_art_is_saved_for_the_batch(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A arte salva volta à página do grupo."""
    save = Mock()
    stub(monkeypatch, LabelArtRegistration, save=save)

    response = login().post(
        f"{URL}/3/lotes/1/arte",
        data={"label_identity": '{"source": "generic"}'},
        follow_redirects=False,
    )

    # A arte é mudada no modo de edição, para onde a página volta.
    assert response.status_code == 303
    assert response.headers["location"] == "../../../3?edit=1"
    assert save.call_args.args[2][0] == SEDE


# --- Lotes do grupo ---


@pytest.fixture
def batch_writes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui as gravações dos lotes, aceitas por padrão."""
    mocks = {
        "insert_batches": Mock(),
        "delete_batches": Mock(return_value=True),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(LabelBatchHandler, name, mock)
    return mocks


@pytest.mark.parametrize(
    ("path", "location"),
    [("lotes/1/excluir", "../../../3?edit=1"), ("lotes/excluir", "../../3?edit=1")],
)
def test_trash(login, batch_writes: dict, path: str, location: str) -> None:
    """A lixeira do modelo e a geral voltam ao grupo em edição, com o aviso."""
    client = login()

    response = client.post(f"{URL}/3/{path}", follow_redirects=False)

    assert response.headers["location"] == location
    batch_writes["delete_batches"].assert_called_once()
    assert "Etiquetas excluídas" in client.get(f"{URL}/3").text
