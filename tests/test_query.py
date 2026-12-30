"""Testes da consulta e da edição de eventos."""

import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from doubles import stub
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError

from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.issues.issue_handler import IssueHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.utils import efiscaliza_api

FISCAL_ID = 7
URL = "/consulta/evento/5"


class InMemoryDb:
    """Aplica em memória as operações do handler, com rollback."""

    def __init__(self) -> None:
        self.events = {
            5: {
                "ID_EVENTO": 5,
                "NO_EVENTO": "São João <b>",
                "DT_INICIO": date(2026, 6, 1),
                "DT_FIM": date(2026, 6, 30),
                "VR_LATITUDE": Decimal("0.000000"),
                "VR_LONGITUDE": Decimal("-35.209000"),
                "CO_MUNICIPIO_IBGE": 2408102,
                "SG_UF": "RN",
                "ID_FISCAL_RESPONSAVEL": 7,
                "IC_TESTE_ETIQUETAGEM": 1,
                "ID_GRUPO_EVENTO": None,
                "TX_OBSERVACAO": None,
                "CO_ACAO_INSPECAO": 248368,
                "TX_ACAO_INSPECAO": "ACAO_2026_00162",
                "IC_ATIVO": 1,
            }
        }
        # IC_ABORDAGEM representa um papel que a tela não conhece.
        self.team = {
            fiscal: {
                "ID_FISCAL": fiscal,
                "IC_COORDENACAO": coordinates,
                "IC_ABORDAGEM": 1,
            }
            for fiscal, coordinates in ((7, 1), (8, 0), (9, 1))
        }
        self.in_transaction = False

    @contextmanager
    def unit_of_work(self, _handler):
        snapshot = deepcopy((self.events, self.team))
        self.in_transaction = True
        try:
            yield
        except Exception:
            self.events, self.team = snapshot
            raise
        finally:
            self.in_transaction = False

    def select(self, _handler, table, where=None, **options):
        where = dict(where or {})
        # O handler lê só eventos ativos; os excluídos ficam com IC_ATIVO = 0.
        active_only = where.pop("IC_ATIVO", None) == 1
        events = {
            i: e
            for i, e in self.events.items()
            if not active_only or e["IC_ATIVO"] == 1
        }
        if "CO_ACAO_INSPECAO" in where:
            # A busca da ação já cadastrada é uma leitura avulsa, fora da transação.
            return [
                {"ID_EVENTO": e["ID_EVENTO"], "NO_EVENTO": e["NO_EVENTO"]}
                for e in events.values()
                if e["CO_ACAO_INSPECAO"] == where["CO_ACAO_INSPECAO"]
            ]
        if table == "TB_GRUPO_EVENTO":
            # A lista de grupos do formulário também é uma leitura avulsa.
            return [
                {
                    "ID_GRUPO_EVENTO": 3,
                    "NO_GRUPO_EVENTO": "Copa do Mundo",
                    "IC_TESTE_ETIQUETAGEM": 1,
                }
            ]
        assert self.in_transaction
        if not where:
            return [dict(e) for e in events.values()]
        if "ID_EVENTO__in" in where:
            return [dict(e) for i, e in events.items() if i in where["ID_EVENTO__in"]]
        if table == "TB_FISCAL":
            return [
                {"ID_FISCAL": i, "NO_FISCAL": f"Fiscal {i}"}
                for i in where["ID_FISCAL__in"]
            ]
        if table == "TB_MUNICIPIO" and "CO_MUNICIPIO_IBGE__in" in where:
            # O código 1 representa um município de outro estado.
            return [
                {"CO_MUNICIPIO_IBGE": code, "NO_MUNICIPIO": "Natal", "SG_UF": "RN"}
                if code != 1
                else {"CO_MUNICIPIO_IBGE": 1, "NO_MUNICIPIO": "Recife", "SG_UF": "PE"}
                for code in where["CO_MUNICIPIO_IBGE__in"]
            ]
        if table == "TB_EVENTO":
            return [dict(events[i]) for i in events if i == where["ID_EVENTO"]]
        if table == "TB_MUNICIPIO":
            return [{"NO_MUNICIPIO": "Natal", "SG_UF": "RN"}]
        return [{"ID_FISCAL": fiscal} for fiscal in sorted(self.team)]

    def update(self, _handler, table, data, where):
        target = (
            self.events.get(where["ID_EVENTO"])
            if table == "TB_EVENTO"
            else (self.team.get(where["ID_FISCAL"]))
        )
        # A condição IC_ATIVO (1 ao excluir, 0 ao reativar) precisa casar.
        if (
            "IC_ATIVO" in where
            and target is not None
            and target["IC_ATIVO"] != where["IC_ATIVO"]
        ):
            target = None
        if target is not None:
            target.update(data)
        return int(target is not None)

    def delete(self, _handler, table, where):
        assert self.in_transaction and where["ID_EVENTO"] == 5
        if table == "TB_EVENTO":
            return int(self.events.pop(5, None) is not None)
        for fiscal in where.get("ID_FISCAL__in", list(self.team)):
            del self.team[fiscal]
        return 1

    def insert(self, _handler, table, rows):
        assert self.in_transaction
        for row in rows:
            assert row["ID_FISCAL"] not in self.team
            self.team[row["ID_FISCAL"]] = {**row, "IC_ABORDAGEM": 0}


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> InMemoryDb:
    """Substitui as operações do handler de eventos."""
    memory = InMemoryDb()
    stub(monkeypatch, EventHandler, _unit_of_work=lambda h: memory.unit_of_work(h))
    for method, function in {
        "_select_batch": memory.select,
        "_update_row": memory.update,
        "_delete_batch": memory.delete,
        "_delete_row": memory.delete,
        "_insert_batch": memory.insert,
    }.items():
        monkeypatch.setattr(
            EventHandler, method, lambda h, *a, _f=function, **k: _f(h, *a, **k)
        )
    return memory


