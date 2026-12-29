"""Testes da consulta e da edição de grupos de eventos."""

from datetime import date
from unittest.mock import Mock

import pytest
from html_page import HtmlPage

from src.modules.events.event_group_registration import EventGroupRegistration
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventError, EventGroup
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

SUMMARY_NAMES = [row["NO_EVENTO"] for row in SUMMARIES]


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, sign_in):
    """Cria um cliente no modo pedido, com grupos, eventos e lotes em memória."""
    groups = {group.id: group for group in (COPA, CARNAVAL)}
    monkeypatch.setattr(
        EventHandler, "list_event_groups", lambda _: list(groups.values())
    )
    monkeypatch.setattr(EventHandler, "get_event_group", lambda _, i: groups.get(i))
    monkeypatch.setattr(EventHandler, "list_summaries", lambda _: SUMMARIES)
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: [SEDE, TODOS])
    return sign_in


def arts(page: HtmlPage) -> set[str]:
    """Links para a arte de cada modelo."""
    return {path for path in page.links if path.endswith("/arte")}


def trashes(page: HtmlPage) -> set[str]:
    """Destinos das lixeiras: a de cada modelo e a geral."""
    return {path for path in page.forms if path.endswith("/excluir")}


def test_list_shows_groups_with_their_active_events(login) -> None:
    """Cada cartão traz o teste e os eventos ativos; o desativado não conta."""
    page = login("fiscal").get(URL).text
    assert "Copa do Mundo" in page and "Carnaval" in page
    assert "Com teste de etiquetagem" in page and "Sem teste de etiquetagem" in page
    assert "1 evento" in page and "Copa - Salvador" in page
    assert "Copa - Recife" not in page and "São João" not in page
    assert "Nenhum evento ativo" in page


def test_event_list_names_the_group_of_each_event(login) -> None:
    """Na lista de eventos, o cartão do evento agrupado traz o nome do grupo."""
    page = login("fiscal").get("/consulta/evento/lista").text
    # Salvador (ativo) e Recife (desativado) são da Copa; São João é isolado.
    assert page.count("Grupo de eventos: </span>Copa do Mundo") == 2
    assert page.count("Grupo de eventos: </span>") == 2
    # Na página do próprio grupo, a linha seria redundante.
    assert "Grupo de eventos: </span>" not in login("fiscal").get(f"{URL}/3").text


def test_event_list_suggests_groups_in_the_filter(login) -> None:
    """O campo de grupo da pesquisa sugere os grupos cadastrados."""
    page = login("fiscal").get("/consulta/evento/lista").text
    assert 'list="filtro-grupo-opcoes"' in page
    assert '<option value="Carnaval">' in page
    assert '<option value="Copa do Mundo">' in page


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("copa", {"Copa - Salvador", "Copa - Recife"}),
        ("  COPA DO MUNDO ", {"Copa - Salvador", "Copa - Recife"}),
        ("carnaval", set()),
        ("", {"Copa - Salvador", "Copa - Recife", "São João"}),
    ],
)
def test_event_list_filters_by_group(login, typed: str, expected: set[str]) -> None:
    """O filtro de grupo aceita um trecho do nome; o evento isolado não o atende."""
    html = login("fiscal").get("/consulta/evento/lista", params={"group": typed}).text
    shown = {name for name in SUMMARY_NAMES if f"<strong>{name}</strong>" in html}
    assert shown == expected
    # O filtro aplicado vira um chip removível.
    assert (f"Grupo: {typed.strip()}" in HtmlPage(html).text) == bool(typed.strip())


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


