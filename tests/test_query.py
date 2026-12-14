"""Testes da consulta e da edição de eventos."""

import re
from contextlib import closing, contextmanager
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
from src.modules.events.event_filters import EventFilters
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import GLOBAL_ROLES, Event, EventPermissions
from src.modules.fiscais.fiscal_handler import FiscalHandler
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
    monkeypatch.setattr(EventHandler, "_unit_of_work", lambda h: memory.unit_of_work(h))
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
    monkeypatch.setattr(
        EventRegistration, "identify_municipality", mocks["municipality"]
    )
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
    ids = all_events if role in GLOBAL_ROLES else sorted(team)
    return EventPermissions(
        {"fiscal": "Fiscal", role: role},
        role,
        team,
        [{"ID_EVENTO": i, "NO_EVENTO": f"Evento <{i}>"} for i in ids],
    )


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, db, external):
    """Cria um cliente identificado como um dos usuários de PERSONAS."""

    def _login(persona: str, team: dict[int, bool] | None = None) -> TestClient:
        access = permissions(persona, team, tuple(db.events))
        monkeypatch.setattr(EventAccess, "fetch", lambda *_: access)
        monkeypatch.setattr(FiscalHandler, "sync_fiscal", lambda *_: FISCAL_ID)
        monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: [])
        monkeypatch.setattr(
            FiscalHandler,
            "list_fiscais_for_event",
            lambda _: [
                {"ID_FISCAL": i, "NO_FISCAL": f"Fiscal {i}"} for i in (7, 8, 9, 10)
            ],
        )
        return TestClient(
            app, headers={"X-User-Name": "Fiscal", "X-User-Email": "f@example.test"}
        )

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
        "labeling_test": "1",
        "notes": "",
        "action_code": "248368",
        **changes,
    }


@pytest.mark.parametrize("role", [*READERS, *EDITORS])
def test_query_shows_locked_event(login, role: str) -> None:
    """Todos leem o evento preenchido, e só quem edita vê o botão Editar."""
    page = login(role).get(URL)

    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    for snippet in (
        'value="São João &lt;b&gt;"',
        'value="2026-06-01"',
        'value="0.000000"',
        'value="Natal (RN)"',
        'value="248368"',
        'value="ACAO_2026_00162"',
        'data-modo="consulta"',
        'data-id-evento="5"',
    ):
        assert snippet in page.text
    assert re.findall(r'name="fiscal_ids" value="(\d+)"', page.text) == ["7", "8", "9"]
    assert re.search(r'<option value="7" selected>', page.text)
    panels = re.findall(r'<fieldset class="wf-panel[^>]*>', page.text)
    assert len(panels) == 4 and all("disabled" in panel for panel in panels)
    assert "Salvar alterações</button>\n</div>\n</form>" not in page.text
    assert ("?edit=1" in page.text) == (role in EDITORS)
    assert ("Somente leitura</span>" in page.text) == (role in READERS)
    assert ("Excluir evento" in page.text) == (role in ELEVATED)


@pytest.mark.parametrize("role", [*READERS, *EDITORS])
def test_edit_unlocks_fields_only_when_allowed(login, role: str) -> None:
    """O parâmetro edit não libera os campos de quem não tem permissão."""
    page = login(role).get(URL, params={"edit": 1})

    panels = re.findall(r'<fieldset class="wf-panel[^>]*>', page.text)
    assert any("disabled" in panel for panel in panels) == (role in READERS)


@pytest.mark.parametrize("role", READERS)
def test_reader_cannot_save_or_delete_even_by_posting(login, db, role: str) -> None:
    """A permissão é conferida no servidor."""
    before = deepcopy((db.events, db.team))
    client = login(role)

    assert client.post(URL, data=form(name="Invasão")).status_code == 403
    assert client.post(f"{URL}/excluir").status_code == 403
    assert (db.events, db.team) == before


def test_coordinating_other_event_does_not_allow_editing_this_one(login, db) -> None:
    """Coordenar outro evento só permite consultar este."""
    before = deepcopy((db.events, db.team))
    client = login("coordinator", team={6: True})

    page = client.get(URL)
    assert page.status_code == 200 and "Somente leitura</span>" in page.text
    assert client.post(URL, data=form(name="Invasão")).status_code == 403
    assert (db.events, db.team) == before


