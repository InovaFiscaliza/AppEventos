"""Testes dos formulários no navegador: o que o JavaScript envia chega à regra.

Cada teste preenche um formulário como o usuário, pelos rótulos e ids, e confere
o objeto que a regra entrega ao handler. Assim, os nomes dos campos (``name``
do HTML, JavaScript e ``FormData``) podem mudar sem que estes testes mudem.
O servidor é o da aplicação, num Uvicorn local, com os handlers substituídos.
"""

import re
import threading
import time
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest
import uvicorn
from conftest import IDENTITY
from doubles import (
    CARLOS,
    COMMON_LISTS,
    EVENT,
    FISCAL_ID,
    GLOBO,
    MUNICIPALITIES,
    FakeRecords,
    install_lookups,
    stub,
)
from playwright.sync_api import Browser, Page, expect

from src.main import app
from src.modules.common.models import EmittedFrequency, Entity, Responsible
from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.emissions.models import EmissionFiscal
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import EventGroup
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.issues.models import IssueFiscal
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch, TaggingFiscal, TaggingLabel
from src.modules.utes.models import UteFrequency
from src.modules.utes.ute_handler import UteHandler
from src.utils.efiscaliza_api import InspectionAction
from src.web.events import router as events_router
from src.web.layout.work_event import home_events

RIO = {"code": 3304557, "name": "Rio de Janeiro", "state": "RJ"}


@pytest.fixture(scope="module")
def server_url() -> Iterator[str]:
    """Sobe a aplicação num Uvicorn local, numa porta livre, durante o módulo.

    O servidor roda no mesmo processo: os ``monkeypatch`` de cada teste valem
    para as requisições do navegador.
    """
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "O Uvicorn não subiu."
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


@pytest.fixture
def page(browser: Browser, server_url: str) -> Iterator[Page]:
    """Aba de um usuário identificado, sem acesso à internet.

    Erros de JavaScript na página reprovam o teste.
    """
    context = browser.new_context(
        base_url=server_url, extra_http_headers=IDENTITY, locale="pt-BR"
    )
    # CDN (Leaflet) e afins ficam de fora: o teste não depende da rede.
    context.route(re.compile(r"^(?!http://127\.0\.0\.1:)"), lambda route: route.abort())
    tab = context.new_page()
    tab.set_default_timeout(5000)
    errors: list = []
    tab.on("pageerror", errors.append)
    yield tab
    context.close()
    assert not errors


def found_entity(entity: dict, in_event: bool, last_event: str | None = None) -> dict:
    """Linha de find_event_entities."""
    return {
        **entity,
        "IN_EVENTO": in_event,
        "QT_RESPONSAVEIS": int(in_event),
        "NO_ULTIMO_EVENTO": last_event,
    }


@pytest.fixture
def team(
    monkeypatch: pytest.MonkeyPatch, sign_in, attachment_dir, records: FakeRecords
) -> FakeRecords:
    """Fiscal 42 na equipe do evento 5, no RJ, onde a Globo já tem registro."""
    install_lookups(monkeypatch)
    stub(
        monkeypatch,
        ResponsibleHandler,
        find_entities=[GLOBO],
        find_event_entities=[found_entity(GLOBO, True)],
        list_event_entities=[{**GLOBO, "QT_RESPONSAVEIS": 1}],
        list_previous_responsibles=[],
    )
    stub(monkeypatch, EventRegistration, identify_municipality=RIO)
    sign_in("fiscal", {5: False}, [EVENT], FISCAL_ID)
    return records


def open_in_event(page: Page, path: str) -> None:
    """Escolhe o evento 5, como o seletor do cabeçalho, e abre a página."""
    page.request.post("/contexto", form={"event_id": "5"}, max_redirects=0)
    page.goto(path)


# --- Página inicial ---


