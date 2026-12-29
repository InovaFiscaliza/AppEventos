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
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from unittest.mock import Mock

import pytest
import uvicorn
from conftest import IDENTITY
from PIL import Image
from playwright.sync_api import Browser, Page, expect
from test_ute import ACT_URL, ROWS, act_html, ute_row

from src.main import app
from src.modules.common.models import EmittedFrequency, Entity, Responsible
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.models import EmissionFiscal
from src.modules.events.event_handler import EventHandler
from src.modules.events.event_registration import EventRegistration
from src.modules.events.models import EventGroup
from src.modules.fiscais.fiscal_directory import FiscalDirectory
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.fiscais.models import Fiscal
from src.modules.issues.issue_handler import IssueHandler
from src.modules.issues.models import IssueFiscal
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch, TaggingFiscal, TaggingLabel
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.tickets.ticket_handler import TicketHandler
from src.modules.utes import ute_registration
from src.modules.utes.models import UteFrequency
from src.modules.utes.ute_handler import UteHandler
from src.utils.efiscaliza_api import InspectionAction
from src.web.events import router as events_router
from src.web.layout.work_event import home_events

FISCAL_ID = 42
TICKET_TEAM = [
    {"ID_FISCAL": 7, "NO_FISCAL": "Daniel"},
    {"ID_FISCAL": FISCAL_ID, "NO_FISCAL": "Eric"},
]
# Linhas devolvidas por cada método list_* do TaggingHandler.
TAGGING_OPTIONS = {
    "list_profiles": [
        {"CO_PERFIL": "PJ", "DE_PERFIL": "Pessoa Jurídica"},
        {"CO_PERFIL": "PF", "DE_PERFIL": "Pessoa Física"},
    ],
    "list_licenses": [
        {"CO_LICENCA": "OUTORGADO", "DE_LICENCA": "Outorgado"},
        {"CO_LICENCA": "UTE", "DE_LICENCA": "UTE"},
    ],
    "list_permissions": [
        {"CO_PERMISSAO": "TODOS", "DE_PERMISSAO": "Permitido em todos"},
        {"CO_PERMISSAO": "NAO_PERMITIDO", "DE_PERMISSAO": "Não permitido"},
    ],
    "list_equipment_types": [
        {"CO_TIPO_EQUIPAMENTO": "RADIO", "DE_TIPO_EQUIPAMENTO": "Rádio portátil"},
        {"CO_TIPO_EQUIPAMENTO": "OUTROS", "DE_TIPO_EQUIPAMENTO": "Outros"},
    ],
    "list_application_types": [
        {
            "ID_TIPO_APLICACAO": 1,
            "DE_TIPO_APLICACAO": "SLP / UHF",
            "VR_FREQ_INICIAL_MHZ": Decimal("360.000"),
            "VR_FREQ_FINAL_MHZ": Decimal("470.000"),
        },
    ],
}
# Lote do evento 5: 00001-02000, permitido em todos.
TAGGING_BATCHES = [
    {
        "ID_LOTE_ETIQUETA": 1,
        "ID_GRUPO_EVENTO": 8,
        "ID_EVENTO": None,
        "CO_PERMISSAO": "TODOS",
        "NU_INICIAL": 1,
        "NU_FINAL": 2000,
        "SG_LOTE": "RIO",
        "CO_COR": "#FB7405",
    },
]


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


def choose_work_event(page: Page, event_id: int) -> None:
    """Escolhe o evento de trabalho, como o seletor do cabeçalho."""
    response = page.request.post(
        "/contexto", form={"event_id": str(event_id)}, max_redirects=0
    )
    assert response.status == 303


# --- Página inicial ---


def test_event_is_chosen_by_its_card(
    page: Page, monkeypatch: pytest.MonkeyPatch, sign_in
) -> None:
    """O cartão abre a página do evento, e Trocar evento volta à escolha."""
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
    monkeypatch.setattr(EventHandler, "list_summaries", lambda _: [row])
    monkeypatch.setattr(EventHandler, "list_event_groups", lambda _: [])
    sign_in("fiscal", {}, [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}])

    page.goto("/")
    page.get_by_role("button", name="Carnaval").click()
    expect(page.get_by_role("heading", name="Carnaval")).to_be_visible()

    page.get_by_role("button", name="Trocar evento").click()
    expect(page.get_by_text("Escolha um evento para começar.")).to_be_visible()


# --- Teste e etiquetagem ---


@pytest.fixture
def tagging(monkeypatch: pytest.MonkeyPatch, sign_in) -> list:
    """Fiscal 42 na equipe do evento 5; devolve os testes gravados."""
    monkeypatch.setattr(
        EventHandler, "get_event", lambda self, event_id: {"ID_EVENTO": event_id}
    )
    monkeypatch.setattr(
        EventHandler,
        "list_team",
        lambda self, event_id: [{"ID_FISCAL": FISCAL_ID, "NO_FISCAL": "Eric"}],
    )
    monkeypatch.setattr(UteHandler, "list_utes", lambda *_: [ute_row()])
    for method, rows in TAGGING_OPTIONS.items():
        monkeypatch.setattr(TaggingHandler, method, lambda self, rows=rows: rows)
    monkeypatch.setattr(
        TaggingHandler,
        "list_label_batches",
        lambda self, event_id: TAGGING_BATCHES if event_id == 5 else [],
    )
    monkeypatch.setattr(
        TaggingHandler, "list_used_labels", lambda self, batches, test: []
    )
    monkeypatch.setattr(
        TaggingHandler, "list_event_frequencies", lambda self, event_id, test: []
    )
    monkeypatch.setattr(
        TaggingHandler, "get_entity_by_document", lambda self, profile, document: None
    )
    monkeypatch.setattr(
        TaggingHandler, "list_event_entities", lambda self, event_id: []
    )
    monkeypatch.setattr(TaggingHandler, "find_event_entities", lambda *_: [])
    records: list = []

    def insert(self, test):
        records.append(test)
        return 99, 55

    monkeypatch.setattr(TaggingHandler, "insert_test", insert)
    sign_in(
        "fiscal", {5: False}, [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}], FISCAL_ID
    )
    return records