def test_missing_event_is_not_found(login) -> None:
    """Consulta, edição e exclusão de evento inexistente devolvem 404."""
    client = login("admin")
    assert client.get("/consulta/evento/6").status_code == 404
    assert client.post("/consulta/evento/6", data=form()).status_code == 404
    assert client.post("/consulta/evento/6/excluir").status_code == 404


def test_anonymous_can_neither_view_nor_save(login, db) -> None:
    """Sem identidade, nada é exibido ou gravado."""
    before = deepcopy((db.events, db.team))
    client = login("admin")
    del client.headers["X-User-Email"]

    assert client.get("/consulta/evento").status_code == 401
    assert client.get(URL).status_code == 401
    assert client.post(URL, data=form()).status_code == 401
    assert client.post(f"{URL}/excluir").status_code == 401
    assert (db.events, db.team) == before


@pytest.mark.parametrize("path", ["0", "-1", "2147483648", "abc"])
def test_invalid_identifier_is_rejected(login, path: str) -> None:
    """Identificadores fora do intervalo não chegam ao banco."""
    assert login("admin").get(f"/consulta/evento/{path}").status_code == 422


@pytest.mark.parametrize("role", EDITORS)
def test_saving_without_changes_skips_external_services(
    login, db, external, role: str
) -> None:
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
    assert 'id="aviso"' not in client.get(URL).text
    assert db.events[5]["NO_EVENTO"] == "Novo nome"
    assert db.events[5]["TX_OBSERVACAO"] == "Obs"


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


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"latitude": "", "longitude": ""}, "Informe a latitude e a longitude."),
        ({"end_date": ""}, "Informe as datas de início e de fim."),
        ({"responsible_fiscal_id": ""}, "Selecione o fiscal responsável."),
    ],
)
def test_edit_keeps_required_fields(login, db, changes: dict, message: str) -> None:
    """A edição não esvazia o local, o período nem o responsável."""
    before = deepcopy((db.events, db.team))

    response = login("admin").post(URL, data=form(**changes))

    assert response.status_code == 400
    assert message in response.text
    assert (db.events, db.team) == before


def test_action_cannot_be_removed(login, db) -> None:
    """Todo evento mantém uma ação de inspeção."""
    before = deepcopy(db.events)

    response = login("admin").post(URL, data=form(action_code=""))

    assert response.status_code == 400
    assert "Informe o código da ação de inspeção." in response.text
    assert db.events == before


def test_action_from_other_event_does_not_replace_saved_one(login, db) -> None:
    """A edição não pode trocar a ação por uma que já pertence a outro evento."""
    db.events[6] = {
        **db.events[5],
        "ID_EVENTO": 6,
        "NO_EVENTO": "Carnaval",
        "CO_ACAO_INSPECAO": 999,
    }
    before = deepcopy(db.events)
    receipt = ActionReceipt().issue(999, "ACAO_NOVA", FISCAL_ID)

    response = login("admin").post(
        URL, data=form(action_code="999", action_receipt=receipt)
    )

    assert response.status_code == 400
    assert (
        "Esta ação já está cadastrada no evento &#34;Carnaval&#34; (nº 6)."
        in response.text
    )
    assert db.events == before


def test_kept_action_refuses_new_fiscais(login, db, monkeypatch) -> None:
    """Sem nova consulta da ação, a edição não cria fiscais em TB_FISCAL."""
    insert = Mock()
    monkeypatch.setattr(FiscalHandler, "insert_minimal_fiscal", insert)
    before = deepcopy((db.events, db.team))

    response = login("admin").post(URL, data=form(new_fiscal_names=["Fiscal Novo"]))

    assert response.status_code == 400
    assert "Verifique a ação novamente para incluir fiscais" in response.text
    assert (db.events, db.team) == before
    insert.assert_not_called()