def test_event_is_chosen_by_its_card(
    page: Page, monkeypatch: pytest.MonkeyPatch, sign_in
) -> None:
    """O cartão abre a página do evento, e o Voltar do navegador retorna à escolha."""
    row = {
        "ID_EVENTO": 5,
        "NO_EVENTO": "Carnaval",
        "DT_INICIO": None,
        "DT_FIM": None,
        "MUNICIPIO": "Salvador (BA)",
        "SG_UF": "BA",
        "COORDENADOR": None,
        "IC_ATIVO": 1,
    }
    monkeypatch.setattr("src.web.layout.router.home_events", home_events)
    stub(monkeypatch, EventHandler, list_summaries=[row], list_event_groups=[])
    events = [
        {"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"},
        {"ID_EVENTO": 6, "NO_EVENTO": "Sorteio"},
    ]
    sign_in("fiscal", {}, events)

    page.goto("/")
    page.get_by_role("link", name="Carnaval").click()
    expect(page.get_by_role("heading", name="Carnaval")).to_be_visible()

    page.go_back()
    expect(page.get_by_text("Escolha um evento para começar.")).to_be_visible()
    expect(page.locator("#evento")).to_have_value("5")
    # Outro evento pelo seletor: o Voltar passa pela escolha, sem ficar preso.
    page.locator("#evento").select_option("6")
    expect(page.get_by_role("heading", name="Sorteio")).to_be_visible()
    page.go_back()
    expect(page.get_by_text("Escolha um evento para começar.")).to_be_visible()
    page.go_forward()
    expect(page.locator("#evento")).to_have_value("6")

    page.get_by_role("button", name="Trocar evento").click()
    expect(page.get_by_text("Escolha um evento para começar.")).to_be_visible()


# --- Teste e etiquetagem ---


def test_tagging_form_sends_complete_test(page: Page, team: FakeRecords) -> None:
    """O teste preenchido na tela chega inteiro à gravação.

    Responsáveis, etiquetas e emissões entram pelo JavaScript, em listas
    paralelas que a regra junta de volta.
    """
    open_in_event(page, "/cadastro/teste-e-etiquetagem")

    page.fill("#teste-local", "Cabine 01")
    # O nome buscado sem resultado já vem preenchido no cadastro da entidade nova.
    page.fill("#entidade-busca", "Rádio Teste Ltda")
    page.get_by_role("button", name="Cadastrar nova entidade").click()
    expect(page.locator("#entidade-nome")).to_have_value("Rádio Teste Ltda")
    # O perfil padrão já vem marcado.
    expect(page.get_by_label("Pessoa Jurídica")).to_be_checked()
    page.fill("#entidade-documento", "11.222.333/0001-81")

    page.get_by_role("button", name="Cadastrar pessoa nova").click()
    page.fill("#responsavel-nome", "João da Silva")
    page.fill("#responsavel-documento", "529.982.247-25")
    page.fill("#responsavel-email", "joao@example.test")
    page.click("#responsavel-adicionar")
    expect(page.locator("#responsaveis-lista")).to_contain_text("João da Silva")

    page.select_option("#tipo-equipamento", "RADIO")
    page.fill("#quantidade-equipamento", "2")
    # O campo da UTE só existe para a licença UTE.
    expect(page.locator("#licenca-ute")).to_be_hidden()
    page.locator('input[name="license_code"][value="UTE"]').check()
    page.select_option("#licenca-ute", "9")
    expect(page.locator("#licenca-ute-detalhe")).to_contain_text("Vtx Digital · ")
    page.get_by_label("Sim", exact=True).check()
    page.fill("#homologacao-numero", "01234-20-01234")
    page.get_by_label("Permitido em todos").check()

    # A faixa e a emissão entram erradas e são corrigidas pelo lápis.
    page.fill("#etiqueta-numero", "00002")
    page.fill("#etiqueta-quantidade", "2")
    page.click("#etiqueta-adicionar")
    page.get_by_role("button", name="Editar etiquetas 00002").click()
    page.fill("#etiqueta-numero", "00001")
    page.click("#etiqueta-adicionar")
    expect(page.locator("#etiquetas-lista li")).to_have_count(1)
    expect(page.locator("#etiquetas-lista")).to_contain_text("00001 a 00002")

    page.fill("#emissao-frequencia", "433")
    page.fill("#emissao-largura", "12,5")
    page.select_option("#emissao-tipo-aplicacao", "1")
    page.click("#emissao-adicionar")
    page.get_by_role("button", name="Editar emissão 433 MHz").click()
    # Sem o clique em Salvar alteração, o envio do teste a salva.
    page.fill("#emissao-frequencia", "433.9251234")

    page.fill("#teste-observacao", "Rádio reserva")
    page.get_by_role("button", name="Salvar teste").click()
    expect(page.get_by_text("Teste cadastrado")).to_be_visible()

    test = team.inserted[0]
    assert (test.event_id, test.location, test.fiscais) == (
        5,
        "Cabine 01",
        (TaggingFiscal(FISCAL_ID),),
    )
    assert test.entity == Entity("PJ", "Rádio Teste Ltda", "11222333000181")
    assert test.responsibles == (
        Responsible("João da Silva", "52998224725", email="joao@example.test"),
    )
    assert (
        test.equipment_type_code,
        test.equipment_quantity,
        test.is_equipment_approved,
        test.approval_number,
        test.license_code,
        test.ute_id,
        test.permission_code,
        test.notes,
    ) == ("RADIO", 2, True, "01234-20-01234", "UTE", 9, "TODOS", "Rádio reserva")
    assert test.labels == (TaggingLabel("00001", 1), TaggingLabel("00002", 1))
    assert test.frequencies == (
        EmittedFrequency(Decimal("433.9251234"), Decimal("12.5"), 1),
    )