def test_tagging_form_sends_complete_test(page: Page, tagging: list) -> None:
    """O teste preenchido na tela chega inteiro à gravação.

    Responsáveis, etiquetas e emissões entram pelo JavaScript, em listas
    paralelas que a regra junta de volta.
    """
    choose_work_event(page, 5)
    page.goto("/cadastro/teste-e-etiquetagem")

    page.fill("#teste-local", "Cabine 01")
    # O nome buscado sem resultado já vem preenchido no cadastro da entidade nova.
    page.fill("#entidade-busca", "Rádio Teste Ltda")
    page.get_by_role("button", name="Cadastrar nova entidade").click()
    expect(page.locator("#entidade-nome")).to_have_value("Rádio Teste Ltda")
    page.get_by_label("Pessoa Jurídica").check()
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
    page.get_by_label("Sim", exact=True).check()
    page.fill("#homologacao-numero", "01234-20-01234")
    page.get_by_label("Permitido em todos").check()

    page.fill("#etiqueta-numero", "00001")
    page.fill("#etiqueta-quantidade", "2")
    page.click("#etiqueta-adicionar")
    expect(page.locator("#etiquetas-lista")).to_contain_text("00001 a 00002")

    page.fill("#emissao-frequencia", "433.9251234")
    page.fill("#emissao-largura", "12,5")
    page.select_option("#emissao-tipo-aplicacao", "1")
    page.click("#emissao-adicionar")
    expect(page.locator("#emissoes-lista")).to_contain_text("433")

    page.fill("#teste-observacao", "Rádio reserva")
    page.get_by_role("button", name="Salvar teste").click()
    expect(page.get_by_text("Teste cadastrado")).to_be_visible()

    test = tagging[0]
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


def test_tagging_warns_about_authorized_frequencies(page: Page, tagging: list) -> None:
    """A emissão na faixa de uma UTE mostra a empresa e a faixa, menos a do próprio teste."""
    choose_work_event(page, 5)
    page.goto("/cadastro/teste-e-etiquetagem")
    for frequency in ("467.15", "300"):
        page.fill("#emissao-frequencia", frequency)
        page.fill("#emissao-largura", "12,5")
        page.select_option("#emissao-tipo-aplicacao", "1")
        page.click("#emissao-adicionar")
    warnings = page.locator(".teste-emissao-aviso")

    # Só a primeira toca uma faixa autorizada.
    expect(warnings).to_have_count(1)
    expect(warnings).to_have_text("UTE · Vtx Digital · 467.14375 – 467.15625 MHz")

    # Indicada como a autorização do próprio teste, a UTE deixa de ser aviso.
    page.locator('input[name="license_code"][value="UTE"]').check()
    page.select_option("#licenca-ute", "9")
    expect(warnings).to_have_count(0)
    page.locator('input[name="license_code"]:not([value="UTE"])').first.check()
    expect(warnings).to_have_count(1)


# --- Emissão suspeita ---

# Linhas devolvidas pelas listas do EmissionHandler.
EMISSION_OPTIONS = {
    "list_profiles": TAGGING_OPTIONS["list_profiles"],
    "list_application_types": TAGGING_OPTIONS["list_application_types"],
    "list_identifications": [
        {"CO_IDENTIFICACAO": "RUIDO", "DE_IDENTIFICACAO": "Ruído"},
        {
            "CO_IDENTIFICACAO": "NAO_IDENTIFICADO",
            "DE_IDENTIFICACAO": "Não identificado",
        },
    ],
    "list_statuses": [
        {"CO_SITUACAO": "PENDENTE", "DE_SITUACAO": "Pendente"},
        {"CO_SITUACAO": "RELATADA", "DE_SITUACAO": "Relatada"},
    ],
}
GLOBO = {
    "ID_ENTIDADE": 3,
    "CO_PERFIL": "PJ",
    "NO_ENTIDADE": "Globo Comunicação",
    "CO_DOCUMENTO": "27865757000102",
}


def found_entity(entity: dict, in_event: bool, last_event: str | None = None) -> dict:
    """Linha de find_event_entities."""
    return {
        **entity,
        "IN_EVENTO": in_event,
        "QT_RESPONSAVEIS": int(in_event),
        "NO_ULTIMO_EVENTO": last_event,
    }