def test_changed_action_requires_receipt(login, db) -> None:
    """O comprovante da ação gravada não serve para outra."""
    client = login("admin")
    saved = re.search(
        r'name="action_receipt" type="hidden"\s+value="([^"]+)"', client.get(URL).text
    )
    before = deepcopy(db.events)

    for receipt in ("", saved[1]):
        response = client.post(
            URL, data=form(action_code="999", action_receipt=receipt)
        )
        assert response.status_code == 400
        assert "O código não corresponde à ação consultada." in response.text
    assert db.events == before

    new_receipt = ActionReceipt().issue(999, "ACAO_NOVA", FISCAL_ID)
    assert (
        client.post(
            URL, data=form(action_code="999", action_receipt=new_receipt)
        ).status_code
        == 200
    )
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
    assert not any(
        "disabled" in p
        for p in re.findall(r'<fieldset class="wf-panel[^>]*>', page.text)
    )
    assert db.events == before


@pytest.mark.parametrize(
    ("error", "status", "message"),
    [
        (OperationalError("detalhe interno"), 503, "Não foi possível gravar o evento"),
        (
            ForeignKeyViolation(
                info={DiagnosticField.CONSTRAINT_NAME: b"FK_TB_EVENTO_FISCAL_TB_FISCAL"}
            ),
            400,
            "Um dos fiscais da equipe não está mais disponível.",
        ),
    ],
)
def test_team_failure_rolls_back_event(
    login,
    db,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: int,
    message: str,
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


def test_coordinator_who_leaves_coordination_stays_on_event(login, db) -> None:
    """Quem deixa de coordenar volta ao evento, agora em modo leitura."""
    client = login("coordinator")

    response = client.post(
        URL, data=form(responsible_fiscal_id="8"), follow_redirects=False
    )

    assert (response.status_code, response.headers["location"]) == (303, "5")


@pytest.mark.parametrize("role", ELEVATED)
def test_elevated_mode_deactivates_event(login, db, role: str) -> None:
    """A exclusão grava IC_ATIVO = 0, mantém a equipe e deixa o evento só para leitura."""
    client = login(role)
    client.post("/contexto", data={"event_id": 5})
    team = deepcopy(db.team)

    response = client.post(f"{URL}/excluir", follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (
        303,
        "../../evento?all=1",
    )
    assert db.events[5]["IC_ATIVO"] == 0 and db.team == team
    listing = client.get("/consulta/evento?all=1").text
    assert (
        "Evento excluído" in listing and "São João &lt;b&gt; foi excluído." in listing
    )
    # Deixa de ser evento de trabalho, mas continua na seção dos desativados.
    assert 'value="5" selected' not in listing
    assert 'href="http://testserver/consulta/evento/5"' in listing

    page = client.get(URL).text
    assert ">Desativado</span>" in page
    assert "consulta-editar" not in page and "consulta-excluir" not in page
    # Nem a edição pedida pela URL nem um POST forjado alteram o evento.
    assert "consulta-modo" not in client.get(f"{URL}?edit=1").text
    assert client.post(URL, data=form()).status_code == 409
    assert client.post(f"{URL}/excluir").status_code == 409


def test_coordinator_cannot_delete_event(login, db) -> None:
    """Só os modos Administrador e Desenvolvedor excluem, nem o coordenador."""
    before = deepcopy((db.events, db.team))

    assert login("coordinator").post(f"{URL}/excluir").status_code == 403
    assert (db.events, db.team) == before


@pytest.mark.parametrize("role", ELEVATED)
def test_elevated_mode_reactivates_event(login, db, role: str) -> None:
    """Admin e Dev reativam um evento desativado, que volta a ser editável."""
    db.events[5]["IC_ATIVO"] = 0
    client = login(role)
    page = client.get(URL).text
    assert "consulta-reativar" in page and 'id="reativar-evento"' in page

    response = client.post(f"{URL}/reativar", follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (303, "../5")
    assert db.events[5]["IC_ATIVO"] == 1
    page = client.get(URL).text
    assert "Evento reativado" in page and "consulta-reativar" not in page
    assert "consulta-editar" in page
    assert client.post(f"{URL}/reativar").status_code == 409


def test_reactivation_refused_when_action_is_taken(login, db) -> None:
    """Outro evento ativo com a mesma ação impede a reativação."""
    db.events[5]["IC_ATIVO"] = 0
    db.events[6] = {**db.events[5], "ID_EVENTO": 6, "NO_EVENTO": "Novo", "IC_ATIVO": 1}

    response = login("admin").post(f"{URL}/reativar")

    assert db.events[5]["IC_ATIVO"] == 0
    assert "O evento não foi reativado" in response.text
    assert "Novo" in response.text and "(nº 6)" in response.text


def test_coordinator_cannot_reactivate_event(login, db) -> None:
    """Fora dos modos Administrador e Desenvolvedor não há reativação."""
    db.events[5]["IC_ATIVO"] = 0
    client = login("coordinator")

    assert "consulta-reativar" not in client.get(URL).text
    assert client.post(f"{URL}/reativar").status_code == 403
    assert db.events[5]["IC_ATIVO"] == 0


def test_deactivated_event_frees_its_action(db) -> None:
    """A ação de um evento excluído pode ser usada em um novo cadastro."""
    assert EventRegistration().find_registered_action(248368) is not None
    db.events[5]["IC_ATIVO"] = 0
    assert EventRegistration().find_registered_action(248368) is None


def test_event_list_and_active_event(login, db) -> None:
    """Lista os eventos acessíveis ou abre o selecionado no cabeçalho."""
    db.events[6] = {
        **db.events[5],
        "ID_EVENTO": 6,
        "NO_EVENTO": "Sem dados",
        "DT_INICIO": None,
        "DT_FIM": None,
        "CO_MUNICIPIO_IBGE": None,
    }
    db.events[7] = {**db.events[5], "ID_EVENTO": 7, "NO_EVENTO": "De outra equipe"}
    client = login("team", team={5: False, 6: False})

    listing = client.get("/consulta/evento")
    assert 'href="http://testserver/consulta/evento/5"' in listing.text
    for snippet in (
        "São João &lt;b&gt;",
        "Natal (RN)",
        "01/06/2026 a 30/06/2026",
        "Sem dados",
        "Local não informado",
        "Período não informado",
    ):
        assert snippet in listing.text
    assert "De outra equipe" in listing.text

    client.post("/contexto", data={"event_id": 5})
    response = client.get("/consulta/evento", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "evento/5")
    assert "Sem dados" in client.get("/consulta/evento", params={"all": 1}).text


def test_empty_list(login, db) -> None:
    """Informa quando não há eventos cadastrados."""
    db.events.clear()
    assert "Nenhum evento cadastrado." in login("outsider").get("/consulta/evento").text


def test_support_urls_are_relative_to_page(login) -> None:
    """Os endereços funcionam quando o proxy remove o prefixo público."""
    page = login("admin").get(URL).text

    assert 'data-consulta-url="../../eventos/municipio"' in page
    assert 'data-acao-url="../../eventos/acao-fiscalizacao"' in page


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


def event_on(start: date | None, end: date | None) -> Event:
    """Evento ativo com as datas informadas e os demais campos vazios."""
    return Event(1, "Evento", start, end, None, None, None, is_active=True)


@pytest.mark.parametrize(
    ("today", "status"),
    [
        (date(2026, 5, 31), "previsto"),
        (date(2026, 6, 1), "andamento"),
        (date(2026, 6, 30), "andamento"),
        (date(2026, 7, 1), "encerrado"),
    ],
)
def test_status_includes_first_and_last_day(today: date, status: str) -> None:
    """O evento está em andamento nos dias de início e de fim."""
    assert event_on(date(2026, 6, 1), date(2026, 6, 30)).status_on(today) == status


@pytest.mark.parametrize(
    ("start", "end", "period", "status"),
    [
        (None, None, "Período não informado", ""),
        (date(2026, 6, 1), date(2026, 6, 1), "01/06/2026", "andamento"),
        (date(2026, 6, 1), None, "01/06/2026", ""),
    ],
)
def test_incomplete_period(start, end, period: str, status: str) -> None:
    """Datas ausentes ou iguais não geram intervalos estranhos."""
    event = event_on(start, end)
    assert event.period == period
    assert event.status_on(date(2026, 6, 1)) == status


def test_event_list_failure(login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Falha do banco na lista não expõe detalhes."""
    client = login("admin")
    monkeypatch.setattr(
        EventHandler,
        "list_summaries",
        Mock(side_effect=OperationalError("detalhe interno")),
    )

    response = client.get("/consulta/evento")

    assert response.status_code == 503
    assert "detalhe interno" not in response.text


def test_record_page_asks_for_work_event(login) -> None:
    """Incidente, emissão e teste pedem o evento e voltam à página após a escolha."""
    client = login("team")

    page = client.get("/cadastro/incidente").text
    assert "Em qual evento você vai registrar?" in page
    assert '<option value="5">Evento &lt;5&gt;</option>' in page
    assert "ainda está em preparação" not in page

    response = client.post(
        "/contexto",
        data={"event_id": 5, "next_route": "registration_issue"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "http://testserver/cadastro/incidente"
    page = client.get("/cadastro/incidente").text
    assert "Registrando no evento <strong>Evento &lt;5&gt;</strong>" in page
    assert "ainda está em preparação" in page


def test_outsider_cannot_choose_work_event(login) -> None:
    """Quem não integra a equipe consulta o evento, mas não registra nele."""
    client = login("outsider")

    assert (
        "você não integra a equipe de nenhum" in client.get("/cadastro/incidente").text
    )
    assert client.post("/contexto", data={"event_id": 5}).status_code == 403


@pytest.mark.parametrize(
    "next_route", ["", "select_context", "delete_event", "//exemplo.test"]
)
def test_context_returns_home_for_unsupported_route(login, next_route: str) -> None:
    """Só páginas GET sem parâmetros são aceitas como retorno."""
    response = login("team").post(
        "/contexto",
        data={"event_id": 5, "next_route": next_route},
        follow_redirects=False,
    )
    assert response.headers["location"] == "http://testserver/"


def test_new_event_form_locks_selector(login) -> None:
    """No cadastro de evento, o seletor do cabeçalho fica travado em Novo evento."""
    client = login("admin")
    page = client.get("/eventos/novo").text
    assert re.search(
        r'<select id="evento" name="event_id" class="form-control" disabled>\s*'
        r'<option value="">Novo evento</option>\s*</select>',
        page,
    )
    assert "Criar Evento" not in page


def test_work_event_blocks_new_event(login) -> None:
    """Com evento de trabalho, a opção Evento fica desabilitada e o formulário fecha."""
    client = login("admin")
    client.post("/contexto", data={"event_id": 5})

    menu = client.get("/cadastro").text
    assert (
        '<span class="modulo-opcao modulo-opcao-bloqueada" aria-disabled="true"' in menu
    )
    assert 'href="http://testserver/cadastro/evento"' not in menu
    for path in ("/cadastro/evento", "/eventos/novo", "/cadastro/grupo-de-eventos"):
        page = client.get(path).text
        assert "Limpar seleção e continuar" in page
        assert "O que você quer cadastrar?" not in page
        assert 'id="name-event"' not in page and 'id="nome-grupo"' not in page

    response = client.post(
        "/contexto",
        data={"event_id": "", "next_route": "registration_event"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "http://testserver/cadastro/evento"
    assert "O que você quer cadastrar?" in client.get("/cadastro/evento").text


def test_query_home_opens_work_event(login) -> None:
    """A consulta abre direto o evento de trabalho; sem ele, mostra o menu."""
    client = login("team")
    assert client.get("/consulta", follow_redirects=False).status_code == 200

    client.post("/contexto", data={"event_id": 5})
    response = client.get("/consulta", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (
        303,
        "consulta/evento/5",
    )
    assert client.get("/consulta/incidente", follow_redirects=False).status_code == 200


@pytest.mark.parametrize(
    ("event_id", "location"),
    [
        ("6", "http://testserver/consulta/evento/6"),
        ("", "http://testserver/consulta/evento"),
    ],
)
def test_switching_event_in_query_stays_in_query(
    login, db, event_id: str, location: str
) -> None:
    """Trocar o evento na consulta abre o novo evento; limpar volta à lista."""
    db.events[6] = {**db.events[5], "ID_EVENTO": 6, "NO_EVENTO": "Outro"}
    client = login("team", team={5: False, 6: False})

    response = client.post(
        "/contexto",
        data={"event_id": event_id, "next_route": "query_event_detail"},
        follow_redirects=False,
    )

    assert response.headers["location"] == location


def test_edit_actions_match_registration(login) -> None:
    """Na edição, Cancelar e Salvar são os botões do cadastro, no fim do formulário."""
    page = login("coordinator").get(URL, params={"edit": 1}).text

    assert (
        '<a class="btn btn-secondary" href="http://testserver/consulta/evento/5">'
        "Cancelar</a>" in page
    )
    assert '<button type="submit" class="btn btn-primary">Salvar alterações' in page
    assert "consulta-salvar" not in page and "consulta-cancelar" not in page
    assert "consulta-editar" not in page and "consulta-excluir" not in page

    page = login("admin").get(URL).text
    assert 'data-dica="Editar evento"' in page and 'data-dica="Excluir evento"' in page
    assert "consulta-salvar" not in page


@pytest.fixture
def three_events(db) -> None:
    """Acrescenta ao evento 5 (RN, junho de 2026) um em PE e um sem local nem datas."""
    db.events[6] = {
        **db.events[5],
        "ID_EVENTO": 6,
        "NO_EVENTO": "Carnaval",
        "CO_MUNICIPIO_IBGE": 1,
        "DT_INICIO": date(2027, 2, 6),
        "DT_FIM": None,
        "ID_FISCAL_RESPONSAVEL": None,
    }
    db.events[7] = {
        **db.events[5],
        "ID_EVENTO": 7,
        "NO_EVENTO": "Sem dados",
        "CO_MUNICIPIO_IBGE": None,
        "DT_INICIO": None,
        "DT_FIM": None,
    }


def count(page: str) -> str:
    """Texto visível do selo de contagem ao lado do título da lista."""
    found = re.search(r'class="consulta-contagem" role="status">\s*([^<]*?)\s*<', page)
    return found.group(1) if found else ""


def listed(page: str) -> list[str]:
    """Nomes dos eventos nos cartões da lista."""
    return re.findall(r"<strong>(.*?)</strong>", page)


def test_card_shows_coordinator(login, three_events) -> None:
    """O cartão mostra o fiscal responsável, ou avisa quando não há."""
    page = login("outsider").get("/consulta/evento").text

    assert "Fiscal 7" in page and "Coordenador não informado" in page
    assert re.findall(r'<option value="([A-Z]{2})"', page) == ["PE", "RN"]
    assert count(page) == "3"
    assert '<summary class="consulta-icone consulta-pesquisar"' in page
    assert "consulta-limpar" not in page and "consulta-filtros-ativos" not in page


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"state": "RN"}, ["São João &lt;b&gt;"]),
        ({"state": "pe"}, ["Carnaval"]),
        ({"start_date": "2026-06-30"}, ["Carnaval", "São João &lt;b&gt;"]),
        ({"end_date": "2026-06-01"}, ["São João &lt;b&gt;"]),
        ({"start_date": "2027-02-06", "end_date": "2027-02-06"}, ["Carnaval"]),
        ({"start_date": "2026-07-01", "end_date": "2027-01-31"}, []),
        ({"state": "RN", "start_date": "2027-01-01"}, []),
        # O nome ignora maiúsculas e acentos.
        ({"name": "sao jo"}, ["São João &lt;b&gt;"]),
        ({"name": "CARN"}, ["Carnaval"]),
    ],
)
def test_list_filters(login, three_events, params: dict, expected: list[str]) -> None:
    """Filtra por nome, UF e sobreposição de período; sem datas, o evento sai."""
    page = login("outsider").get("/consulta/evento", params=params).text

    # A ordem por nome é do banco; a simulação em memória não a aplica.
    assert sorted(listed(page)) == sorted(expected)
    assert count(page) == f"{len(expected)} de 3"
    if not expected:
        assert "Nenhum evento encontrado com esses filtros." in page


def test_invalid_filter_dates(login, three_events) -> None:
    """Data inválida é ignorada e período invertido é avisado."""
    client = login("outsider")

    page = client.get("/consulta/evento", params={"start_date": "31/12/2026"}).text
    assert "Informe as datas no formato dd/mm/aaaa." in page and len(listed(page)) == 3
    page = client.get(
        "/consulta/evento",
        params={"start_date": "2026-12-31", "end_date": "2026-01-01"},
    ).text
    assert "A data inicial do filtro é posterior à final." in page


def test_filters_keep_list_with_work_event(login, three_events) -> None:
    """O formulário de filtros envia all=1 para não abrir o evento de trabalho."""
    client = login("team")
    client.post("/contexto", data={"event_id": 5})

    page = client.get("/consulta/evento", params={"all": 1}).text
    assert '<input type="hidden" name="all" value="1">' in page
    response = client.get("/consulta/evento", params={"all": 1, "state": "PE"})
    assert response.status_code == 200 and listed(response.text) == ["Carnaval"]


def test_applied_filters_become_removable_tags(login, three_events) -> None:
    """Com filtro, a lupa fica destacada, surge o Limpar e cada filtro vira etiqueta."""
    page = (
        login("outsider")
        .get(
            "/consulta/evento",
            params={"all": 1, "state": "RN", "start_date": "2026-06-01"},
        )
        .text
    )

    assert "consulta-pesquisar consulta-icone-ativo" in page
    assert (
        'class="consulta-icone consulta-limpar" '
        'href="http://testserver/consulta/evento?all=1"' in page
    )
    tags = re.findall(r'<li>\s*([^<]+?)\s*<a href="([^"]+)"', page)
    assert tags == [
        (
            "Estado: RN",
            "http://testserver/consulta/evento?all=1&amp;start_date=2026-06-01",
        ),
        (
            "A partir de 01/06/2026",
            "http://testserver/consulta/evento?all=1&amp;state=RN",
        ),
    ]


def test_filter_error_opens_search_panel(login, three_events) -> None:
    """O aviso de filtro inválido aparece com o painel de pesquisa aberto."""
    page = (
        login("outsider")
        .get(
            "/consulta/evento",
            params={"start_date": "2026-12-31", "end_date": "2026-01-01"},
        )
        .text
    )

    assert '<details class="consulta-busca" data-fecha-fora open>' in page


def test_summary_separates_deactivated_events(db) -> None:
    """Os excluídos também são lidos, marcados como inativos."""
    db.events[5]["IC_ATIVO"] = 0

    with closing(EventHandler()) as handler:
        events = [Event.from_row(row) for row in handler.list_summaries()]

    assert [(event.id, event.is_active) for event in events] == [(5, False)]


def test_event_filters_by_situation() -> None:
    """A situação separa ativos de desativados; valor desconhecido não filtra."""
    events = [
        Event(5, "São João", None, None, "Natal (RN)", "RN", None, is_active=True),
        Event(6, "Carnaval", None, None, "Recife (PE)", "PE", None, is_active=False),
    ]
    fields = {"name": "", "state": "", "start_date": "", "end_date": ""}

    only_inactive, _ = EventFilters.parse(**fields, active="0")
    assert [event.name for event in only_inactive.apply(events)] == ["Carnaval"]
    only_active, _ = EventFilters.parse(**fields, active="1")
    assert [event.name for event in only_active.apply(events)] == ["São João"]
    both, _ = EventFilters.parse(**fields, active="x")
    assert both.apply(events) == events and not both.is_applied


def test_name_and_situation_become_tags(login, three_events) -> None:
    """Nome e situação também viram etiquetas removíveis."""
    page = (
        login("outsider")
        .get("/consulta/evento", params={"all": 1, "name": "São", "active": "0"})
        .text
    )

    tags = re.findall(r'<li>\s*([^<]+?)\s*<a href="([^"]+)"', page)
    assert tags == [
        ("Nome: São", "http://testserver/consulta/evento?all=1&amp;active=0"),
        (
            "Só desativados",
            "http://testserver/consulta/evento?all=1&amp;name=S%C3%A3o",
        ),
    ]
    assert '<option value="0" selected>Só desativados</option>' in page


def test_deactivated_events_have_own_section(login, three_events, db) -> None:
    """Os desativados aparecem numa seção à parte, com link e com o mesmo filtro."""
    db.events[6]["IC_ATIVO"] = 0
    client = login("outsider")

    page = client.get("/consulta/evento").text
    assert "Eventos desativados" in page
    assert 'href="http://testserver/consulta/evento/6"' in page
    assert re.findall(r'class="consulta-contagem" role="status">\s*(\d+)', page) == [
        "2",
        "1",
    ]

    filtered = client.get("/consulta/evento", params={"state": "RN"}).text
    counts = re.findall(
        r'class="consulta-contagem" role="status">\s*([^<]*?)\s*<', filtered
    )
    assert counts == ["1 de 2", "0 de 1"] and "Carnaval" not in filtered

    db.events[6]["IC_ATIVO"] = 1
    assert "Eventos desativados" not in client.get("/consulta/evento").text