# --- Emissão suspeita ---


def fill_emission(page: Page) -> None:
    """Preenche os campos obrigatórios da emissão, sem a entidade."""
    page.fill("#emissao-latitude", "-22.912167")
    page.fill("#emissao-longitude", "-43.230182")
    page.locator("#emissao-longitude").press("Tab")
    # O município vem do ponto, pela consulta ao Ibama.
    expect(page.locator("#emissao-municipio")).to_have_value("Rio de Janeiro/RJ")
    page.fill("#emissao-local", "Portão 3")
    page.select_option("#emissao-identificacao", "RUIDO")
    page.select_option("#emissao-interferente", "1")
    page.select_option("#emissao-situacao", "PENDENTE")
    page.fill("#emissao-frequencia", "433.92")
    page.fill("#emissao-largura", "12,5")
    page.select_option("#emissao-tipo-aplicacao", "1")
    page.click("#emissao-adicionar")
    expect(page.locator("#emissoes-contagem")).to_have_text("1 frequência")


def test_emission_form_sends_clandestine_emission(
    page: Page, team: FakeRecords
) -> None:
    """Sem entidade, a emissão vai com o fiscal incluído, o município do ponto e a frequência."""
    open_in_event(page, "/cadastro/emissao-suspeita")

    # Eric já vem incluído; Daniel entra pela busca da equipe.
    page.click("#fiscal-nome")
    page.get_by_role("button", name="Adicionar Daniel").click()
    expect(page.locator("#fiscais-lista")).to_contain_text("Daniel")
    fill_emission(page)
    page.fill("#emissao-descricao", "Portadora sem modulação")
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.get_by_text("Emissão cadastrada")).to_be_visible()

    (saved,) = team.inserted
    assert saved.entity is None and saved.responsibles == ()
    assert saved.fiscais == (EmissionFiscal(7), EmissionFiscal(FISCAL_ID))
    assert (saved.municipality_ibge_code, saved.location) == (3304557, "Portão 3")
    assert (saved.latitude, saved.longitude) == (
        Decimal("-22.912167"),
        Decimal("-43.230182"),
    )
    assert (saved.identification_code, saved.is_interferer, saved.status_code) == (
        "RUIDO",
        True,
        "PENDENTE",
    )
    assert saved.notes == "Portadora sem modulação"
    assert saved.frequencies == (
        EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),
    )


# --- Incidente ---


