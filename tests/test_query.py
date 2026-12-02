"""Testes da consulta e da edição de eventos."""

import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError
from psycopg.errors import ForeignKeyViolation
from psycopg.pq import DiagnosticField

from src.main import app
from src.modules.events.action_receipt import ActionReceipt
from src.modules.events.event_access import EventAccess
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_summary import EventSummary
from src.modules.events.models import EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.utils import efiscaliza_api, municipalities_api

FISCAL_ID = 7
URL = "/consulta/evento/5"


class InMemoryDb:
    """Aplica em memória as operações do handler, com rollback."""

    def __init__(self) -> None:
        self.events = {5: {
            "ID_EVENTO": 5, "NO_EVENTO": "São João <b>", "DT_INICIO": date(2026, 6, 1),
            "DT_FIM": date(2026, 6, 30), "VR_LATITUDE": Decimal("0.000000"),
            "VR_LONGITUDE": Decimal("-35.209000"), "CO_MUNICIPIO_IBGE": 2408102,
            "ID_FISCAL_RESPONSAVEL": 7, "IC_TESTE_ETIQUETAGEM": 1, "TX_OBSERVACAO": None,
            "CO_ACAO_INSPECAO": 248368, "TX_ACAO_INSPECAO": "ACAO_2026_00162",
        }}
        # IC_ABORDAGEM representa um papel que a tela não conhece.
        self.team = {
            fiscal: {"ID_FISCAL": fiscal, "IC_COORDENACAO": coordinates, "IC_ABORDAGEM": 1}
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

    def select(self, _handler, table, where, **options):
        if "CO_ACAO_INSPECAO" in where:
            # A busca da ação já cadastrada é uma leitura avulsa, fora da transação.
            return [
                {"ID_EVENTO": e["ID_EVENTO"], "NO_EVENTO": e["NO_EVENTO"]}
                for e in self.events.values() if e["CO_ACAO_INSPECAO"] == where["CO_ACAO_INSPECAO"]
            ]
        assert self.in_transaction
        if "ID_EVENTO__in" in where:
            return [dict(e) for i, e in self.events.items() if i in where["ID_EVENTO__in"]]
        if table == "TB_MUNICIPIO" and "CO_MUNICIPIO_IBGE__in" in where:
            return [
                {"CO_MUNICIPIO_IBGE": code, "NO_MUNICIPIO": "Natal", "SG_UF": "RN"}
                for code in where["CO_MUNICIPIO_IBGE__in"]
            ]
        if table == "TB_EVENTO":
            return [dict(self.events[i]) for i in self.events if i == where["ID_EVENTO"]]
        if table == "TB_MUNICIPIO":
            return [{"NO_MUNICIPIO": "Natal", "SG_UF": "RN"}]
        return [{"ID_FISCAL": fiscal} for fiscal in sorted(self.team)]

    def update(self, _handler, table, data, where):
        assert self.in_transaction
        target = self.events.get(where["ID_EVENTO"]) if table == "TB_EVENTO" else (
            self.team.get(where["ID_FISCAL"])
        )
        if target is not None:
            target.update(data)
        return int(target is not None)

    def delete(self, _handler, table, where):
        assert self.in_transaction and where["ID_EVENTO"] == 5
        for fiscal in where["ID_FISCAL__in"]:
            del self.team[fiscal]

    def insert(self, _handler, table, rows):
        assert self.in_transaction
        for row in rows:
            assert row["ID_FISCAL"] not in self.team
            self.team[row["ID_FISCAL"]] = {**row, "IC_ABORDAGEM": 0}


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> InMemoryDb:
    """Substitui as operações do handler de eventos."""
    memory = InMemoryDb()
    monkeypatch.setattr(EventHandler, "_unit_of_work", lambda h: memory.unit_of_work(h))
    for method, function in {
        "_select_batch": memory.select, "_update_row": memory.update,
        "_delete_batch": memory.delete, "_insert_batch": memory.insert,
    }.items():
        monkeypatch.setattr(EventHandler, method, lambda h, *a, _f=function, **k: _f(h, *a, **k))
    return memory


@pytest.fixture
def external(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui as consultas ao Ibama e ao eFiscaliza."""
    mocks = {
        "municipality": Mock(return_value={"code": 1, "name": "Outro", "state": "PB"}),
        "action": Mock(return_value=efiscaliza_api.InspectionAction("ACAO_NOVA", (), ())),
    }
    monkeypatch.setattr(municipalities_api, "identify_municipality", mocks["municipality"])
    monkeypatch.setattr(efiscaliza_api, "fetch_action", mocks["action"])
    return mocks


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, db, external):
    """Cria um cliente identificado no perfil e com os eventos informados."""
    def _login(role: str, events: tuple[int, ...] = (5,)) -> TestClient:
        access = EventPermissions({role: role}, role, [
            {"ID_EVENTO": i, "NO_EVENTO": f"Evento <{i}>"} for i in events
        ])
        monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)
        monkeypatch.setattr(FiscalHandler, "sync_fiscal", lambda *_: FISCAL_ID)
        monkeypatch.setattr(FiscalHandler, "list_fiscais_for_event", lambda _: [
            {"ID_FISCAL": i, "NO_FISCAL": f"Fiscal {i}"} for i in (7, 8, 9, 10)
        ])
        return TestClient(app, headers={"X-User-Name": "Fiscal", "X-User-Email": "f@example.test"})
    return _login


def form(**changes: object) -> dict[str, object]:
    """Monta os valores que a tela envia sem alterações, exceto as informadas."""
    return {
        "name": "São João <b>", "start_date": "2026-06-01", "end_date": "2026-06-30",
        "latitude": "0.000000", "longitude": "-35.209000", "responsible_fiscal_id": "7",
        "fiscal_ids": ["7", "8", "9"], "labeling_test": "1", "notes": "",
        "action_code": "248368", **changes,
    }


EDITORS = ["coordinator", "admin", "developer"]


@pytest.mark.parametrize("role", ["fiscal", *EDITORS])
def test_query_shows_locked_event(login, role: str) -> None:
    """Todos leem o evento preenchido, e só quem edita vê o botão Editar."""
    page = login(role).get(URL)

    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    for snippet in (
        'value="São João &lt;b&gt;"', 'value="2026-06-01"', 'value="0.000000"',
        'value="Natal (RN)"', 'value="248368"', 'value="ACAO_2026_00162"', 'data-modo="consulta"', 'data-id-evento="5"',
    ):
        assert snippet in page.text
    assert re.findall(r'name="fiscal_ids" value="(\d+)"', page.text) == ["7", "8", "9"]
    assert re.search(r'<option value="7" selected>', page.text)
    panels = re.findall(r'<fieldset class="wf-panel[^>]*>', page.text)
    assert len(panels) == 4 and all("disabled" in panel for panel in panels)
    assert "Salvar alterações</button>\n</div>\n</form>" not in page.text
    assert ("?edit=1" in page.text) == (role in EDITORS)
    assert ("Somente leitura." in page.text) == (role == "fiscal")


@pytest.mark.parametrize("role", ["fiscal", *EDITORS])
def test_edit_unlocks_fields_only_when_allowed(login, role: str) -> None:
    """O parâmetro edit não libera os campos de quem não tem permissão."""
    page = login(role).get(URL, params={"edit": 1})

    panels = re.findall(r'<fieldset class="wf-panel[^>]*>', page.text)
    assert any("disabled" in panel for panel in panels) == (role == "fiscal")


def test_fiscal_cannot_save_even_by_posting_the_form(login, db) -> None:
    """A permissão é conferida no servidor."""
    before = deepcopy((db.events, db.team))

    assert login("fiscal").post(URL, data=form(name="Invasão")).status_code == 403
    assert (db.events, db.team) == before


@pytest.mark.parametrize("role", EDITORS)
def test_event_outside_role_is_neither_read_nor_saved(login, db, role: str) -> None:
    """Coordenar outro evento não dá acesso a este."""
    before = deepcopy((db.events, db.team))
    client = login(role, events=(6,))

    assert client.get(URL).status_code == 404
    assert client.post(URL, data=form(name="Invasão")).status_code == 404
    assert (db.events, db.team) == before


def test_anonymous_can_neither_view_nor_save(login, db) -> None:
    """Sem identidade, nada é exibido ou gravado."""
    before = deepcopy((db.events, db.team))
    client = login("admin")
    del client.headers["X-User-Email"]

    assert client.get("/consulta/evento").status_code == 401
    assert client.get(URL).status_code == 401
    assert client.post(URL, data=form()).status_code == 401
    assert (db.events, db.team) == before


@pytest.mark.parametrize("path", ["0", "-1", "2147483648", "abc"])
def test_invalid_identifier_is_rejected(login, path: str) -> None:
    """Identificadores fora do intervalo não chegam ao banco."""
    assert login("admin").get(f"/consulta/evento/{path}").status_code == 422


@pytest.mark.parametrize("role", EDITORS)
def test_saving_without_changes_skips_external_services(login, db, external, role: str) -> None:
    """Conserva ação, município e papéis, mesmo com os serviços fora do ar."""
    for service in external.values():
        service.side_effect = RuntimeError("fora do ar")
    before = deepcopy((db.events, db.team))

    response = login(role).post(URL, data=form(), follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (303, "5")
    assert (db.events, db.team) == before


def test_save_shows_notice_once(login, db) -> None:
    """Volta à consulta com o aviso, que não se repete."""
    client = login("coordinator")

    page = client.post(URL, data=form(name=" Novo nome ", notes="Obs"))

    assert "As alterações de Novo nome foram salvas." in page.text
    assert "Cadastrar outro evento" not in page.text
    assert "aviso-cadastro" not in client.get(URL).text
    assert db.events[5]["NO_EVENTO"] == "Novo nome"
    assert db.events[5]["TX_OBSERVACAO"] == "Obs"


def test_team_change_preserves_other_roles(login, db) -> None:
    """Remove e inclui fiscais sem recriar os vínculos que permanecem."""
    login("admin").post(URL, data=form(fiscal_ids=["9", "10"]))

    assert sorted(db.team) == [7, 9, 10]
    assert db.team[7]["IC_COORDENACAO"] == 1
    assert db.team[9] == {"ID_FISCAL": 9, "IC_COORDENACAO": 1, "IC_ABORDAGEM": 1}
    assert db.team[10]["IC_COORDENACAO"] == 0


@pytest.mark.parametrize(("new", "team", "expected"), [
    ("8", ["7", "8", "9"], {7: 0, 8: 1, 9: 1}),
    ("10", ["7", "8"], {7: 0, 8: 0, 10: 1}),
    ("8", ["8"], {8: 1}),
    ("", ["7", "8", "9"], {7: 0, 8: 0, 9: 1}),
])
def test_responsible_change_moves_coordination(
    login, db, new: str, team: list[str], expected: dict[int, int]
) -> None:
    """O responsável precisa coordenar, e o anterior deixa de coordenar."""
    response = login("admin").post(
        URL, data=form(responsible_fiscal_id=new, fiscal_ids=team), follow_redirects=False
    )

    assert response.status_code == 303
    assert {i: member["IC_COORDENACAO"] for i, member in db.team.items()} == expected
    assert db.events[5]["ID_FISCAL_RESPONSAVEL"] == (int(new) if new else None)


def test_changed_coordinate_recalculates_municipality(login, db, external) -> None:
    """Só consulta o Ibama quando o ponto muda."""
    login("admin").post(URL, data=form(latitude="-7"))

    external["municipality"].assert_called_once_with(-7.0, -35.209)
    assert db.events[5]["CO_MUNICIPIO_IBGE"] == 1


def test_remove_coordinates(login, db) -> None:
    """As coordenadas são opcionais e podem ser esvaziadas."""
    login("admin").post(URL, data=form(latitude="", longitude=""))

    event = db.events[5]
    assert [event[c] for c in ("VR_LATITUDE", "VR_LONGITUDE", "CO_MUNICIPIO_IBGE")] == [None] * 3
    assert event["CO_ACAO_INSPECAO"] == 248368


def test_action_cannot_be_removed(login, db) -> None:
    """Todo evento mantém uma ação de inspeção."""
    before = deepcopy(db.events)

    response = login("admin").post(URL, data=form(action_code=""))

    assert response.status_code == 400
    assert "Informe o código da ação de inspeção." in response.text
    assert db.events == before


def test_action_from_other_event_does_not_replace_saved_one(login, db) -> None:
    """A edição não pode trocar a ação por uma que já pertence a outro evento."""
    db.events[6] = {**db.events[5], "ID_EVENTO": 6, "NO_EVENTO": "Carnaval", "CO_ACAO_INSPECAO": 999}
    before = deepcopy(db.events)
    receipt = ActionReceipt().issue(999, "ACAO_NOVA", FISCAL_ID)

    response = login("admin").post(URL, data=form(action_code="999", action_receipt=receipt))

    assert response.status_code == 400
    assert "Esta ação já está cadastrada no evento &#34;Carnaval&#34; (nº 6)." in response.text
    assert db.events == before


def test_changed_action_requires_receipt(login, db) -> None:
    """O comprovante da ação gravada não serve para outra."""
    client = login("admin")
    saved = re.search(r'name="action_receipt" type="hidden"\s+value="([^"]+)"', client.get(URL).text)
    before = deepcopy(db.events)

    for receipt in ("", saved[1]):
        response = client.post(URL, data=form(action_code="999", action_receipt=receipt))
        assert response.status_code == 400
        assert "O código não corresponde à ação consultada." in response.text
    assert db.events == before

    new_receipt = ActionReceipt().issue(999, "ACAO_NOVA", FISCAL_ID)
    assert client.post(URL, data=form(action_code="999", action_receipt=new_receipt)).status_code == 200
    assert db.events[5]["CO_ACAO_INSPECAO"] == 999
    assert db.events[5]["TX_ACAO_INSPECAO"] == "ACAO_NOVA"


def test_error_keeps_edit_mode_and_saved_action(login, db) -> None:
    """Reapresenta os campos liberados, com o que foi digitado."""
    before = deepcopy(db.events)

    page = login("admin").post(URL, data=form(name="Digitado", end_date="2020-01-01"))

    assert page.status_code == 400
    assert "As alterações não foram salvas" in page.text
    assert 'value="Digitado"' in page.text
    assert 'value="ACAO_2026_00162"' in page.text
    assert not any("disabled" in p for p in re.findall(r'<fieldset class="wf-panel[^>]*>', page.text))
    assert db.events == before


@pytest.mark.parametrize(("error", "status", "message"), [
    (OperationalError("detalhe interno"), 503, "Não foi possível gravar o evento"),
    (
        ForeignKeyViolation(info={DiagnosticField.CONSTRAINT_NAME: b"FK_TB_EVENTO_FISCAL_TB_FISCAL"}),
        400, "Um dos fiscais da equipe não está mais disponível.",
    ),
])
def test_team_failure_rolls_back_event(
    login, db, monkeypatch: pytest.MonkeyPatch, error: Exception, status: int, message: str
) -> None:
    """Evento e equipe são salvos juntos ou não são salvos."""
    before = deepcopy((db.events, db.team))
    monkeypatch.setattr(EventHandler, "_insert_batch", Mock(side_effect=error))

    page = login("admin").post(URL, data=form(name="X", fiscal_ids=["10"]))

    assert page.status_code == status
    assert message in page.text
    assert "detalhe interno" not in page.text
    assert (db.events, db.team) == before


def test_event_deleted_during_edit(login, db, monkeypatch: pytest.MonkeyPatch) -> None:
    """Informa que o evento deixou de existir entre a leitura e a gravação."""
    monkeypatch.setattr(EventHandler, "update_event", lambda *_: False)

    page = login("admin").post(URL, data=form())

    assert page.status_code == 400
    assert "O evento não existe mais." in page.text


def test_user_who_loses_access_returns_home(login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sair da própria equipe não leva a uma página de erro."""
    client = login("coordinator")
    original = EventAccess().fetch(0, "")
    empty = EventPermissions({"fiscal": "Fiscal"}, "fiscal", [])
    monkeypatch.setattr(EventAccess, "fetch", Mock(side_effect=[original, empty]))

    response = client.post(URL, data=form(), follow_redirects=False)

    assert response.headers["location"] == "../../"


def test_event_list_and_active_event(login, db) -> None:
    """Lista os eventos acessíveis ou abre o selecionado no cabeçalho."""
    db.events[6] = {
        **db.events[5], "ID_EVENTO": 6, "NO_EVENTO": "Sem dados",
        "DT_INICIO": None, "DT_FIM": None, "CO_MUNICIPIO_IBGE": None,
    }
    db.events[7] = {**db.events[5], "ID_EVENTO": 7, "NO_EVENTO": "De outra equipe"}
    client = login("fiscal", events=(5, 6))

    listing = client.get("/consulta/evento")
    assert 'href="http://testserver/consulta/evento/5"' in listing.text
    for snippet in (
        "São João &lt;b&gt;", "Natal (RN)", "01/06/2026 a 30/06/2026",
        "Sem dados", "Local não informado", "Período não informado",
    ):
        assert snippet in listing.text
    assert "De outra equipe" not in listing.text

    client.post("/contexto", data={"event_id": 5})
    response = client.get("/consulta/evento", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "evento/5")
    assert "Sem dados" in client.get("/consulta/evento", params={"all": 1}).text


def test_empty_list(login) -> None:
    """Orienta quem não tem eventos no perfil."""
    assert "Nenhum evento disponível." in login("fiscal", events=()).get("/consulta/evento").text


def test_support_urls_are_relative_to_page(login) -> None:
    """Os endereços funcionam quando o proxy remove o prefixo público."""
    page = login("admin").get(URL).text

    assert 'data-consulta-url="../../eventos/municipio"' in page
    assert 'data-acao-url="../../eventos/acao-fiscalizacao"' in page


@pytest.mark.parametrize("role", ["fiscal", *EDITORS])
def test_permission_requires_role_and_event(role: str) -> None:
    """A regra de edição não depende de a rota já ter filtrado o evento."""
    access = EventPermissions({}, role, [{"ID_EVENTO": 5}])

    assert access.can_view(5) and not access.can_view(6)
    assert access.can_edit(5) == (role in EDITORS)
    assert not access.can_edit(6)


@pytest.mark.parametrize(("today", "status"), [
    (date(2026, 5, 31), "previsto"), (date(2026, 6, 1), "andamento"),
    (date(2026, 6, 30), "andamento"), (date(2026, 7, 1), "encerrado"),
])
def test_status_includes_first_and_last_day(today: date, status: str) -> None:
    """O evento está em andamento nos dias de início e de fim."""
    assert EventSummary.get_status(date(2026, 6, 1), date(2026, 6, 30), today) == status


@pytest.mark.parametrize(("start", "end", "period", "status"), [
    (None, None, "Período não informado", ""),
    (date(2026, 6, 1), date(2026, 6, 1), "01/06/2026", "andamento"),
    (date(2026, 6, 1), None, "01/06/2026", ""),
])
def test_incomplete_period(start, end, period: str, status: str) -> None:
    """Datas ausentes ou iguais não geram intervalos estranhos."""
    assert EventSummary.format_period(start, end) == period
    assert EventSummary.get_status(start, end, date(2026, 6, 1)) == status


def test_event_list_failure(login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Falha do banco na lista não expõe detalhes."""
    client = login("admin")
    monkeypatch.setattr(
        EventHandler, "list_summaries", Mock(side_effect=OperationalError("detalhe interno"))
    )

    response = client.get("/consulta/evento")

    assert response.status_code == 503
    assert "detalhe interno" not in response.text