@pytest.fixture
def emission(monkeypatch: pytest.MonkeyPatch, sign_in) -> list:
    """Equipe Eric (42) e Daniel (7) no evento 5, no RJ; devolve as emissões gravadas."""
    monkeypatch.setattr(
        EventHandler,
        "get_event",
        lambda self, event_id: {"ID_EVENTO": event_id, "SG_UF": "RJ"},
    )
    monkeypatch.setattr(
        EventHandler,
        "list_team",
        lambda self, event_id: [
            {"ID_FISCAL": FISCAL_ID, "NO_FISCAL": "Eric"},
            {"ID_FISCAL": 7, "NO_FISCAL": "Daniel"},
        ],
    )
    for method, rows in EMISSION_OPTIONS.items():
        monkeypatch.setattr(EmissionHandler, method, lambda self, rows=rows: rows)
    monkeypatch.setattr(
        EmissionHandler,
        "list_municipalities",
        lambda self, event_id: [
            {"CO_MUNICIPIO_IBGE": 3303302, "NO_MUNICIPIO": "Niterói", "SG_UF": "RJ"},
            {
                "CO_MUNICIPIO_IBGE": 3304557,
                "NO_MUNICIPIO": "Rio de Janeiro",
                "SG_UF": "RJ",
            },
        ],
    )
    # A busca de entidades e de responsáveis usa as rotas da etiquetagem.
    monkeypatch.setattr(TaggingHandler, "find_entities", lambda *_: [GLOBO])
    monkeypatch.setattr(
        TaggingHandler, "find_event_entities", lambda *_: [found_entity(GLOBO, True)]
    )
    monkeypatch.setattr(TaggingHandler, "list_previous_responsibles", lambda *_: [])
    monkeypatch.setattr(
        TaggingHandler,
        "list_event_entities",
        lambda self, event_id: [{**GLOBO, "QT_RESPONSAVEIS": 1}],
    )
    monkeypatch.setattr(
        TaggingHandler, "list_responsibles", lambda self, event_id, entity_id: []
    )
    monkeypatch.setattr(
        EmissionHandler, "list_responsibles", lambda self, event_id, entity_id: []
    )
    monkeypatch.setattr(
        EmissionHandler,
        "get_entity",
        lambda self, entity_id: GLOBO if entity_id == 3 else None,
    )
    monkeypatch.setattr(
        EventRegistration,
        "identify_municipality",
        lambda self, latitude, longitude: {
            "code": 3304557,
            "name": "Rio de Janeiro",
            "state": "RJ",
        },
    )
    monkeypatch.setattr(UteHandler, "list_utes", lambda *_: [])
    records: list = []

    def insert(self, emission, author_id):
        records.append(emission)
        return 7, None if emission.entity is None else 3

    monkeypatch.setattr(EmissionHandler, "insert_emission", insert)
    sign_in(
        "fiscal", {5: False}, [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}], FISCAL_ID
    )
    return records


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


def test_emission_form_sends_clandestine_emission(page: Page, emission: list) -> None:
    """Sem entidade, a emissão vai com o fiscal incluído, o município do ponto e a frequência."""
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")

    # Eric já vem incluído; Daniel entra pela busca da equipe.
    page.click("#fiscal-nome")
    page.get_by_role("button", name="Adicionar Daniel").click()
    expect(page.locator("#fiscais-lista")).to_contain_text("Daniel")
    fill_emission(page)
    page.fill("#emissao-descricao", "Portadora sem modulação")
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.get_by_text("Emissão cadastrada")).to_be_visible()

    (saved,) = emission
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


@pytest.mark.parametrize(
    "lookup", [Mock(side_effect=RuntimeError), Mock(return_value=None)]
)
def test_municipality_list_replaces_a_failed_lookup(
    page: Page, emission: list, monkeypatch: pytest.MonkeyPatch, lookup: Mock
) -> None:
    """A lista só aparece sem resposta para o ponto, e a escolha dela é gravada."""
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")
    fill_emission(page)
    municipality = page.locator("#emissao-municipio")
    municipalities = page.get_by_label("Escolher o município na lista")
    expect(municipality).not_to_be_editable()
    expect(municipalities).to_be_hidden()

    identify = EventRegistration.identify_municipality
    monkeypatch.setattr(EventRegistration, "identify_municipality", lookup)
    page.fill("#emissao-latitude", "-22.95")
    expect(municipality).to_have_value("")
    page.locator("#emissao-latitude").press("Tab")
    expect(municipalities).to_be_visible()
    page.get_by_role("button", name="Salvar emissão").click()
    expect(municipalities).to_be_focused()
    assert emission == []

    # Com a consulta de volta, outro ponto dispensa a lista.
    monkeypatch.setattr(EventRegistration, "identify_municipality", identify)
    page.fill("#emissao-latitude", "-22.96")
    page.locator("#emissao-latitude").press("Tab")
    expect(municipality).to_have_value("Rio de Janeiro/RJ")
    expect(municipalities).to_be_hidden()

    monkeypatch.setattr(EventRegistration, "identify_municipality", lookup)
    page.fill("#emissao-latitude", "-22.95")
    page.locator("#emissao-latitude").press("Tab")
    municipalities.select_option("Niterói/RJ")
    expect(municipality).to_have_value("Niterói/RJ")
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.get_by_text("Emissão cadastrada")).to_be_visible()
    assert emission[0].municipality_ibge_code == 3303302


def test_emission_form_uses_found_entity(page: Page, emission: list) -> None:
    """A entidade buscada vale para a emissão, que então exige um responsável."""
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")

    fill_emission(page)
    page.get_by_role("button", name="Identificar entidade").click()
    page.fill("#entidade-busca", "Globo")
    expect(page.locator("#entidade-resultados h4")).to_have_text("Neste evento")
    page.get_by_role("button", name="Usar Globo Comunicação").click()
    expect(page.locator("#entidade-escolhida")).to_contain_text("Globo Comunicação")

    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.locator("#responsavel-erro")).to_have_text(
        "Informe ao menos um responsável pela entidade."
    )
    assert emission == []

    # Dados digitados e não incluídos não se perdem em silêncio.
    page.get_by_role("button", name="Cadastrar pessoa nova").click()
    page.fill("#responsavel-nome", "João da Silva")
    page.fill("#responsavel-documento", "529.982.247-25")
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.locator("#responsavel-erro")).to_contain_text('Toque em "Adicionar"')
    assert emission == []
    page.click("#responsavel-adicionar")
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.get_by_text("Emissão cadastrada")).to_be_visible()

    (saved,) = emission
    assert saved.entity.id == 3
    assert saved.responsibles == (Responsible("João da Silva", "52998224725"),)


CARLOS = {
    "ID_RESPONSAVEL": 10,
    "NO_RESPONSAVEL": "Carlos",
    "CO_DOCUMENTO": "52998224725",
    "IC_ESTRANGEIRO": 0,
    "CO_TELEFONE": "21 99999-0000",
    "ED_EMAIL": None,
}