def test_issue_form_sends_issue(
    page: Page, team: FakeRecords, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O incidente leva o município do ponto, a entidade do evento, a emissão e o anexo."""
    stub(monkeypatch, ResponsibleHandler, list_responsibles=[CARLOS])
    open_in_event(page, "/cadastro/incidente")

    page.get_by_label("Descrição").fill("Bloqueador perto do palco")
    page.get_by_label("Latitude").fill("-22.912167")
    page.get_by_label("Longitude").fill("-43.230182")
    page.get_by_label("Longitude").press("Tab")
    expect(page.locator("#incidente-municipio")).to_have_value("Rio de Janeiro/RJ")
    page.get_by_label("Local/Referência").fill("Portão 3")
    page.click("#fiscal-nome")
    page.get_by_role("button", name="Adicionar Daniel").click()
    page.get_by_label("Tipo de incidente").select_option("BSR")
    page.get_by_label("Situação").select_option("PENDENTE")

    page.get_by_role("button", name="Identificar entidade").click()
    page.get_by_role("button", name="Usar Globo").click()
    expect(page.locator("#responsaveis-lista")).to_contain_text("Carlos")

    page.fill("#emissao-frequencia", "433.92")
    page.fill("#emissao-largura", "12,5")
    page.select_option("#emissao-tipo-aplicacao", "1")
    page.click("#emissao-adicionar")
    expect(page.locator("#emissoes-contagem")).to_have_text("1 frequência")
    page.set_input_files(
        "#anexos-arquivos",
        [{"name": "laudo.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.7 x"}],
    )
    page.get_by_role("button", name="Salvar incidente").click()
    expect(page.get_by_text("Incidente cadastrado")).to_be_visible()

    (issue,) = team.inserted
    assert (issue.type_code, issue.status_code) == ("BSR", "PENDENTE")
    assert (issue.municipality_ibge_code, issue.location) == (3304557, "Portão 3")
    assert issue.fiscais == (IssueFiscal(7), IssueFiscal(FISCAL_ID))
    assert issue.entity.id == 3
    assert [person.id for person in issue.responsibles] == [10]
    assert issue.frequencies == (
        EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),
    )
    assert [item.file_name for item in issue.attachments] == ["laudo.pdf"]


# --- Cadastro de evento ---


@pytest.fixture
def new_event(monkeypatch: pytest.MonkeyPatch, sign_in) -> Mock:
    """Administrador com a ação 248368 no eFiscaliza; devolve a gravação."""
    stub(
        monkeypatch,
        FiscalHandler,
        list_fiscais_for_event=[
            {"ID_FISCAL": 7, "NO_FISCAL": "Fiscal de teste"},
            {"ID_FISCAL": 8, "NO_FISCAL": "Fiscal da equipe"},
        ],
    )
    stub(monkeypatch, EventHandler, list_event_groups=[])
    stub(
        monkeypatch,
        EventRegistration,
        identify_municipality={
            "code": 5300108,
            "name": "Brasília",
            "state": "DF",
        },
        describe_registered_action=lambda self, code, event_id=None: (None, None),
    )
    action = InspectionAction(
        "ACAO_2026_00162",
        ("Fiscal de teste",),
        ("Fiscal da equipe",),
        "Show de Verão",
        date(2027, 2, 6),
    )
    monkeypatch.setattr(
        events_router.efiscaliza_api, "fetch_action", lambda code: action
    )
    insert = Mock(return_value=42)
    stub(monkeypatch, EventHandler, insert_event=insert)
    sign_in("admin", fiscal_id=7)
    return insert


def add_label_range(
    page: Page, permission: str, code: str, first: str, last: str
) -> None:
    """Acrescenta à lista única uma faixa com a permissão escolhida."""
    block = page.locator(".etiquetas-bloco")
    block.get_by_label("Permissão").select_option(label=permission)
    block.get_by_label("Prefixo").fill(code)
    block.get_by_label("Primeira etiqueta").fill(first)
    block.get_by_label("Última etiqueta").fill(last)
    block.get_by_role("button", name="Adicionar faixa").click()
    expect(block.locator("tr[data-faixa]").last).to_contain_text(first)


def test_event_form_sends_event_team_and_label_batches(
    page: Page, new_event: Mock
) -> None:
    """O evento verificado na ação chega à gravação com a equipe e os lotes."""
    page.goto("/eventos/novo")

    page.get_by_label("Código da ação").fill("248368")
    page.get_by_role("button", name="Verificar ação de fiscalização").click()
    expect(page.get_by_label("Ação de fiscalização", exact=True)).to_have_value(
        "ACAO_2026_00162"
    )
    page.get_by_label("Possui teste de etiquetagem?").select_option(label="Sim")
    page.get_by_label("Data de fim").fill("2027-02-10")
    page.get_by_label("Latitude").fill("-15.7939")
    page.get_by_label("Longitude").fill("-47.8828")
    page.get_by_label("Latitude").press("Tab")
    expect(page.get_by_label("Município")).to_have_value(re.compile("Brasília"))
    page.fill("#notes", "Palco principal")

    add_label_range(page, "Permitido neste evento", "RIO", "00001", "00300")
    add_label_range(page, "Proibido", "", "900", "950")
    # O lápis devolve a faixa aos campos: Esc desiste, e o botão salva a alteração.
    page.get_by_role("button", name="Editar faixa RIO00001").click()
    expect(page.get_by_role("button", name="Salvar alteração")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("button", name="Salvar alteração")).to_have_count(0)
    page.get_by_role("button", name="Editar faixa RIO00001").click()
    page.locator("#label-faixa-ultima").fill("00500")
    page.get_by_role("button", name="Salvar alteração").click()

    page.get_by_role("button", name="Salvar evento").click()
    page.locator("#confirmar-cadastro-evento").click()
    expect(page.get_by_text("Evento cadastrado")).to_be_visible()

    event, team, batches, _ = new_event.call_args.args
    assert (
        event.name,
        event.start_date,
        event.end_date,
        event.latitude,
        event.longitude,
        event.municipality_ibge_code,
        event.responsible_fiscal_id,
        event.has_labeling_test,
        event.notes,
        event.inspection_action_code,
        event.inspection_action,
        event.event_group_id,
    ) == (
        "Show de Verão",
        date(2027, 2, 6),
        date(2027, 2, 10),
        Decimal("-15.793900"),
        Decimal("-47.882800"),
        5300108,
        7,
        True,
        "Palco principal",
        248368,
        "ACAO_2026_00162",
        None,
    )
    assert set(team) == {7, 8}
    assert [
        (b.permission_code, b.acronym, b.initial_number, b.final_number)
        for b in batches
    ] == [("UM_LOCAL", "RIO", 1, 500), ("NAO_PERMITIDO", None, 900, 950)]


def test_event_is_saved_without_action_and_receives_it_later(
    page: Page, new_event: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O código é opcional; na edição, a ação só completa o que falta."""
    page.goto("/eventos/novo")
    page.get_by_label("Nome do evento").fill("Preparação")
    page.get_by_label("Data de início").fill("2027-03-01")
    page.get_by_label("Data de fim").fill("2027-03-05")
    page.get_by_label("Latitude").fill("-15.7939")
    page.get_by_label("Longitude").fill("-47.8828")
    page.get_by_label("Latitude").press("Tab")
    expect(page.get_by_label("Município")).to_have_value(re.compile("Brasília"))
    page.get_by_label("Fiscal responsável").select_option(label="Fiscal de teste")
    page.get_by_role("button", name="Salvar evento").click()
    expect(page.locator("#resumo-acao-evento")).to_have_text("Não informado")
    page.locator("#confirmar-cadastro-evento").click()
    expect(page.get_by_text("Evento cadastrado")).to_be_visible()

    event = new_event.call_args.args[0]
    assert (event.inspection_action_code, event.inspection_action) == (None, None)

    update = Mock(return_value=True)
    row = {**event.columns(), "ID_EVENTO": 5, "IC_ATIVO": 1, "EQUIPE": [7]}
    stub(
        monkeypatch,
        EventHandler,
        get_event={**row, "MUNICIPIO": "Brasília (DF)"},
        update_event=update,
    )
    stub(monkeypatch, LabelBatchHandler, list_batches=[], list_waiting_batches=[])
    page.goto("/consulta/evento/5?edit=1")
    page.get_by_label("Código da ação").fill("248368")
    page.get_by_role("button", name="Verificar ação de fiscalização").click()
    expect(page.get_by_label("Ação de fiscalização", exact=True)).to_have_value(
        "ACAO_2026_00162"
    )
    page.get_by_role("button", name="Salvar alterações").click()
    page.locator("#confirmar-cadastro-evento").click()
    page.wait_for_url(re.compile(r"/consulta/evento/5$"))

    saved, team = update.call_args.args[:2]
    assert (saved.inspection_action_code, saved.inspection_action) == (
        248368,
        "ACAO_2026_00162",
    )
    # O que já estava preenchido fica; a equipe da ação se soma à do evento.
    assert (saved.name, saved.start_date) == ("Preparação", date(2027, 3, 1))
    assert set(team) == {7, 8}


def test_event_of_a_group_uses_its_waiting_labels(
    page: Page, new_event: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O grupo decide se há teste e oferece as etiquetas dele ainda sem evento."""
    stub(
        monkeypatch,
        EventHandler,
        list_event_groups=[EventGroup(3, "Copa", True), EventGroup(4, "Feira", False)],
    )
    stub(
        monkeypatch,
        LabelBatchHandler,
        list_waiting_batches=[
            LabelBatch(3, None, "UM_LOCAL", 1, 2000, "RIO", id=8),
            LabelBatch(3, None, "UM_LOCAL", 1501, 3000, "SAL", id=9),
        ],
    )
    page.goto("/eventos/novo")
    test = page.get_by_label("Possui teste de etiquetagem?")
    block = page.locator(".etiquetas-bloco")
    expect(block).to_be_hidden()
    test.select_option(label="Sim")
    add_label_range(page, "Proibido", "", "900", "950")
    page.get_by_label("Possui grupo de eventos?").select_option(label="Sim")

    # Sem teste no grupo, a resposta fica travada em Não, e volta com outro grupo.
    page.locator("#event_group_id").select_option(label="Feira")
    expect(test).to_have_value("0")
    expect(page.locator("#aviso-teste-grupo")).to_be_visible()
    expect(block).to_be_hidden()
    page.locator("#event_group_id").select_option(label="Copa")
    expect(test).to_have_value("1")
    expect(page.locator("#aviso-teste-grupo")).to_be_hidden()

    # As proibidas são do grupo; a sede marcada recusa números repetidos.
    expect(block.locator("tr[data-faixa]")).to_be_hidden()
    block.get_by_label("RIO 00001 a 02000").check()
    block.get_by_label("SAL 01501 a 03000").click()
    expect(block.get_by_label("SAL 01501 a 03000")).not_to_be_checked()
    expect(page.locator("#etiquetas-grupo-erro")).to_contain_text("repete números")
    block.get_by_label("Prefixo").fill("SAL")
    block.get_by_label("Primeira etiqueta").fill("2500")
    block.get_by_role("button", name="Adicionar faixa").click()
    expect(block.locator(".etiquetas-erro")).to_contain_text("já está no grupo")
    block.get_by_label("Primeira etiqueta").fill("")
    sent = page.evaluate(
        "[...new FormData(document.getElementById('formulario-evento')).entries()]"
        ".filter(([name]) => /label_scopes|batch_ids/.test(name))"
    )
    assert sent == [["linked_batch_ids", "8"]]


def test_event_edit_changes_its_labels_with_one_button(
    page: Page, new_event: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Salvar o evento liga a marcada, desliga a desmarcada e grava a digitada."""
    update = Mock(return_value=True)
    own = [
        LabelBatch(3, 5, "UM_LOCAL", 1, 100, "RIO", id=8),
        LabelBatch(3, 5, "UM_LOCAL", 101, 200, "RIO", id=9, used=1),
    ]
    event = {
        "ID_EVENTO": 5,
        "NO_EVENTO": "Copa",
        "DT_INICIO": date(2027, 6, 1),
        "DT_FIM": date(2027, 6, 30),
        "VR_LATITUDE": Decimal("-15.8"),
        "VR_LONGITUDE": Decimal("-47.9"),
        "MUNICIPIO": "Brasília (DF)",
        "CO_MUNICIPIO_IBGE": 5300108,
        "SG_UF": "DF",
        "ID_FISCAL_RESPONSAVEL": 7,
        "IC_TESTE_ETIQUETAGEM": 1,
        "ID_GRUPO_EVENTO": 3,
        "TX_OBSERVACAO": None,
        "EQUIPE": [7],
        "CO_ACAO_INSPECAO": 248368,
        "TX_ACAO_INSPECAO": "ACAO_1",
        "IC_ATIVO": 1,
    }
    copa = EventGroup(3, "Copa", True)
    stub(
        monkeypatch,
        EventHandler,
        get_event=event,
        list_event_groups=[copa],
        get_event_group=copa,
        update_event=update,
    )
    waiting = [LabelBatch(3, None, "UM_LOCAL", 1, 100, "SAL", id=10)]
    stub(monkeypatch, LabelBatchHandler, list_batches=own, list_waiting_batches=waiting)
    page.goto("/consulta/evento/5?edit=1")
    block = page.locator(".etiquetas-bloco")
    expect(block.get_by_label("RIO 00101 a 00200")).to_be_disabled()
    block.get_by_label("RIO 00001 a 00100").uncheck()
    block.get_by_label("SAL 00001 a 00100").check()
    add_label_range(page, "Permitido neste evento", "SAL", "500", "600")
    page.get_by_role("button", name="Salvar alterações").click()
    expect(page.locator("#resumo-etiquetas-evento")).to_contain_text(
        "Voltam ao grupo: RIO (00001 a 00100)"
    )
    page.locator("#confirmar-cadastro-evento").click()
    page.wait_for_url(re.compile(r"/consulta/evento/5$"))

    batches, linked, unlinked = update.call_args.args[2:]
    assert [(b.acronym, b.initial_number) for b in batches] == [("SAL", 500)]
    assert (linked, unlinked) == ([10], [8])


# --- Grupo de eventos ---


def batch_fields(batches) -> list[tuple]:
    """Lotes como (evento, permissão, prefixo, primeira, última)."""
    return [
        (
            batch.event_id,
            batch.permission_code,
            batch.acronym,
            batch.initial_number,
            batch.final_number,
        )
        for batch in batches
    ]


def test_group_form_sends_ranges_of_any_permission(
    page: Page, monkeypatch: pytest.MonkeyPatch, sign_in
) -> None:
    """A lista única do grupo aceita quantas faixas houver, de cada permissão."""
    stub(monkeypatch, EventHandler, find_event_group=None)
    insert = Mock(return_value=EventGroup(3, "Copa do Mundo", True))
    stub(monkeypatch, EventHandler, insert_event_group=insert)
    sign_in("admin")
    page.goto("/cadastro/grupo-de-eventos")

    page.get_by_label("Nome do grupo").fill("Copa do Mundo")
    page.get_by_label("Possui teste de etiquetagem?").select_option(label="Sim")
    add_label_range(page, "Permitido em todos", "ALL", "17001", "21000")
    add_label_range(page, "Permitido em um local", "SAL", "00001", "00500")
    add_label_range(page, "Permitido em um local", "REC", "00001", "00500")
    add_label_range(page, "Proibido", "", "900", "950")
    page.get_by_role("button", name="Salvar grupo").click()
    expect(page.get_by_text("Grupo cadastrado")).to_be_visible()

    group, batches = insert.call_args.args
    assert group == EventGroup(None, "Copa do Mundo", True)
    assert set(batch_fields(batches)) == {
        (None, "TODOS", "ALL", 17001, 21000),
        (None, "UM_LOCAL", "SAL", 1, 500),
        (None, "UM_LOCAL", "REC", 1, 500),
        (None, "NAO_PERMITIDO", None, 900, 950),
    }


@pytest.fixture
def group_edit(monkeypatch: pytest.MonkeyPatch, sign_in) -> Mock:
    """Grupo 3 com a sede SAL (evento 5) e o lote geral ALL; devolve a gravação."""
    copa = EventGroup(3, "Copa do Mundo", True)
    stub(
        monkeypatch,
        EventHandler,
        list_event_groups=[copa],
        get_event_group=copa,
        find_event_group=None,
        list_group_event_ids={5, 6},
        list_tested_events=[],
        list_summaries=lambda self: [
            {
                "ID_EVENTO": 5,
                "NO_EVENTO": "Copa - Salvador",
                "DT_INICIO": date(2027, 6, 1),
                "DT_FIM": date(2027, 7, 1),
                "MUNICIPIO": None,
                "SG_UF": None,
                "COORDENADOR": None,
                "IC_ATIVO": 1,
                "ID_GRUPO_EVENTO": 3,
            }
        ],
    )
    stub(
        monkeypatch,
        LabelBatchHandler,
        list_batches=lambda *_: [
            LabelBatch(3, 5, "UM_LOCAL", 1, 500, "SAL", id=1),
            LabelBatch(3, None, "TODOS", 17001, 21000, "ALL", id=2),
        ],
    )
    update = Mock(return_value=True)
    stub(monkeypatch, EventHandler, update_event_group=update)
    sign_in("admin")
    return update


def test_group_edit_sends_changed_deleted_and_new_batches(
    page: Page, group_edit: Mock
) -> None:
    """A edição do grupo leva a faixa alterada, a excluída e o lote novo."""
    page.goto("/consulta/grupo-de-eventos/3?edit=1")

    page.get_by_label("Nome do grupo").fill("Copa do Mundo 2027")
    seat = page.locator('tr[data-lote="1"]')
    seat.get_by_label(re.compile("^Última etiqueta")).fill("00600")
    page.locator('tr[data-lote="2"]').get_by_label(re.compile("^Excluir")).check()

    add_label_range(page, "Proibido", "NAO", "21001", "25000")
    page.get_by_label("Permissão").select_option(label="Permitido em um local")
    page.locator("#label-faixa-evento").select_option(label="Copa - Salvador")
    add_label_range(page, "Permitido em um local", "BHZ", "02001", "04000")

    page.get_by_role("button", name="Salvar alterações").click()
    expect(page.get_by_text("Grupo atualizado")).to_be_visible()

    group, changes = group_edit.call_args.args
    assert group == EventGroup(3, "Copa do Mundo 2027", True)
    assert [b.id for b in changes.updated] == [1]
    assert batch_fields(changes.updated) == [(5, "UM_LOCAL", "SAL", 1, 600)]
    assert changes.deleted_ids == [2]
    assert batch_fields(changes.added) == [
        (None, "NAO_PERMITIDO", "NAO", 21001, 25000),
        (5, "UM_LOCAL", "BHZ", 2001, 4000),
    ]


# --- Lotes na consulta do evento ---


# --- Fiscais ---


# --- UTE ---


@pytest.fixture
def utes(monkeypatch: pytest.MonkeyPatch, team: FakeRecords) -> list:
    """O cadastro de UTE do evento 5 sem banco; devolve o que foi gravado."""
    saved: list = []
    stub(
        monkeypatch,
        UteHandler,
        list_profiles=COMMON_LISTS["list_profiles"],
        list_state_municipalities=MUNICIPALITIES,
        list_utes=[],
        insert_ute=lambda _, ute, author_id: saved.append(ute) or 9,
    )
    return saved


def add_frequency(page: Page, frequency: str, bandwidth: str) -> None:
    """Inclui uma frequência na estação aberta."""
    page.get_by_label("Frequência (MHz)").fill(frequency)
    page.get_by_label("Largura de banda (kHz)").fill(bandwidth)
    page.get_by_role("button", name="Adicionar frequência").click()


def test_ute_form_adds_and_removes_stations(page: Page, utes: list) -> None:
    """A estação e a frequência adicionadas são gravadas; as removidas, não."""
    open_in_event(page, "/cadastro/ute")

    page.locator("#entidade-cadastrar").click()
    page.locator("#entidade-documento").fill("46.077.354/0001-35")
    page.locator("#entidade-nome").fill("Vtx Digital")
    page.locator("#ute-inicio").fill("2026-01-28")
    page.locator("#ute-fim").fill("2026-02-25")
    page.get_by_role("button", name="Adicionar estação").click()
    page.get_by_role("button", name="Adicionar estação").click()
    page.get_by_role("button", name="Remover estação 1").click()
    page.get_by_role("button", name="Remover estação 2").click()
    # Sobrou a terceira, com o número sugerido.
    expect(page.get_by_label("Número da estação")).to_have_value("3")
    page.get_by_label("Local/Referência").fill("Sambódromo")
    page.get_by_label("Latitude").fill("-22.912167")
    page.get_by_label("Longitude").fill("-43.230182")
    page.get_by_label("Longitude").press("Tab")
    expect(page.get_by_label("Município")).to_have_value("Rio de Janeiro/RJ")
    page.get_by_role("button", name="Gravar UTE").click()
    expect(page.locator("[data-estacao-erro]")).to_contain_text("ao menos uma")
    add_frequency(page, "467", "12,5")
    page.get_by_role("button", name="Editar frequência 467 MHz").click()
    page.get_by_label("Frequência (MHz)").fill("467.15")
    page.get_by_role("button", name="Salvar alteração").click()
    add_frequency(page, "999", "12,5")
    add_frequency(page, "457.15", "12,5")
    page.get_by_role("button", name="Remover frequência 999 MHz").click()
    # O carregamento abre no envio; a página seguinte lê o que ele mostrou.
    page.evaluate(
        "addEventListener('submit', () => sessionStorage.setItem("
        "'dialogo', document.querySelector('dialog[open]').innerText))"
    )
    page.get_by_role("button", name="Gravar UTE").dblclick()
    page.wait_for_url("**/consulta/ute/9")
    assert "Salvando" in page.evaluate("sessionStorage.getItem('dialogo')")

    ((station,),) = [ute.stations for ute in utes]
    assert (station.number, station.municipality_ibge_code) == (3, 3304557)
    assert station.frequencies == (
        UteFrequency(Decimal("467.15"), Decimal("12.5")),
        UteFrequency(Decimal("457.15"), Decimal("12.5")),
    )


# --- Tickets ---
