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
from io import BytesIO
from unittest.mock import Mock

import pytest
import uvicorn
from conftest import IDENTITY
from PIL import Image
from playwright.sync_api import Browser, Page, expect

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
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch, TaggingFiscal, TaggingLabel
from src.modules.tagging.tagging_handler import TaggingHandler
from src.utils.efiscaliza_api import InspectionAction
from src.web.events import router as events_router

FISCAL_ID = 42
# Linhas devolvidas por cada método list_* do TaggingHandler.
TAGGING_OPTIONS = {
    "list_profiles": [
        {"CO_PERFIL": "PJ", "DE_PERFIL": "Pessoa Jurídica"},
        {"CO_PERFIL": "PF", "DE_PERFIL": "Pessoa Física"},
    ],
    "list_licenses": [{"CO_LICENCA": "OUTORGADO", "DE_LICENCA": "Outorgado"}],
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
    page.get_by_label("Pessoa Jurídica").check()
    page.fill("#entidade-nome", "Rádio Teste Ltda")
    page.fill("#entidade-documento", "11.222.333/0001-81")

    page.fill("#responsavel-nome", "João da Silva")
    page.fill("#responsavel-documento", "529.982.247-25")
    page.fill("#responsavel-email", "joao@example.test")
    page.click("#responsavel-adicionar")
    expect(page.locator("#responsaveis-lista")).to_contain_text("João da Silva")

    page.select_option("#tipo-equipamento", "RADIO")
    page.fill("#quantidade-equipamento", "2")
    page.get_by_label("Outorgado").check()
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
        test.permission_code,
        test.notes,
    ) == ("RADIO", 2, True, "01234-20-01234", "OUTORGADO", "TODOS", "Rádio reserva")
    assert test.labels == (TaggingLabel("00001", 1), TaggingLabel("00002", 1))
    assert test.frequencies == (
        EmittedFrequency(Decimal("433.9251234"), Decimal("12.5"), 1),
    )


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
    monkeypatch.setattr(TaggingHandler, "find_entities", lambda self, term: [GLOBO])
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
    records: list = []

    def insert(self, emission):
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
    expect(page.locator("#emissao-municipio")).to_have_value("3304557")
    expect(page.locator("#emissao-municipio-status")).to_contain_text(
        "Rio de Janeiro/RJ"
    )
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


def test_emission_form_uses_found_entity(page: Page, emission: list) -> None:
    """A entidade buscada vale para a emissão, que então exige um responsável."""
    choose_work_event(page, 5)
    page.goto("/cadastro/emissao-suspeita")

    fill_emission(page)
    page.fill("#entidade-busca", "Globo")
    page.get_by_role("button", name="Usar Globo Comunicação").click()
    expect(page.locator("#entidade-escolhida")).to_contain_text("Globo Comunicação")

    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.locator("#responsavel-erro")).to_have_text(
        "Informe ao menos um responsável pela entidade."
    )
    assert emission == []

    page.fill("#responsavel-nome", "João da Silva")
    page.fill("#responsavel-documento", "529.982.247-25")
    page.click("#responsavel-adicionar")
    page.get_by_role("button", name="Salvar emissão").click()
    expect(page.get_by_text("Emissão cadastrada")).to_be_visible()

    (saved,) = emission
    assert saved.entity.id == 3
    assert saved.responsibles == (Responsible("João da Silva", "52998224725"),)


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