def test_event_entity_is_reused_with_one_tap(
    page: Page, emission: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No celular, um toque na entidade do evento traz também os responsáveis dela."""
    for handler in (TaggingHandler, EmissionHandler):
        monkeypatch.setattr(handler, "list_responsibles", lambda *_: [CARLOS])
    monkeypatch.setattr(EmissionHandler, "get_responsible", lambda *_: CARLOS)
    page.set_viewport_size({"width": 360, "height": 740})
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")

    fill_emission(page)
    page.get_by_role("button", name="Identificar entidade").click()
    page.get_by_role("button", name="Usar Globo Comunicação").click()
    expect(page.locator("#responsaveis-lista")).to_contain_text("Carlos")
    panel = page.locator("#entidade-painel")
    assert panel.evaluate("panel => panel.scrollWidth <= panel.clientWidth")
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.get_by_text("Emissão cadastrada")).to_be_visible()

    (saved,) = emission
    assert saved.entity.id == 3
    assert [person.id for person in saved.responsibles] == [10]


def test_many_entities_stay_easy_to_scan(
    page: Page, emission: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No celular, o evento cheio mostra as recentes, e a busca separa nomes iguais."""
    many = [
        {**GLOBO, "ID_ENTIDADE": item, "NO_ENTIDADE": f"Rede {item}"}
        for item in range(1, 38)
    ]
    vivo = {**GLOBO, "ID_ENTIDADE": 50, "NO_ENTIDADE": "VIVO"}
    other_vivo = {**vivo, "ID_ENTIDADE": 51, "CO_DOCUMENTO": "11222333000181"}
    monkeypatch.setattr(
        TaggingHandler,
        "list_event_entities",
        lambda *_: [{**row, "QT_RESPONSAVEIS": 1} for row in many],
    )
    monkeypatch.setattr(
        TaggingHandler,
        "find_event_entities",
        lambda *_: [
            found_entity(vivo, True),
            found_entity(other_vivo, False, "Carnaval SP"),
        ],
    )
    page.set_viewport_size({"width": 360, "height": 740})
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")
    page.get_by_role("button", name="Identificar entidade").click()

    results = page.locator("#entidade-resultados")
    expect(results.locator("li")).to_have_count(5)
    page.get_by_role("button", name="Ver todas (37)").click()
    expect(results.locator("li")).to_have_count(37)
    expect(results.get_by_role("button", name="Usar Rede 6 ")).to_be_focused()

    page.fill("#entidade-busca", "vivo")
    expect(results.locator("h4")).to_have_text(["Neste evento", "Outras cadastradas"])
    other = results.get_by_role("list", name="Outras cadastradas")
    expect(other).to_contain_text("CNPJ 11.222.333/0001-81")
    expect(other).to_contain_text("Último evento: Carnaval SP")
    panel = page.locator("#entidade-painel")
    assert panel.evaluate("panel => panel.scrollWidth <= panel.clientWidth")


def test_responsible_of_another_event_is_only_suggested(
    page: Page, emission: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quem representou a entidade em outro evento só entra com um toque."""
    monkeypatch.setattr(
        TaggingHandler,
        "list_previous_responsibles",
        lambda *_: [{**CARLOS, "NO_EVENTO": "Carnaval RJ"}],
    )
    monkeypatch.setattr(EmissionHandler, "get_responsible", lambda *_: CARLOS)
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")
    fill_emission(page)
    page.get_by_role("button", name="Identificar entidade").click()
    page.get_by_role("button", name="Usar Globo Comunicação").click()

    suggestions = page.locator("#responsaveis-anteriores")
    expect(suggestions).to_contain_text("Carnaval RJ")
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.locator("#responsavel-erro")).to_contain_text("ao menos um")

    page.get_by_role("button", name="Adicionar Carlos").click()
    expect(suggestions).to_be_hidden()
    # Removido da lista, volta a ser sugestão.
    page.get_by_role("button", name="Remover responsável Carlos").click()
    expect(suggestions).to_be_visible()
    page.get_by_role("button", name="Adicionar Carlos").click()
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.get_by_text("Emissão cadastrada")).to_be_visible()

    assert [person.id for person in emission[0].responsibles] == [10]


def test_entity_can_be_left_out_again(page: Page, emission: list) -> None:
    """Desistir da entidade recolhe o painel e a emissão vai sem ela."""
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")

    fill_emission(page)
    page.get_by_role("button", name="Identificar entidade").click()
    page.get_by_role("button", name="Usar Globo Comunicação").click()
    page.get_by_role("button", name="Deixar sem entidade").click()
    expect(page.get_by_text("Entidade não identificada")).to_be_visible()
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.get_by_text("Emissão cadastrada")).to_be_visible()

    assert emission[0].entity is None and emission[0].responsibles == ()


def test_known_document_offers_the_entity(page: Page, emission: list) -> None:
    """O CNPJ já cadastrado oferece a entidade, sem esperar a recusa ao salvar."""
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")

    page.get_by_role("button", name="Identificar entidade").click()
    page.get_by_role("button", name="Cadastrar nova entidade").click()
    page.get_by_label("Pessoa Jurídica").check()
    page.fill("#entidade-documento", "27.865.757/0001-02")
    page.locator("#entidade-documento").press("Tab")
    page.get_by_role("button", name="Usar esta entidade").click()

    expect(page.locator("#entidade-escolhida")).to_contain_text(
        "CNPJ 27.865.757/0001-02"
    )
    expect(page.locator("#entidade-id")).to_have_value("3")


def test_chosen_attachments_show_preview(page: Page, emission: list) -> None:
    """A foto escolhida aparece em miniatura; o PDF, com a extensão."""
    buffer = BytesIO()
    Image.new("RGB", (300, 200), "blue").save(buffer, "PNG")
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")

    page.set_input_files(
        "#anexos-arquivos",
        [
            {
                "name": "espectro.png",
                "mimeType": "image/png",
                "buffer": buffer.getvalue(),
            },
            {
                "name": "laudo.pdf",
                "mimeType": "application/pdf",
                "buffer": b"%PDF-1.7 x",
            },
        ],
    )

    items = page.locator("#anexos-novos > li")
    expect(items).to_have_count(2)
    image = items.nth(0).locator(".anexo-miniatura > img")
    expect(image).to_have_attribute("src", re.compile("^blob:"))
    assert image.evaluate("img => img.decode().then(() => img.naturalWidth)") == 300
    expect(items.nth(1).locator(".anexo-miniatura")).to_have_text("PDF")


# --- Incidente ---


def test_issue_form_sends_issue(
    page: Page, emission: list, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """O incidente leva o município do ponto, a entidade do evento, a emissão e o anexo.

    Usa a equipe, os municípios e a entidade do fixture da emissão, que as telas
    têm em comum.
    """
    records: list = []
    monkeypatch.setattr("src.infra.file_store.ATTACHMENTS_DIR", tmp_path)
    options = {
        "list_types": [{"CO_TIPO_INCIDENTE": "BSR", "DE_TIPO_INCIDENTE": "Bloqueador"}],
        "list_statuses": EMISSION_OPTIONS["list_statuses"],
        "list_profiles": EMISSION_OPTIONS["list_profiles"],
        "list_application_types": EMISSION_OPTIONS["list_application_types"],
    }
    for method, rows in options.items():
        monkeypatch.setattr(IssueHandler, method, lambda self, rows=rows: rows)
    for method in ("list_municipalities", "get_entity"):
        monkeypatch.setattr(IssueHandler, method, getattr(EmissionHandler, method))
    monkeypatch.setattr(
        IssueHandler,
        "insert_issue",
        lambda self, issue, author_id: records.append(issue) or 7,
    )
    # A busca usa as rotas da etiquetagem; a gravação, o handler do incidente.
    monkeypatch.setattr(TaggingHandler, "list_responsibles", lambda *_: [CARLOS])
    monkeypatch.setattr(IssueHandler, "list_responsibles", lambda *_: [CARLOS])
    monkeypatch.setattr(IssueHandler, "get_responsible", lambda *_: CARLOS)
    choose_work_event(page, 5)
    page.goto("/cadastro/incidente")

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
    page.get_by_role("button", name="Usar Globo Comunicação").click()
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

    (issue,) = records
    assert (issue.type_code, issue.status_code) == ("BSR", "PENDENTE")
    assert (issue.municipality_ibge_code, issue.location) == (3304557, "Portão 3")
    assert issue.fiscais == (IssueFiscal(7), IssueFiscal(FISCAL_ID))
    assert issue.entity.id == 3
    assert [person.id for person in issue.responsibles] == [10]
    assert issue.frequencies == (
        EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),
    )
    assert [item.file_name for item in issue.attachments] == ["laudo.pdf"]


def test_issue_query_shows_then_edits(
    page: Page, emission: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Em leitura somem os botões de editar e a página cabe no celular; a edição grava."""
    updates: list = []
    issue = {
        "ID_INCIDENTE": 7,
        "ID_EVENTO": 5,
        "CO_TIPO_INCIDENTE": "BSR",
        "CO_SITUACAO": "PENDENTE",
        "CO_MUNICIPIO_IBGE": 3304557,
        "DE_LOCAL": "Portão 3",
        "VR_LATITUDE": Decimal("-22.912167"),
        "VR_LONGITUDE": Decimal("-43.230182"),
        "ID_ENTIDADE": 3,
        "TX_OBSERVACAO": "Bloqueador",
        "DH_CRIACAO": datetime(2026, 6, 1, 17, 30, tzinfo=UTC),
        "FREQUENCIAS": [
            {
                "VR_FREQUENCIA_MHZ": Decimal("433.920000"),
                "VR_BW_KHZ": Decimal("12.500"),
                "ID_TIPO_APLICACAO": 1,
            }
        ],
        "FISCAIS": [FISCAL_ID],
        "ANEXOS": [],
    }
    types = [{"CO_TIPO_INCIDENTE": "BSR", "DE_TIPO_INCIDENTE": "Bloqueador"}]
    monkeypatch.setattr(IssueHandler, "list_types", lambda _: types)
    for method in (
        "list_statuses",
        "list_profiles",
        "list_application_types",
        "list_municipalities",
        "get_entity",
    ):
        monkeypatch.setattr(IssueHandler, method, getattr(EmissionHandler, method))
    monkeypatch.setattr(IssueHandler, "list_responsibles", lambda *_: [CARLOS])
    monkeypatch.setattr(IssueHandler, "get_responsible", lambda *_: CARLOS)
    monkeypatch.setattr(IssueHandler, "get_issue", lambda *_: issue)
    monkeypatch.setattr(IssueHandler, "list_attachments", lambda *_: [])
    monkeypatch.setattr(
        IssueHandler,
        "update_issue",
        lambda self, issue, removed=(): updates.append(issue) or True,
    )
    choose_work_event(page, 5)
    page.set_viewport_size({"width": 360, "height": 800})
    page.goto("/consulta/incidente/7")

    expect(page.get_by_text("Globo Comunicação")).to_be_visible()
    for name in ("Trocar entidade", "Deixar sem entidade", "Adicionar responsável"):
        expect(page.get_by_role("button", name=name)).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.get_by_role("link", name="Editar incidente").click()
    expect(page.get_by_role("button", name="Trocar entidade")).to_be_visible()
    page.get_by_label("Descrição").fill("Bloqueador desligado")
    page.get_by_role("button", name="Salvar alterações").click()
    expect(page.get_by_text("Incidente atualizado")).to_be_visible()

    (saved,) = updates
    assert (saved.id, saved.notes) == (7, "Bloqueador desligado")
    assert (saved.entity.id, [person.id for person in saved.responsibles]) == (3, [10])
    assert saved.frequencies == (
        EmittedFrequency(Decimal("433.92"), Decimal("12.5"), 1),
    )


# --- Cadastro de evento ---


@pytest.fixture
def new_event(monkeypatch: pytest.MonkeyPatch, sign_in) -> Mock:
    """Administrador com a ação 248368 no eFiscaliza; devolve a gravação."""
    monkeypatch.setattr(
        FiscalHandler,
        "list_fiscais_for_event",
        lambda self: [
            {"ID_FISCAL": 7, "NO_FISCAL": "Fiscal de teste"},
            {"ID_FISCAL": 8, "NO_FISCAL": "Fiscal da equipe"},
        ],
    )
    monkeypatch.setattr(EventHandler, "list_event_groups", lambda self: [])
    monkeypatch.setattr(
        EventRegistration,
        "identify_municipality",
        lambda self, latitude, longitude: {
            "code": 5300108,
            "name": "Brasília",
            "state": "DF",
        },
    )
    monkeypatch.setattr(
        EventRegistration,
        "describe_registered_action",
        lambda self, code, event_id=None: (None, None),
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
    monkeypatch.setattr(EventHandler, "insert_event", insert)
    sign_in("admin", fiscal_id=7)
    return insert


def add_label_range(page: Page, title: str, code: str, first: str, last: str) -> None:
    """Acrescenta uma faixa ao bloco de etiquetas com a legenda ``title``."""
    block = page.locator("fieldset.etiquetas-bloco", has_text=title)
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

    page.get_by_label("Código da ação de fiscalização").fill("248368")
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

    add_label_range(page, "Etiquetas permitidas", "RIO", "00001", "00500")
    add_label_range(page, "uso não permitido", "", "900", "950")

    page.get_by_role("button", name="Salvar evento").click()
    page.locator("#confirmar-cadastro-evento").click()
    expect(page.get_by_text("Evento cadastrado")).to_be_visible()

    event, team, batches = new_event.call_args.args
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


def test_group_form_sends_batches_of_each_block(
    page: Page, monkeypatch: pytest.MonkeyPatch, sign_in
) -> None:
    """Cada bloco de etiquetas do grupo vira lotes com a permissão dele."""
    monkeypatch.setattr(EventHandler, "find_event_group", lambda self, name: None)
    insert = Mock(return_value=EventGroup(3, "Copa do Mundo", True))
    monkeypatch.setattr(EventHandler, "insert_event_group", insert)
    sign_in("admin")
    page.goto("/cadastro/grupo-de-eventos")

    page.get_by_label("Nome do grupo").fill("Copa do Mundo")
    page.get_by_label("Possui teste de etiquetagem?").select_option(label="Sim")
    add_label_range(page, "Etiquetas permitidas", "ALL", "17001", "21000")
    add_label_range(page, "Etiquetas locais", "SAL", "00001", "00500")
    add_label_range(page, "uso não permitido", "", "900", "950")
    page.get_by_role("button", name="Salvar grupo").click()
    expect(page.get_by_text("Grupo cadastrado")).to_be_visible()

    group, batches = insert.call_args.args
    assert group == EventGroup(None, "Copa do Mundo", True)
    assert set(batch_fields(batches)) == {
        (None, "TODOS", "ALL", 17001, 21000),
        (None, "UM_LOCAL", "SAL", 1, 500),
        (None, "NAO_PERMITIDO", None, 900, 950),
    }


@pytest.fixture
def group_edit(monkeypatch: pytest.MonkeyPatch, sign_in) -> Mock:
    """Grupo 3 com a sede SAL (evento 5) e o lote geral ALL; devolve a gravação."""
    copa = EventGroup(3, "Copa do Mundo", True)
    monkeypatch.setattr(EventHandler, "list_event_groups", lambda self: [copa])
    monkeypatch.setattr(EventHandler, "get_event_group", lambda self, group_id: copa)
    monkeypatch.setattr(EventHandler, "find_event_group", lambda self, name: None)
    monkeypatch.setattr(
        EventHandler, "list_group_event_ids", lambda self, group_id: {5, 6}
    )
    monkeypatch.setattr(
        EventHandler,
        "list_summaries",
        lambda self: [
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
    monkeypatch.setattr(
        LabelBatchHandler,
        "list_batches",
        lambda *_: [
            LabelBatch(3, 5, "UM_LOCAL", 1, 500, "SAL", id=1),
            LabelBatch(3, None, "TODOS", 17001, 21000, "ALL", id=2),
        ],
    )
    update = Mock(return_value=True)
    monkeypatch.setattr(EventHandler, "update_event_group", update)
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

    page.get_by_text("Novo lote").click()
    page.get_by_label("Onde vale").select_option(label="Permitido regional")
    page.locator("#lote-evento").select_option(label="Copa - Salvador")
    new_batch = page.locator("details.consulta-lote-novo")
    new_batch.get_by_label("Prefixo").fill("BHZ")
    new_batch.get_by_label("Primeira etiqueta").fill("02001")
    new_batch.get_by_label("Última etiqueta").fill("04000")
    new_batch.get_by_role("button", name="Adicionar faixa").click()

    page.get_by_role("button", name="Salvar alterações").click()
    expect(page.get_by_text("Grupo atualizado")).to_be_visible()

    group, changes = group_edit.call_args.args
    assert group == EventGroup(3, "Copa do Mundo 2027", True)
    assert [b.id for b in changes.updated] == [1]
    assert batch_fields(changes.updated) == [(5, "UM_LOCAL", "SAL", 1, 600)]
    assert changes.deleted_ids == [2]
    assert batch_fields(changes.added) == [(5, "UM_LOCAL", "BHZ", 2001, 4000)]


def test_group_edit_blocks_overlap_before_sending(page: Page, group_edit: Mock) -> None:
    """Faixa gravada que passa a repetir números de outro lote não sai da página."""
    page.goto("/consulta/grupo-de-eventos/3?edit=1")

    seat = page.locator('tr[data-lote="1"]')
    seat.get_by_label(re.compile("^Última etiqueta")).fill("17500")
    page.get_by_role("button", name="Salvar alterações").click()

    expect(page.locator("#conflitos-etiquetas")).to_contain_text(
        "SAL (00001 a 17500) se sobrepõe à faixa ALL"
    )
    group_edit.assert_not_called()


# --- Lotes na consulta do evento ---


def test_event_batch_form_sends_each_range(
    page: Page, monkeypatch: pytest.MonkeyPatch, sign_in
) -> None:
    """O Novo lote da página do evento grava um lote por faixa, no evento."""
    event = {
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
    monkeypatch.setattr(EventHandler, "get_event", lambda self, event_id: event)
    monkeypatch.setattr(
        EventHandler, "list_event_groups", lambda self: [EventGroup(3, "Copa")]
    )
    monkeypatch.setattr(FiscalHandler, "list_fiscais_for_event", lambda self: [])
    monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: [])
    insert = Mock()
    monkeypatch.setattr(LabelBatchHandler, "insert_batches", insert)
    sign_in("admin", {5: True})
    page.goto("/consulta/evento/5?edit=1")

    page.get_by_text("Novo lote").click()
    page.get_by_label("Onde vale").select_option(
        label="Permitido regional: só neste evento"
    )
    new_batch = page.locator("details", has_text="Novo lote")
    for code, first, last in (("SAL", "00100", "00200"), ("", "00300", "")):
        new_batch.get_by_label("Prefixo").fill(code)
        new_batch.get_by_label("Primeira etiqueta").fill(first)
        new_batch.get_by_label("Última etiqueta").fill(last)
        new_batch.get_by_role("button", name="Adicionar faixa").click()
    page.get_by_role("button", name="Salvar lote").click()
    expect(page.get_by_text("Etiquetas cadastradas")).to_be_visible()

    (batches,) = insert.call_args.args
    assert batch_fields(batches) == [
        (5, "UM_LOCAL", "SAL", 100, 200),
        (5, "UM_LOCAL", None, 300, 300),
    ]
    assert {batch.event_group_id for batch in batches} == {3}


# --- Fiscais ---


def test_fiscal_roles_dialog_shows_checkboxes(
    page: Page, monkeypatch: pytest.MonkeyPatch, sign_in
) -> None:
    """As caixas de perfil aparecem com o desenho nativo e marcam ao clicar.

    O tema zera a aparência de todo input; sem a regra que a devolve, a caixa
    ocupa espaço, mas nada mostra se está marcada.
    """
    monkeypatch.setattr(
        FiscalDirectory,
        "list_fiscais",
        lambda _: [
            Fiscal(8, "Bruno Dev", None, None, None, None, frozenset({"developer"}))
        ],
    )
    sign_in("admin", fiscal_id=7)
    page.goto("/fiscais")

    page.get_by_role("button", name="Alterar perfis de Bruno Dev").click()
    admin = page.get_by_label("Administrador")
    developer = page.get_by_label("Desenvolvedor")
    expect(developer).to_be_checked()
    expect(admin).not_to_be_checked()
    assert admin.evaluate("box => getComputedStyle(box).appearance") == "auto"

    page.locator("#fiscal-perfis").get_by_text("Administrador", exact=True).click()
    expect(admin).to_be_checked()


# --- UTE ---


@pytest.fixture
def utes(monkeypatch: pytest.MonkeyPatch, sign_in) -> list:
    """Fiscal no evento 5, com o cadastro de UTE sem banco; devolve o gravado."""
    event = {"ID_EVENTO": 5, "NO_EVENTO": "Carnaval", "ID_GRUPO_EVENTO": None}
    place = {"CO_MUNICIPIO_IBGE": 3304557, "NO_MUNICIPIO": "Rio", "SG_UF": "RJ"}
    records: list = []
    monkeypatch.setattr(EventHandler, "get_event", lambda *_: event)
    monkeypatch.setattr(
        UteHandler, "list_profiles", lambda _: TAGGING_OPTIONS["list_profiles"]
    )
    monkeypatch.setattr(
        EventRegistration,
        "identify_municipality",
        lambda *_: {"code": 3304557, "name": "Rio", "state": "RJ"},
    )
    monkeypatch.setattr(UteHandler, "list_state_municipalities", lambda *_: [place])
    monkeypatch.setattr(UteHandler, "get_entity_by_document", lambda *_: None)
    monkeypatch.setattr(UteHandler, "get_entity", lambda *_: GLOBO)
    monkeypatch.setattr(TaggingHandler, "find_entities", lambda *_: [GLOBO])
    monkeypatch.setattr(
        TaggingHandler, "find_event_entities", lambda *_: [found_entity(GLOBO, True)]
    )
    monkeypatch.setattr(TaggingHandler, "list_event_entities", lambda *_: [])
    monkeypatch.setattr(UteHandler, "list_utes", lambda *_: [])
    monkeypatch.setattr(
        UteHandler, "insert_ute", lambda _, ute, author_id: records.append(ute) or 9
    )
    sign_in("fiscal", {5: False}, [event], FISCAL_ID)
    return records


def add_frequency(page: Page, frequency: str, bandwidth: str) -> None:
    """Inclui uma frequência na estação aberta."""
    page.get_by_label("Frequência (MHz)").fill(frequency)
    page.get_by_label("Largura de banda (kHz)").fill(bandwidth)
    page.get_by_role("button", name="Adicionar frequência").click()


def test_ute_form_adds_and_removes_stations(page: Page, utes: list) -> None:
    """A estação e a frequência adicionadas são gravadas; as removidas, não."""
    choose_work_event(page, 5)
    page.goto("/cadastro/ute")

    page.locator("#entidade-cadastrar").click()
    page.get_by_label("Pessoa Jurídica").check()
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
    expect(page.get_by_label("Município")).to_have_value("Rio/RJ")
    page.get_by_role("button", name="Gravar UTE").click()
    expect(page.locator("[data-estacao-erro]")).to_contain_text("ao menos uma")
    add_frequency(page, "467.15", "12,5")
    add_frequency(page, "999", "12,5")
    add_frequency(page, "457.15", "12,5")
    page.get_by_role("button", name="Remover frequência 999 MHz").click()
    page.get_by_role("button", name="Gravar UTE").click()
    page.wait_for_url("**/consulta/ute/9")

    ((station,),) = [ute.stations for ute in utes]
    assert (station.number, station.municipality_ibge_code) == (3, 3304557)
    assert station.frequencies == (
        UteFrequency(Decimal("467.15"), Decimal("12.5")),
        UteFrequency(Decimal("457.15"), Decimal("12.5")),
    )


def test_ute_municipality_follows_the_point(page: Page, utes: list) -> None:
    """O município da estação é só leitura e sai quando o ponto muda."""
    choose_work_event(page, 5)
    page.goto("/cadastro/ute")
    municipality = page.get_by_label("Município")
    expect(municipality).not_to_be_editable()

    page.get_by_label("Latitude").fill("-22.912167")
    page.get_by_label("Longitude").fill("-43.230182")
    page.get_by_label("Longitude").press("Tab")
    expect(municipality).to_have_value("Rio/RJ")
    expect(page.locator("[data-estacao-resumo]")).to_contain_text("Rio/RJ")
    page.get_by_label("Latitude").fill("")
    expect(municipality).to_have_value("")
    expect(page.locator("[data-estacao-resumo]")).not_to_contain_text("Rio/RJ")


def test_ute_act_is_read_with_the_magnifier(
    page: Page, utes: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lupa lê o ato, com a espera à vista, e a leitura pode ser interrompida."""
    release = threading.Event()

    def fetch(url: str) -> str:
        release.wait(5)
        return act_html(ROWS, "56.14")

    monkeypatch.setattr(ute_registration, "fetch_document", fetch)
    choose_work_event(page, 5)
    page.goto("/cadastro/ute")
    read = page.get_by_role("button", name="Ler ato")
    page.get_by_label("Link do ato").fill(ACT_URL)

    # O Playwright não consulta a página durante a navegação: ela mesma cancela.
    page.evaluate(
        """() => {
            const dialog = document.getElementById("ute-lendo");
            const timer = setInterval(() => {
                if (!dialog.open) return;
                clearInterval(timer);
                window.wasWaiting = true;
                document.getElementById("ute-lendo-cancelar").click();
            }, 50);
        }"""
    )
    read.click(no_wait_after=True)
    page.wait_for_function("window.wasWaiting")
    expect(page.locator("#ute-lendo")).to_be_hidden()
    expect(page.get_by_label("Link do ato")).to_have_value(ACT_URL)

    release.set()
    read.click()
    expect(page.get_by_text("Confira antes de gravar")).to_be_visible()
    assert utes == []


def test_ute_form_offers_the_registered_entity(page: Page, utes: list) -> None:
    """O documento já cadastrado barra o envio até a pessoa usar a entidade."""
    choose_work_event(page, 5)
    page.goto("/cadastro/ute")

    page.locator("#entidade-cadastrar").click()
    page.get_by_label("Pessoa Jurídica").check()
    page.locator("#entidade-documento").fill(GLOBO["CO_DOCUMENTO"])
    page.locator("#entidade-nome").fill("Outro nome")
    page.locator("#ute-inicio").fill("2026-01-28")
    page.locator("#ute-fim").fill("2026-02-25")
    add_frequency(page, "467.15", "12,5")
    expect(page.locator("#entidade-existente")).to_be_visible()
    page.get_by_role("button", name="Gravar UTE").click()
    page.get_by_role("button", name="Usar esta entidade").click()
    page.get_by_role("button", name="Gravar UTE").click()
    page.wait_for_url("**/consulta/ute/9")

    assert [ute.entity.id for ute in utes] == [GLOBO["ID_ENTIDADE"]]


# --- Tickets ---


def test_ticket_form_shows_checked_fiscal(
    page: Page, monkeypatch: pytest.MonkeyPatch, sign_in
) -> None:
    """As caixas do ticket aparecem marcadas ou não, apesar do tema, e são enviadas."""
    opened: list = []
    domains = {"priorities": {"MEDIA": "Média"}, "record_statuses": {}}
    domains |= {"identifications": {}, "issue_types": {}}
    records = {"emissions": [], "issues": []}
    monkeypatch.setattr(EventHandler, "list_team", lambda *_: TICKET_TEAM)
    monkeypatch.setattr(TicketHandler, "list_domains", lambda _: domains)
    monkeypatch.setattr(TicketHandler, "list_records", lambda *_: records)
    monkeypatch.setattr(TicketHandler, "get_ticket", lambda *_: None)
    monkeypatch.setattr(
        TicketHandler,
        "open_ticket",
        lambda _, ticket, author_id, automatic: opened.append(ticket) or 1,
    )
    sign_in(
        "fiscal", {5: False}, [{"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}], FISCAL_ID
    )
    choose_work_event(page, 5)
    page.goto("/tickets/novo")

    expect(page.get_by_label("Eric")).to_be_checked()
    daniel = page.get_by_label("Daniel")
    expect(daniel).not_to_be_checked()
    assert daniel.evaluate("box => getComputedStyle(box).appearance") == "auto"

    daniel.check()
    page.get_by_label("Descrição").fill("Ruído no palco")
    page.get_by_role("button", name="Abrir ticket").click()
    page.wait_for_url("**/tickets/1")
    assert [item.fiscal_id for item in opened[0].fiscais] == [7, FISCAL_ID]
