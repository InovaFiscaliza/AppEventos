"""Testes de acesso: quem não pode é recusado antes de qualquer gravação.

Cada rota que altera dados, ou abre um formulário de alteração, é chamada
por todos os perfis sem permissão. O banco fica bloqueado: uma rota que
tentasse gravar falharia o teste em vez de devolver a recusa. O que quem
tem permissão consegue fazer é testado no arquivo de cada funcionalidade.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from psycopg import Connection

from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventGroup
from src.modules.tagging.label_batch_handler import LabelBatchHandler

# Rotas exclusivas do modo elevado (Administrador e Desenvolvedor).
ELEVATED_ONLY = [
    ("GET", "/cadastro/evento"),
    ("GET", "/eventos/novo"),
    ("POST", "/eventos/novo"),
    ("GET", "/cadastro/grupo-de-eventos"),
    ("POST", "/cadastro/grupo-de-eventos"),
    ("POST", "/consulta/evento/5/excluir"),
    ("POST", "/consulta/evento/5/reativar"),
    ("POST", "/consulta/evento/5/lotes"),
    ("POST", "/consulta/evento/5/lotes/excluir"),
    ("POST", "/consulta/evento/5/lotes/1/ligar"),
    ("POST", "/consulta/evento/5/lotes/1/excluir"),
    ("GET", "/consulta/evento/5/lotes/1/arte"),
    ("POST", "/consulta/evento/5/lotes/1/arte"),
    ("POST", "/consulta/grupo-de-eventos/3"),
    ("POST", "/consulta/grupo-de-eventos/3/lotes/excluir"),
    ("POST", "/consulta/grupo-de-eventos/3/lotes/1/excluir"),
    ("GET", "/consulta/grupo-de-eventos/3/lotes/1/arte"),
    ("POST", "/consulta/grupo-de-eventos/3/lotes/1/arte"),
    ("GET", "/fiscais"),
    ("POST", "/fiscais/9/perfis"),
]
# Rotas também liberadas ao coordenador do evento 5.
EDITORS_ONLY = [("POST", "/consulta/evento/5")]
# Rotas que gravam no evento escolhido: exigem um, e a equipe dele.
WORK_EVENT_ONLY = [
    ("POST", "/cadastro/teste-e-etiquetagem"),
    ("POST", "/consulta/teste-e-etiquetagem/7"),
    ("POST", "/cadastro/emissao-suspeita"),
    ("POST", "/consulta/emissao-suspeita/7"),
    ("POST", "/cadastro/incidente"),
    ("POST", "/consulta/incidente/7"),
    ("POST", "/cadastro/ute"),
    ("POST", "/cadastro/ute/leitura"),
    ("POST", "/consulta/ute/9"),
    ("POST", "/consulta/ute/9/excluir"),
    ("POST", "/tickets/novo"),
    ("POST", "/tickets/1"),
    ("POST", "/tickets/1/relatar"),
    ("POST", "/tickets/1/concluir"),
    ("POST", "/tickets/1/encerrar"),
    ("POST", "/tickets/1/devolver"),
]
# Rotas de leitura, abertas a qualquer usuário identificado.
READ_ONLY = [
    ("GET", "/consulta/evento/5"),
    ("GET", "/consulta/grupo-de-eventos/3"),
]
# Fiscais sem modo elevado: equipe de cada evento ({evento: coordena}).
FISCAIS = {
    "outsider": {},
    "team": {5: False},
    "coordinator": {5: True},
    "other_coordinator": {6: True},
}
# O coordenador do evento 5 pode editá-lo.
REFUSED_TO_FISCAIS = [
    (persona, method, path)
    for method, path in ELEVATED_ONLY + EDITORS_ONLY
    for persona in FISCAIS
    if not ((method, path) in EDITORS_ONLY and persona == "coordinator")
]


@pytest.fixture(autouse=True)
def event(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Lê o evento 5 e o grupo 3 sem banco, que fica bloqueado para o resto."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("A rota recusada não deve acessar o banco.")

    event = {
        "ID_EVENTO": 5,
        "NO_EVENTO": "Copa",
        "DT_INICIO": date(2027, 6, 1),
        "DT_FIM": date(2027, 6, 30),
        "ID_GRUPO_EVENTO": 3,
        "IC_ATIVO": 1,
    }
    monkeypatch.setattr(Connection, "connect", refuse)
    monkeypatch.setattr(EventHandler, "get_event", lambda *_: event)
    monkeypatch.setattr(
        EventHandler, "get_event_group", lambda *_: EventGroup(3, "Copa")
    )
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: [])
    return event


def fiscal(sign_in, persona: str) -> TestClient:
    """Cliente de um fiscal no modo Fiscal, com a equipe da persona."""
    return sign_in("fiscal", FISCAIS[persona])


def request(client: TestClient, event: dict, method: str, path: str):
    """Chama a rota; a reativação só existe para o evento desativado."""
    event["IC_ATIVO"] = 0 if path.endswith("/reativar") else 1
    return client.request(method, path)


@pytest.mark.parametrize(("persona", "method", "path"), REFUSED_TO_FISCAIS)
def test_fiscal_is_refused(
    sign_in, event: dict, persona: str, method: str, path: str
) -> None:
    """Fora do modo elevado, só o coordenador do evento o edita."""
    response = request(fiscal(sign_in, persona), event, method, path)

    assert response.status_code == 403


@pytest.mark.parametrize("persona", FISCAIS)
@pytest.mark.parametrize(("method", "path"), WORK_EVENT_ONLY)
def test_record_needs_work_event(
    sign_in, event: dict, persona: str, method: str, path: str
) -> None:
    """Sem evento de trabalho, nem quem é da equipe grava um registro."""
    response = request(fiscal(sign_in, persona), event, method, path)

    assert response.status_code == 403


@pytest.mark.parametrize("persona", ["outsider", "other_coordinator"])
@pytest.mark.parametrize(
    ("method", "path"), [*WORK_EVENT_ONLY, ("GET", "/tickets/novo")]
)
def test_choosing_event_does_not_allow_recording(
    sign_in, event: dict, persona: str, method: str, path: str
) -> None:
    """Quem não é da equipe escolhe o evento para consultar, mas não grava nele."""
    client = sign_in("fiscal", FISCAIS[persona], [event])
    chosen = client.post("/contexto", data={"event_id": 5}, follow_redirects=False)
    assert chosen.status_code == 303

    assert request(client, event, method, path).status_code == 403


@pytest.mark.parametrize("action", ["encerrar", "devolver"])
def test_only_coordinator_judges_ticket(sign_in, event: dict, action: str) -> None:
    """Quem é da equipe trata o ticket, mas não o encerra nem o devolve."""
    client = sign_in("fiscal", {5: False}, [event])
    client.post("/contexto", data={"event_id": 5}, follow_redirects=False)

    response = client.post(f"/tickets/1/{action}", data={"content": "Motivo"})

    assert response.status_code == 403


@pytest.mark.parametrize(
    ("path", "data"),
    [("/cadastro/ute", {"scope": "grupo"}), ("/consulta/ute/9/excluir", {})],
    ids=["group_ute", "delete_ute"],
)
def test_only_coordinator_decides_on_ute(
    sign_in, event: dict, path: str, data: dict
) -> None:
    """A equipe cadastra UTE do evento, mas não a do grupo, e não exclui nenhuma."""
    client = sign_in("fiscal", {5: False}, [event])
    client.post("/contexto", data={"event_id": 5}, follow_redirects=False)

    assert client.post(path, data=data).status_code == 403


@pytest.mark.parametrize(("method", "path"), ELEVATED_ONLY + EDITORS_ONLY + READ_ONLY)
def test_anonymous_is_refused(sign_in, event: dict, method: str, path: str) -> None:
    """Sem identidade, nenhuma página é exibida e nada é gravado."""
    client = sign_in("admin")
    del client.headers["X-User-Email"]

    response = request(client, event, method, path)

    assert response.status_code == 401
    assert "Sua identidade não foi reconhecida." in response.text


def test_refusal_explains_the_reason(sign_in) -> None:
    """A recusa diz quem pode cadastrar eventos."""
    page = fiscal(sign_in, "coordinator").get("/eventos/novo").text

    assert "Só administradores e desenvolvedores" in page