def test_art_and_trash_only_while_editing(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leitura só mostra as etiquetas; na edição, cada modelo tem arte e lixeira."""
    other_range = LabelBatch(3, 5, "UM_LOCAL", 600, 700, "SAL", id=5)
    batches = [SEDE, TODOS, other_range]
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: batches)
    client = login()

    page = HtmlPage(client.get(f"{URL}/3").text)
    assert "00001 a 00500" in page.text and "00600 a 00700" in page.text
    assert not arts(page) and not trashes(page)
    assert "Novo lote" not in page.text

    page = HtmlPage(client.get(f"{URL}/3?edit=1").text)
    assert arts(page) == {f"{URL}/3/lotes/1/arte", f"{URL}/3/lotes/2/arte"}
    assert trashes(page) == {
        f"{URL}/3/lotes/excluir",
        f"{URL}/3/lotes/1/excluir",
        f"{URL}/3/lotes/2/excluir",
    }


def test_edit_mode_is_one_form_with_ranges_and_seats(login) -> None:
    """O lápis abre nome, faixas, sedes e Novo lote num só formulário."""
    page = HtmlPage(login().get(f"{URL}/3?edit=1").text)
    assert "Editando" in page.text and not page.disabled_fields
    assert page.fields["batch_ids"] == ["1", "2"]
    # A sede escolhe o evento; o lote geral não tem sede.
    assert page.fields["batch_event_ids"] == ["5", ""]
    assert page.options["batch_event_ids"]["5"] == "Copa - Salvador"
    assert "1" in page.options["deleted_batch_ids"]
    # O Novo lote regional vale num evento ativo do grupo ou aguarda o cadastro dele.
    assert "Novo lote" in page.text
    assert list(page.options["scope"]) == ["all", "forbidden", "regional"]
    assert page.options["seat_event_id"] == {
        "": "Evento ainda não cadastrado",
        "5": "Copa - Salvador",
    }
    # O JavaScript confere sobreposições com o lote e a permissão de cada faixa.
    rows = [
        (item["data-lote"], item["data-permissao"])
        for item in page.data
        if "data-lote" in item
    ]
    assert rows == [("1", "UM_LOCAL"), ("2", "TODOS")]
    # Nenhum conflito na página aberta; os scripts dela são servidos.
    assert not any(page.alerts)
    scripts = {path.rsplit("/", 1)[1] for path in page.scripts}
    assert {"label-fields-7.js", "event-group-batches-2.js"} <= scripts
    assert all(login().get(path).status_code == 200 for path in page.scripts)
    # Salvar fica no fim, depois das etiquetas.
    assert page.text.index("Etiquetas do grupo") < page.text.index("Salvar alterações")


def test_missing_group_is_not_found(login) -> None:
    """Grupo inexistente devolve 404."""
    assert login().get(f"{URL}/99").status_code == 404


def test_save_renames_group(login, monkeypatch: pytest.MonkeyPatch) -> None:
    """A correção do nome volta à página do grupo com o aviso."""
    update = Mock(return_value=EventGroup(3, "Copa do Mundo 2027", True))
    monkeypatch.setattr(EventGroupRegistration, "update", update)

    response = login().post(
        f"{URL}/3",
        data={"name": "Copa do Mundo 2027", "has_labeling_test": "1"},
        follow_redirects=False,
    )

    assert response.status_code == 303 and response.headers["location"] == "3"
    assert update.call_args.args[0] == 3
    assert update.call_args.args[1].name == "Copa do Mundo 2027"


def test_refused_save_keeps_typed_values(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O erro volta na página em edição, com o nome, as faixas e o Novo lote."""
    refuse = Mock(side_effect=EventError('Já existe o grupo "Carnaval".'))
    monkeypatch.setattr(EventGroupRegistration, "update", refuse)

    response = login().post(
        f"{URL}/3",
        data={
            "name": "carnaval",
            "has_labeling_test": "1",
            "batch_ids": ["1", "2"],
            "batch_acronyms": ["SSA", "ALL"],
            "batch_initial_numbers": ["7", "17001"],
            "batch_final_numbers": ["400", "21000"],
            "batch_event_ids": ["", ""],
            "deleted_batch_ids": ["2"],
            "scope": "forbidden",
            "label_acronyms": ["NAO"],
            "label_initial_numbers": ["21001"],
            "label_final_numbers": ["25000"],
        },
    )

    page = HtmlPage(response.text)
    assert response.status_code == 400
    assert 'Já existe o grupo "Carnaval".' in page.text
    assert page.fields["name"] == ["carnaval"] and "Editando" in page.text
    assert page.fields["batch_acronyms"] == ["SSA", "ALL"]
    assert page.fields["batch_initial_numbers"] == ["7", "17001"]
    assert page.fields["batch_event_ids"] == ["", ""]
    assert page.fields["deleted_batch_ids"] == ["2"]
    # O Novo lote fica aberto, com o que foi digitado.
    assert "label_acronyms" not in page.hidden_fields
    assert page.fields["scope"] == ["forbidden"]


def test_group_art_page_reaches_batch_of_a_seat(login) -> None:
    """Pela página do grupo, o lote ligado a uma sede também tem a arte editável."""
    page = HtmlPage(login().get(f"{URL}/3/lotes/1/arte").text)
    assert "Arte do lote" in page.text and "Voltar ao grupo" in page.text
    assert f"{URL}/3/lotes/1/arte" in page.forms


def test_group_art_is_saved_for_the_batch(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A arte salva volta à página do grupo."""
    save = Mock()
    monkeypatch.setattr(LabelArtRegistration, "save", save)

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


def test_refused_trash_shows_the_reason(
    login, batch_writes: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Com etiqueta usada, o lote não tem lixeira, e o POST é recusado."""
    used = LabelBatch(3, None, "TODOS", 17001, 21000, "ALL", id=2, used=4)
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: [SEDE, used])
    client = login()

    page = HtmlPage(client.get(f"{URL}/3?edit=1").text)
    assert trashes(page) == {f"{URL}/3/lotes/excluir", f"{URL}/3/lotes/1/excluir"}
    page = client.post(f"{URL}/3/lotes/excluir").text
    assert "As etiquetas não foram excluídas" in page
    assert "no lote ALL (17001 a 21000)." in page
    batch_writes["delete_batches"].assert_not_called()