@pytest.fixture
def external(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui as consultas ao Ibama e ao eFiscaliza."""
    mocks = {
        "municipality": Mock(return_value={"code": 1, "name": "Outro", "state": "PB"}),
        "action": Mock(
            return_value=efiscaliza_api.InspectionAction("ACAO_NOVA", (), ())
        ),
    }
    stub(monkeypatch, EventRegistration, identify_municipality=mocks["municipality"])
    monkeypatch.setattr(efiscaliza_api, "fetch_action", mocks["action"])
    return mocks


# Vínculo de cada usuário de teste com o evento 5: modo em uso e equipe
# ({evento: coordena}). No modo elevado, todos os eventos são de trabalho.
PERSONAS = {
    "outsider": ("fiscal", {}),
    "team": ("fiscal", {5: False}),
    "coordinator": ("fiscal", {5: True}),
    "admin": ("admin", {}),
    "developer": ("developer", {}),
}
EDITORS = ["coordinator", "admin", "developer"]
ELEVATED = ["admin", "developer"]
READERS = ["outsider", "team"]


def permissions(
    persona: str, team: dict[int, bool] | None = None, all_events=(5,)
) -> EventPermissions:
    """Monta as permissões de um usuário de teste."""
    role, default_team = PERSONAS[persona]
    team = default_team if team is None else team
    return EventPermissions(
        {"fiscal": "Fiscal", role: role},
        role,
        team,
        [{"ID_EVENTO": i, "NO_EVENTO": f"Evento <{i}>"} for i in all_events],
    )


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, sign_in, db, external):
    """Cria um cliente identificado como um dos usuários de PERSONAS."""

    def _login(persona: str, team: dict[int, bool] | None = None) -> TestClient:
        stub(monkeypatch, LabelBatchHandler, list_batches=[])
        stub(
            monkeypatch,
            FiscalHandler,
            list_fiscais_for_event=[
                {"ID_FISCAL": i, "NO_FISCAL": f"Fiscal {i}"} for i in (7, 8, 9, 10)
            ],
        )
        access = permissions(persona, team, tuple(db.events))
        return sign_in(access.role, access.team, access.events, FISCAL_ID)

    return _login


def form(**changes: object) -> dict[str, object]:
    """Monta os valores que a tela envia sem alterações, exceto as informadas."""
    return {
        "name": "São João <b>",
        "start_date": "2026-06-01",
        "end_date": "2026-06-30",
        "latitude": "0.000000",
        "longitude": "-35.209000",
        "responsible_fiscal_id": "7",
        "fiscal_ids": ["7", "8", "9"],
        "has_labeling_test": "1",
        "notes": "",
        "inspection_action_code": "248368",
        **changes,
    }


# Campos do evento 5 como a página os mostra.
SAVED = {
    "name": ["São João <b>"],
    "start_date": ["2026-06-01"],
    "latitude": ["0.000000"],
    "municipio-evento": ["Natal (RN)"],
    "inspection_action_code": ["248368"],
    "texto-acao-evento": ["ACAO_2026_00162"],
    "fiscal_ids": ["7", "8", "9"],
    "responsible_fiscal_id": ["7"],
}


def page_actions(page: str) -> HtmlPage:
    """Cancelar e Salvar do fim da página, que só existem na edição."""
    return HtmlPage(page, within="acoes-evento")


@pytest.mark.parametrize("role", [*READERS, *EDITORS])
def test_query_shows_locked_event(login, role: str) -> None:
    """Todos leem o evento; só quem edita vê o botão e tem os campos com edit=1."""
    client = login(role)
    page = client.get(URL)

    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    shown = HtmlPage(page.text)
    assert {name: shown.fields[name] for name in SAVED} == SAVED
    assert set(SAVED) <= shown.disabled_fields
    assert not page_actions(page.text).buttons
    assert ("Editar evento" in shown.link_targets) == (role in EDITORS)
    assert ("Somente leitura" in shown.text) == (role in READERS)
    assert ("Excluir evento" in shown.buttons) == (role in ELEVATED)

    editing = HtmlPage(client.get(URL, params={"edit": 1}).text)
    assert ("name" in editing.disabled_fields) == (role in READERS)


def test_saving_without_changes_skips_external_services(login, db, external) -> None:
    """Conserva ação, município e papéis, mesmo com os serviços fora do ar."""
    for service in external.values():
        service.side_effect = RuntimeError("fora do ar")
    before = deepcopy((db.events, db.team))

    response = login("coordinator").post(URL, data=form(), follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (303, "5")
    assert (db.events, db.team) == before


def test_team_change_preserves_other_roles(login, db) -> None:
    """Remove e inclui fiscais sem recriar os vínculos que permanecem."""
    login("admin").post(URL, data=form(fiscal_ids=["9", "10"]))

    assert sorted(db.team) == [7, 9, 10]
    assert db.team[7]["IC_COORDENACAO"] == 1
    assert db.team[9] == {"ID_FISCAL": 9, "IC_COORDENACAO": 1, "IC_ABORDAGEM": 1}
    assert db.team[10]["IC_COORDENACAO"] == 0


@pytest.mark.parametrize(
    ("new", "team", "expected"),
    [
        ("8", ["7", "8", "9"], {7: 0, 8: 1, 9: 1}),
        ("10", ["7", "8"], {7: 0, 8: 0, 10: 1}),
        ("8", ["8"], {8: 1}),
    ],
)
def test_responsible_change_moves_coordination(
    login, db, new: str, team: list[str], expected: dict[int, int]
) -> None:
    """O responsável precisa coordenar, e o anterior deixa de coordenar."""
    response = login("admin").post(
        URL,
        data=form(responsible_fiscal_id=new, fiscal_ids=team),
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert {i: member["IC_COORDENACAO"] for i, member in db.team.items()} == expected
    assert db.events[5]["ID_FISCAL_RESPONSAVEL"] == int(new)


def test_changed_coordinate_recalculates_municipality(login, db, external) -> None:
    """Só consulta o Ibama quando o ponto muda."""
    login("admin").post(URL, data=form(latitude="-7"))

    external["municipality"].assert_called_once_with(-7.0, -35.209)
    assert db.events[5]["CO_MUNICIPIO_IBGE"] == 1


def test_kept_action_refuses_new_fiscais(login, db, monkeypatch) -> None:
    """Sem nova consulta da ação, a edição não cria fiscais em TB_FISCAL."""
    insert = Mock()
    stub(monkeypatch, FiscalHandler, insert_minimal_fiscal=insert)
    before = deepcopy((db.events, db.team))

    response = login("admin").post(URL, data=form(new_fiscal_names=["Fiscal Novo"]))

    assert response.status_code == 400
    assert "Verifique a ação de inspeção para incluir fiscais" in response.text
    assert (db.events, db.team) == before
    insert.assert_not_called()


def test_changed_action_requires_receipt(login, db) -> None:
    """O comprovante da ação gravada não serve para outra."""
    client = login("admin")
    (saved,) = HtmlPage(client.get(URL).text).fields["action_receipt"]
    before = deepcopy(db.events)

    for receipt in ("", saved):
        response = client.post(
            URL, data=form(inspection_action_code="999", action_receipt=receipt)
        )
        assert response.status_code == 400
        assert "O código não corresponde à ação consultada." in response.text
    assert db.events == before

    new_receipt = ActionReceipt().issue(999, "ACAO_NOVA", FISCAL_ID)
    assert (
        client.post(
            URL, data=form(inspection_action_code="999", action_receipt=new_receipt)
        ).status_code
        == 200
    )
    assert db.events[5]["CO_ACAO_INSPECAO"] == 999
    assert db.events[5]["TX_ACAO_INSPECAO"] == "ACAO_NOVA"


def test_action_can_be_added_later(login, db, external) -> None:
    """O evento sem ação é salvo assim e recebe a ação depois, já verificada."""
    db.events[5].update(CO_ACAO_INSPECAO=None, TX_ACAO_INSPECAO=None)
    client = login("coordinator")
    before = deepcopy(db.events)

    kept = client.post(
        URL, data=form(inspection_action_code=""), follow_redirects=False
    )
    assert kept.status_code == 303 and db.events == before
    external["action"].assert_not_called()

    # Um código inválido não passa por "sem ação".
    refused = client.post(URL, data=form(inspection_action_code="abc"))
    assert refused.status_code == 400
    assert "Informe um código de ação válido." in refused.text

    receipt = ActionReceipt().issue(999, "ACAO_NOVA", FISCAL_ID)
    added = client.post(
        URL,
        data=form(inspection_action_code="999", action_receipt=receipt),
        follow_redirects=False,
    )
    assert added.status_code == 303
    assert db.events[5]["CO_ACAO_INSPECAO"] == 999
    assert db.events[5]["TX_ACAO_INSPECAO"] == "ACAO_NOVA"


def test_saved_action_cannot_be_removed(login, db) -> None:
    """A ação gravada pode ser trocada, mas não retirada."""
    before = deepcopy(db.events)

    response = login("admin").post(URL, data=form(inspection_action_code=" "))

    assert response.status_code == 400
    assert "ela pode ser trocada, não retirada." in response.text
    assert db.events == before


def test_team_failure_rolls_back_event(
    login, db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Evento e equipe são salvos juntos ou não são salvos."""
    before = deepcopy((db.events, db.team))
    stub(monkeypatch, EventHandler, _insert_batch=OperationalError("detalhe interno"))

    page = login("admin").post(URL, data=form(name="X", fiscal_ids=["10"]))

    assert page.status_code == 503
    assert "Não foi possível gravar o evento" in page.text
    assert "detalhe interno" not in page.text
    assert (db.events, db.team) == before


def test_elevated_mode_deactivates_event(login, db) -> None:
    """A exclusão grava IC_ATIVO = 0, mantém a equipe e deixa o evento só para leitura."""
    client = login("admin")
    client.post("/contexto", data={"event_id": 5})
    team = deepcopy(db.team)

    response = client.post(f"{URL}/excluir", follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (
        303,
        "../lista",
    )
    assert db.events[5]["IC_ATIVO"] == 0 and db.team == team
    listing = client.get("/consulta/evento/lista").text
    notice = HtmlPage(listing, within="aviso").text
    assert "Evento excluído" in notice and "São João <b> foi excluído." in notice
    # Deixa de ser evento de trabalho, mas continua na seção dos desativados.
    assert HtmlPage(listing, within="evento").fields["event_id"] == [""]
    assert 5 in listed(listing)

    page = HtmlPage(client.get(URL).text)
    assert "Desativado" in page.text
    assert "Editar evento" not in page.link_targets
    assert "Excluir evento" not in page.buttons
    # Nem a edição pedida pela URL nem um POST forjado alteram o evento.
    assert "name" in HtmlPage(client.get(f"{URL}?edit=1").text).disabled_fields
    assert client.post(URL, data=form()).status_code == 409
    assert client.post(f"{URL}/excluir").status_code == 409


def test_elevated_mode_reactivates_event(login, db) -> None:
    """O modo elevado reativa um evento desativado, que volta a ser editável."""
    db.events[5]["IC_ATIVO"] = 0
    client = login("admin")
    assert "Reativar evento" in HtmlPage(client.get(URL).text).buttons

    response = client.post(f"{URL}/reativar", follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (303, "../5")
    assert db.events[5]["IC_ATIVO"] == 1
    page = HtmlPage(client.get(URL).text)
    assert "Evento reativado" in page.text and "Reativar evento" not in page.buttons
    assert "Editar evento" in page.link_targets
    assert client.post(f"{URL}/reativar").status_code == 409


def test_reactivation_refused_when_action_is_taken(login, db) -> None:
    """Outro evento ativo com a mesma ação impede a reativação."""
    db.events[5]["IC_ATIVO"] = 0
    db.events[6] = {**db.events[5], "ID_EVENTO": 6, "NO_EVENTO": "Novo", "IC_ATIVO": 1}

    response = login("admin").post(f"{URL}/reativar")

    assert db.events[5]["IC_ATIVO"] == 0
    assert "O evento não foi reativado" in response.text
    assert "Novo" in response.text and "(nº 6)" in response.text


def test_event_without_action_is_reactivated(login, db) -> None:
    """Outro evento ativo também sem ação não impede a reativação."""
    db.events[5].update(CO_ACAO_INSPECAO=None, TX_ACAO_INSPECAO=None, IC_ATIVO=0)
    db.events[6] = {**db.events[5], "ID_EVENTO": 6, "IC_ATIVO": 1}

    login("admin").post(f"{URL}/reativar", follow_redirects=False)

    assert db.events[5]["IC_ATIVO"] == 1


@pytest.mark.parametrize(
    ("persona", "registers", "edits"),
    [
        ("outsider", False, False),
        ("team", True, False),
        ("coordinator", True, True),
        ("admin", True, True),
        ("developer", True, True),
    ],
)
def test_permissions_by_link_and_mode(
    persona: str, registers: bool, edits: bool
) -> None:
    """Equipe registra, coordenação e modo elevado editam; só o modo elevado exclui."""
    access = permissions(persona, all_events=(5, 6))

    assert access.can_register(5) == registers
    assert access.can_edit(5) == edits
    assert access.can_delete(5) == access.is_elevated
    assert access.can_register(6) == access.can_edit(6) == access.is_elevated


def test_outsider_only_consults_the_event(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quem não integra a equipe escolhe o evento, mas só para consultar."""
    stub(monkeypatch, IssueHandler, list_records=Mock(side_effect=OperationalError))
    client = login("outsider")
    assert "você não integra nenhuma" in client.get("/cadastro/incidente").text

    assert client.post("/contexto", data={"event_id": 5}).status_code == 200
    page = HtmlPage(client.get("/cadastro/incidente").text)
    assert "Só a equipe do evento Evento <5> registra nele" in page.text
    assert "Tipos de cadastro" not in page.menus and "notes" not in page.fields
    assert "só pode consultar" in client.get("/consulta/incidente").text

    # A ficha do evento escolhido volta à página dele, não à escolha.
    record = HtmlPage(client.get(URL).text)
    assert record.link_targets["Voltar ao evento"] == "/eventos/5"


@pytest.mark.parametrize(
    ("next_route", "path"),
    [
        ("registration_issue", "/cadastro/incidente"),
        # Só páginas GET sem parâmetros são aceitas como retorno.
        ("", "/"),
        ("select_context", "/"),
        ("delete_event", "/"),
        ("//exemplo.test", "/"),
        # Escolher o evento no Início e nas páginas de eventos abre a página dele.
        ("index", "/eventos/5"),
        ("event_page", "/eventos/5"),
        ("query_event_detail", "/eventos/5"),
        ("query_event_list", "/eventos/5"),
        ("query_event_group", "/eventos/5"),
    ],
)
def test_choosing_event_returns_to_the_page(login, next_route: str, path: str) -> None:
    """A escolha do evento volta à página de registro ou abre a do evento."""
    response = login("team").post(
        "/contexto",
        data={"event_id": 5, "next_route": next_route},
        follow_redirects=False,
    )
    assert response.headers["location"] == f"http://testserver{path}"


def listed(page: str) -> set[int]:
    """IDs dos eventos da lista: a página dos ativos ou a ficha dos desativados."""
    paths = r"/(?:eventos|consulta/evento)/(\d+)$"
    return {int(m[1]) for link in HtmlPage(page).links if (m := re.search(paths, link))}


def test_event_with_labels_keeps_its_group(
    login, db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trocar de grupo poderia repetir números de etiquetas."""
    db.events[5]["ID_GRUPO_EVENTO"] = 3
    stub(monkeypatch, EventHandler, has_labels=True)

    response = login("admin").post(URL, data=form(in_group="0"))

    assert response.status_code == 400
    assert "não pode mudar de grupo" in response.text
    assert db.events[5]["ID_GRUPO_EVENTO"] == 3
