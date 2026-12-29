"""Testes da UTE: leitura do ato, cadastro, consulta e comparação."""

import re
from contextlib import nullcontext
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from psycopg import OperationalError
from psycopg.errors import CheckViolation

from src.modules.common.models import Entity
from src.modules.events.event_handler import EventHandler
from src.modules.events.models import EventGroup
from src.modules.utes import ute_registration
from src.modules.utes.act_reader import ActReader
from src.modules.utes.models import (
    Ute,
    UteError,
    UteFormData,
    UteFrequency,
    UteStation,
)
from src.modules.utes.ute_handler import UteHandler
from src.modules.utes.ute_matching import find_authorized
from src.modules.utes.ute_registration import UteRegistration
from src.utils import sei_api

FISCAL_ID = 42
ACT_URL = "https://sei.anatel.gov.br/sei/modulos/pesquisa/doc.php?id=8-74Kn"
PROFILES = [
    {"CO_PERFIL": "PJ", "DE_PERFIL": "Pessoa Jurídica"},
    {"CO_PERFIL": "PF", "DE_PERFIL": "Pessoa Física"},
]
MUNICIPALITIES = [
    {"CO_MUNICIPIO_IBGE": 3303302, "NO_MUNICIPIO": "Niterói", "SG_UF": "RJ"},
    {"CO_MUNICIPIO_IBGE": 3304557, "NO_MUNICIPIO": "Rio de Janeiro", "SG_UF": "RJ"},
]
ENTITY = {
    "ID_ENTIDADE": 8,
    "CO_PERFIL": "PJ",
    "NO_ENTIDADE": "Vtx",
    "CO_DOCUMENTO": "46077354000135",
}
EVENT = {"ID_EVENTO": 5, "NO_EVENTO": "Carnaval", "ID_GRUPO_EVENTO": 3}


# --- Leitura do ato ---


def frequency_row(
    station: int, frequency: str, bandwidth: str, value: str = "28,07"
) -> str:
    """Linha da tabela de frequências, com as colunas do ato."""
    cells = (station, frequency, "25", bandwidth, "1", "25,00 (W)", "6,00", value)
    return f"<tr>{''.join(f'<td><p>{cell}</p></td>' for cell in cells)}<td>{value}</td></tr>"


def act_html(rows: str, total: str, **parts: str) -> str:
    """Ato no modelo publicado pela Anatel; `parts` troca um dos trechos."""
    texts = {
        "act": "Ato nº 665, de 17 de janeiro de 2026",
        "process": "CONSIDERANDO os autos do processo nº 53500.000854/2026-69,",
        "entity": "Art 1º Autorizar Vtx Digital Ltda, CNPJ nº 46.077.354/0001-35, a",
        "station": "a) Estação 1 : Rua Sapucaí, s/n - lado par - Rio de Janeiro/RJ - "
        "Coord.: Lat.22S544100 / Long.43W114800",
        "period": "II - Período: 28 de Janeiro de 2026 a 25 de Fevereiro de 2026",
        **parts,
    }
    body = "".join(f"<p>{text}</p>" for text in texts.values())
    return (
        f"<html><style>p {{}}</style>{body}<table><tr><td>Estação</td></tr>{rows}"
        f"<tr><td>Valor Total(R$)</td><td>{total}</td><td>{total}</td></tr></table>"
        "<p>Referência: Processo nº 53500.000854/2026-69</p><p>SEI nº 15052828</p>"
    )


ROWS = frequency_row(1, "467,15000 (MHz)", "12,50000 (kHz)") + frequency_row(
    1, "5.786,00000 (MHz)", "40,00000 (MHz)"
)


def test_reader_fills_the_form() -> None:
    """O ato no modelo conhecido preenche tudo, com unidades e coordenadas convertidas."""
    reading = ActReader().read(act_html(ROWS, "56.14"))

    assert reading.warnings == ()
    assert reading.is_total_checked
    assert reading.frequency_count == 2
    assert reading.data == UteFormData(
        act_number="665",
        act_date="2026-01-17",
        process_code="53500.000854/2026-69",
        sei_document_code="15052828",
        start_date="2026-01-28",
        end_date="2026-02-25",
        entity_profile_code="PJ",
        entity_name="Vtx Digital Ltda",
        entity_document_code="46.077.354/0001-35",
        station_numbers=["1"],
        station_locations=["Rua Sapucaí, s/n - lado par"],
        station_municipalities=["Rio de Janeiro/RJ"],
        station_latitudes=["-22.911389"],
        station_longitudes=["-43.196667"],
        station_frequencies=["467,15 / 12,5\n5786 / 40000"],
    )


def test_reader_leaves_repeated_rows_out() -> None:
    """A linha repetida conta na soma do ato, mas não vira outra frequência."""
    row = frequency_row(1, "467,15000 (MHz)", "12,50000 (kHz)")

    reading = ActReader().read(act_html(row * 2, "56.14"))

    assert (reading.frequency_count, reading.repeated_count) == (1, 1)
    assert reading.is_total_checked


@pytest.mark.parametrize(
    ("rows", "total", "parts", "warning"),
    [
        (ROWS, "84.21", {}, "não confere com o total"),
        (
            ROWS + frequency_row(1, "467,2 (MHz)", "12,5 (bit)"),
            "84.21",
            {},
            r"1 linha\(s\) da tabela",
        ),
        (ROWS, "56.14", {"act": "Ato"}, "número e a data do ato"),
        (ROWS, "56.14", {"entity": "Outorga"}, "entidade autorizada"),
        (
            ROWS,
            "56.14",
            {"period": "Período: 31 de Fevereiro de 2026 a 1 de Março de 2026"},
            "período autorizado",
        ),
        (ROWS, "56.14", {"station": ""}, r"não traz o local da\(s\) estação\(ões\) 1"),
        (
            ROWS,
            "56.14",
            {"station": "a) Estação 1 : Rua Sapucaí"},
            r"local de 1 estação\(ões\) não foi entendido",
        ),
    ],
)
def test_reader_warns_about_what_it_did_not_understand(
    rows: str, total: str, parts: dict, warning: str
) -> None:
    """O que falta no ato vira aviso, nunca um valor inventado."""
    reading = ActReader().read(act_html(rows, total, **parts))

    assert any(re.search(warning, text) for text in reading.warnings)


def test_reader_refuses_other_documents() -> None:
    """Um documento sem a tabela de frequências não preenche o formulário."""
    with pytest.raises(UteError, match="Não reconheci a tabela"):
        ActReader().read("<p>Despacho decisório</p>")


# --- Acesso ao SEI ---


@pytest.mark.parametrize(
    "url",
    [
        "http://sei.anatel.gov.br/x",
        "https://sei.anatel.gov.br.evil.test/x",
        "https://user@sei.anatel.gov.br/x",
        "https://sei.anatel.gov.br:8443/x",
        "https://127.0.0.1/x",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ],
)
def test_only_sei_addresses_are_fetched(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    """O servidor não acessa outro endereço a pedido do usuário."""
    client = Mock()
    monkeypatch.setattr(sei_api, "_create_client", client)

    with pytest.raises(ValueError, match="não é do SEI"):
        sei_api.fetch_document(url)

    client.assert_not_called()


def sei_response(body: bytes, content_type: str) -> Mock:
    """Cliente cuja resposta traz o corpo e o tipo pedidos."""
    response = BytesIO(body)
    response.headers = {"Content-Type": content_type}
    return Mock(open=Mock(return_value=response))


def test_document_is_decoded_as_declared(monkeypatch: pytest.MonkeyPatch) -> None:
    """A página do SEI vem em ISO-8859-1 e mantém os acentos."""
    page = '<meta content="text/html; charset=iso-8859-1"><p>Estação</p>'
    client = sei_response(page.encode("iso-8859-1"), "text/html")
    monkeypatch.setattr(sei_api, "_create_client", lambda: client)

    assert "Estação" in sei_api.fetch_document(ACT_URL)


@pytest.mark.parametrize(
    "client",
    [
        Mock(open=Mock(side_effect=OSError("fora do ar"))),
        sei_response(b"%PDF-1.7", "application/pdf"),
        sei_response(b"a" * (sei_api.MAX_DOCUMENT_BYTES + 1), "text/html"),
    ],
    ids=["offline", "pdf", "too_big"],
)
def test_unusable_answers_are_refused(
    monkeypatch: pytest.MonkeyPatch, client: Mock
) -> None:
    """Falha, outro tipo de arquivo e página enorme viram o mesmo erro tratado."""
    monkeypatch.setattr(sei_api, "_create_client", lambda: client)

    with pytest.raises(RuntimeError):
        sei_api.fetch_document(ACT_URL)


# --- Regras do cadastro ---

VALID_FORM = {
    "act_url": ACT_URL,
    "act_number": "665",
    "act_date": "2026-01-17",
    "process_code": "53500.000854/2026-69",
    "sei_document_code": "15052828",
    "start_date": "2026-01-28",
    "end_date": "2026-02-25",
    "scope": "evento",
    "entity_profile_code": "PJ",
    "entity_name": "Vtx Digital Ltda",
    "entity_document_code": "46.077.354/0001-35",
    "station_numbers": ["1", "2"],
    "station_locations": ["Rua Sapucaí", ""],
    "station_municipalities": ["rio de janeiro / rj", ""],
    "station_latitudes": ["-22,911389", ""],
    "station_longitudes": ["-43.196667", ""],
    "station_frequencies": [
        "467,15 / 12,5\r\n467.15 12.5\r\n\r\n5786;40000",
        "450 / 25",
    ],
}


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Ute, int]]:
    """Substitui as leituras e a gravação; devolve o que seria gravado."""
    records: list[tuple[Ute, int]] = []
    monkeypatch.setattr(UteHandler, "list_profiles", lambda _: PROFILES)
    monkeypatch.setattr(
        UteHandler, "list_state_municipalities", lambda *_: MUNICIPALITIES
    )
    monkeypatch.setattr(UteHandler, "get_entity_by_document", lambda *_: None)
    monkeypatch.setattr(UteHandler, "list_ute_records", lambda *_: ([], []))
    monkeypatch.setattr(
        UteHandler, "insert_ute", lambda _, *record: records.append(record) or 9
    )
    return records


def register(event: dict | None = None, **changes: object) -> int:
    """Cadastra o formulário válido com as mudanças pedidas."""
    data = UteFormData(**{**VALID_FORM, **changes})
    return UteRegistration().register(data, event or EVENT, PROFILES, FISCAL_ID)


def test_register_builds_the_ute(saved: list) -> None:
    """Os textos do formulário viram a UTE do evento, com as linhas repetidas unidas."""
    assert register() == 9

    ((ute, author_id),) = saved
    assert author_id == FISCAL_ID
    assert ute == Ute(
        entity=Entity("PJ", "Vtx Digital Ltda", "46077354000135"),
        start_date=date(2026, 1, 28),
        end_date=date(2026, 2, 25),
        stations=(
            UteStation(
                1,
                (
                    UteFrequency(Decimal("467.15"), Decimal("12.5")),
                    UteFrequency(Decimal(5786), Decimal(40000)),
                ),
                "Rua Sapucaí",
                3304557,
                Decimal("-22.911389"),
                Decimal("-43.196667"),
            ),
            UteStation(2, (UteFrequency(Decimal(450), Decimal(25)),)),
        ),
        event_id=5,
        act_number=665,
        act_date=date(2026, 1, 17),
        process_code="53500.000854/2026-69",
        sei_document_code="15052828",
        act_url=ACT_URL,
    )


def test_register_for_the_group(saved: list) -> None:
    """A UTE do grupo não fica presa ao evento em que foi cadastrada."""
    register(scope="grupo")

    assert (saved[0][0].event_id, saved[0][0].event_group_id) == (None, 3)


def test_register_uses_the_chosen_entity(
    monkeypatch: pytest.MonkeyPatch, saved: list
) -> None:
    """A entidade escolhida na busca é a do banco; o que foi digitado não vale."""
    monkeypatch.setattr(UteHandler, "get_entity", lambda *_: ENTITY)

    register(entity_id="8")

    assert saved[0][0].entity == Entity("PJ", "Vtx", "46077354000135", 8)


def test_register_refuses_to_duplicate_an_entity(
    monkeypatch: pytest.MonkeyPatch, saved: list
) -> None:
    """Uma entidade nova com o documento de outra não é gravada."""
    monkeypatch.setattr(UteHandler, "get_entity_by_document", lambda *_: ENTITY)

    with pytest.raises(UteError, match="já pertence à entidade Vtx"):
        register()

    assert saved == []


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"act_url": "https://example.test/ato"}, "deve ser do SEI"),
        ({"act_url": "javascript:alert(1)"}, "deve ser do SEI"),
        ({"act_number": ""}, "Informe o número do ato"),
        ({"act_number": "12-A"}, "Informe o número do ato"),
        ({"act_date": ""}, "Informe a data do ato"),
        ({"entity_document_code": ""}, "Informe o CNPJ"),
        ({"entity_name": " "}, "Informe o nome ou a razão social"),
        ({"start_date": ""}, "Informe o início"),
        ({"end_date": "2026-01-01"}, "não pode ser anterior ao início"),
        ({"scope": "todos"}, "Escolha onde a UTE vale"),
        ({"station_locations": ["Rua"]}, "chegaram incompletas"),
        ({"station_numbers": ["1", "1"]}, "o número foi usado duas vezes"),
        ({"station_numbers": ["1", "x"]}, "Informe o número de cada estação"),
        ({"station_latitudes": ["", ""]}, "Estação 1: informe a latitude"),
        ({"station_latitudes": ["-95", ""]}, "coordenadas válidas"),
        ({"station_municipalities": ["Atlântida/RJ", ""]}, "Atlântida/RJ não foi"),
        ({"station_municipalities": ["Niterói", ""]}, "Niterói não foi encontrado"),
        ({"station_frequencies": ["467,15", "450 / 25"]}, "não entendi a linha"),
        ({"station_frequencies": ["0 / 12", "450 / 25"]}, "não entendi a linha"),
        ({"station_frequencies": [" ", "450 / 25"]}, "ao menos uma frequência"),
    ],
)
def test_register_refuses_invalid_data(
    saved: list, changes: dict, message: str
) -> None:
    """Cada regra tem a própria mensagem, e nada é gravado."""
    with pytest.raises(UteError, match=message):
        register(**changes)

    assert saved == []


def test_register_needs_a_station(saved: list) -> None:
    """Uma UTE sem estação não autoriza nada e é recusada."""
    empty = {name: [] for name in VALID_FORM if name.startswith("station_")}

    with pytest.raises(UteError, match="ao menos uma estação"):
        register(**empty)

    assert saved == []


def test_group_scope_needs_a_group(saved: list) -> None:
    """Um evento avulso não cadastra UTE para grupo."""
    with pytest.raises(UteError, match="não pertence a um grupo"):
        register({**EVENT, "ID_GRUPO_EVENTO": None}, scope="grupo")

    assert saved == []


@pytest.mark.parametrize(
    ("failure", "message", "unavailable"),
    [
        (CheckViolation(), "formato esperado", False),
        (OperationalError(), "Não foi possível acessar", True),
    ],
)
def test_database_failure_is_explained(
    monkeypatch: pytest.MonkeyPatch,
    saved: list,
    failure: Exception,
    message: str,
    unavailable: bool,
) -> None:
    """A recusa do banco vira mensagem, com a distinção do que o usuário corrige."""
    monkeypatch.setattr(UteHandler, "insert_ute", Mock(side_effect=failure))

    with pytest.raises(UteError, match=message) as caught:
        register()

    assert caught.value.unavailable is unavailable


# --- Handler ---


def test_insert_gives_children_the_parent_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """As estações levam o ID da UTE; as frequências, o da estação delas."""
    inserted = Mock(
        side_effect=[{"ID_UTE": 9}, {"ID_UTE_ESTACAO": 21}, {"ID_UTE_ESTACAO": 22}]
    )
    batch = Mock()
    monkeypatch.setattr(UteHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(UteHandler, "save_entity", lambda *_: 8)
    monkeypatch.setattr(UteHandler, "_insert_row", inserted)
    monkeypatch.setattr(UteHandler, "_insert_batch", batch)
    first = UteFrequency(Decimal(450), Decimal(25))
    second = UteFrequency(Decimal(460), Decimal(25))
    ute = Ute(
        Entity("PJ", "Vtx"),
        date(2026, 1, 1),
        date(2026, 1, 2),
        (UteStation(1, (first,)), UteStation(2, (second,))),
        event_id=5,
    )

    assert UteHandler().insert_ute(ute, FISCAL_ID) == 9

    table, columns = inserted.call_args_list[0].args
    assert (table, columns["ID_ENTIDADE"], columns["ID_FISCAL"]) == ("TB_UTE", 8, 42)
    assert [call.args[1]["ID_UTE"] for call in inserted.call_args_list[1:]] == [9, 9]
    batch.assert_called_once_with(
        "TB_UTE_FREQUENCIA", [first.columns(21), second.columns(22)]
    )


def test_update_replaces_stations_and_keeps_the_author(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Editar apaga as estações antigas antes das novas e não troca quem cadastrou."""
    calls = Mock()
    calls.update.return_value = 1
    calls.insert.return_value = {"ID_UTE_ESTACAO": 31}
    monkeypatch.setattr(UteHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(UteHandler, "save_entity", lambda *_: 8)
    monkeypatch.setattr(
        UteHandler, "_select_batch", lambda *_, **__: [{"ID_UTE_ESTACAO": 21}]
    )
    monkeypatch.setattr(UteHandler, "_update_row", calls.update)
    monkeypatch.setattr(UteHandler, "_delete_batch", calls.delete)
    monkeypatch.setattr(UteHandler, "_insert_row", calls.insert)
    monkeypatch.setattr(UteHandler, "_insert_batch", calls.insert_batch)
    station = UteStation(1, (UteFrequency(Decimal(450), Decimal(25)),))
    days = (date(2026, 1, 1), date(2026, 1, 2))

    ute = Ute(Entity("PJ", "Vtx"), *days, (station,), event_id=5)
    assert UteHandler().update_ute(9, ute) is True

    assert [call[0] for call in calls.mock_calls] == [
        "update",
        "delete",
        "delete",
        "insert",
        "insert_batch",
    ]
    assert "ID_FISCAL" not in calls.update.call_args.args[1]
    assert calls.delete.call_args_list[0].args[1] == {"ID_UTE_ESTACAO__in": [21]}


# --- Comparação ---


def frequency(mhz: str, khz: str) -> dict:
    """Linha de TB_UTE_FREQUENCIA."""
    return {"VR_FREQUENCIA_MHZ": Decimal(mhz), "VR_BW_KHZ": Decimal(khz)}


def ute_row(ute_id: int = 9, *frequencies: dict, **columns: object) -> dict:
    """UTE do evento 5 com uma estação no Rio, como o handler a devolve."""
    return {
        "ID_UTE": ute_id,
        "ID_EVENTO": 5,
        "ID_GRUPO_EVENTO": None,
        "ID_ENTIDADE": 8,
        "NO_ENTIDADE": "Vtx Digital",
        "CO_DOCUMENTO": "46077354000135",
        "NU_ATO": 665,
        "DT_ATO": date(2026, 1, 17),
        "CO_PROCESSO": "53500.000854/2026-69",
        "CO_DOCUMENTO_SEI": "15052828",
        "ED_ATO": ACT_URL,
        "DT_INICIO": date(2026, 1, 28),
        "DT_FIM": date(2026, 2, 25),
        "TX_OBSERVACAO": None,
        "ID_FISCAL": FISCAL_ID,
        "DH_CRIACAO": datetime(2026, 1, 20, 12, 0, tzinfo=UTC),
        "ESTACOES": [
            {
                "NU_ESTACAO": 1,
                "DE_LOCAL": "Sambódromo",
                "CO_MUNICIPIO_IBGE": 3304557,
                "VR_LATITUDE": Decimal("-22.911389"),
                "VR_LONGITUDE": Decimal("-43.196667"),
                "MUNICIPIO": "Rio de Janeiro/RJ",
                "FREQUENCIAS": list(frequencies) or [frequency("467.15000", "12.5")],
            }
        ],
        **columns,
    }


@pytest.mark.parametrize(
    ("mhz", "khz", "is_found"),
    [
        ("467.15", "0", True),
        ("467.15625", "0", True),  # borda da faixa autorizada
        ("467.157", "0", False),
        ("467.16", "12.5", True),  # as duas larguras se tocam
        ("467.17", "12.5", False),
    ],
)
def test_search_considers_both_bandwidths(mhz: str, khz: str, is_found: bool) -> None:
    """A autorização aparece quando a faixa dela encosta na da emissão."""
    found = find_authorized([ute_row()], Decimal(mhz), Decimal(khz))

    assert bool(found) is is_found


def test_search_marks_and_orders_divergences() -> None:
    """Fora do prazo ou em outro município a autorização aparece, mas depois."""
    expired = ute_row(1, DT_INICIO=date(2025, 1, 1), DT_FIM=date(2025, 1, 2))
    valid = ute_row(2)

    found = find_authorized(
        [expired, valid], Decimal("467.15"), on_date=date(2026, 2, 25)
    )
    elsewhere = find_authorized([valid], Decimal("467.15"), municipality_code=3303302)

    assert [item.ute["ID_UTE"] for item in found] == [2, 1]
    assert [item.is_in_period for item in found] == [True, False]
    assert found[0].is_same_municipality is None
    assert elsewhere[0].is_same_municipality is False


# --- Rotas ---


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, sign_in, saved: list) -> TestClient:
    """Fiscal da equipe do evento 5, já escolhido; a UTE 9 está cadastrada."""
    return work_client(monkeypatch, sign_in, is_coordinator=False)


@pytest.fixture
def coordinator(monkeypatch: pytest.MonkeyPatch, sign_in, saved: list) -> TestClient:
    """Coordenador do evento 5, já escolhido; a UTE 9 está cadastrada."""
    return work_client(monkeypatch, sign_in, is_coordinator=True)


def work_client(
    monkeypatch: pytest.MonkeyPatch, sign_in, *, is_coordinator: bool
) -> TestClient:
    """Cliente com o evento 5 escolhido e as leituras substituídas."""
    monkeypatch.setattr(EventHandler, "get_event", lambda *_: EVENT)
    monkeypatch.setattr(
        EventHandler, "get_event_group", lambda *_: EventGroup(3, "Copa")
    )
    monkeypatch.setattr(UteHandler, "list_utes", lambda *_: [ute_row()])
    client = sign_in("fiscal", {5: is_coordinator}, [EVENT], FISCAL_ID)
    client.post("/contexto", data={"event_id": 5}, follow_redirects=False)
    return client


def test_reading_fills_the_page_without_saving(
    monkeypatch: pytest.MonkeyPatch, client: TestClient, saved: list
) -> None:
    """Ler o ato só preenche o formulário: gravar depende da aprovação."""
    monkeypatch.setattr(
        ute_registration, "fetch_document", lambda _: act_html(ROWS, "56.14")
    )

    page = HtmlPage(
        client.post("/cadastro/ute/leitura", data={"act_url": ACT_URL}).text
    )

    assert "Li 2 frequência(s) em 1 estação(ões)" in page.text
    assert "confere com o total do ato" in page.text
    assert page.fields["entity_name"] == ["Vtx Digital Ltda"]
    assert page.fields["station_frequencies"][0] == "467,15 / 12,5\n5786 / 40000"
    assert "ainda não está cadastrada" in page.text
    assert "Aprovar e gravar" in page.buttons
    assert saved == []


def test_reading_chooses_the_registered_entity(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    """A entidade do ato que já existe vem escolhida, com o nome do cadastro."""
    monkeypatch.setattr(
        ute_registration, "fetch_document", lambda _: act_html(ROWS, "56.14")
    )
    monkeypatch.setattr(UteHandler, "get_entity_by_document", lambda *_: ENTITY)
    monkeypatch.setattr(UteHandler, "get_entity", lambda *_: ENTITY)

    page = HtmlPage(
        client.post("/cadastro/ute/leitura", data={"act_url": ACT_URL}).text
    )

    assert page.fields["entity_id"] == ["8"]
    assert "Vtx já está cadastrada" in page.text
    assert "No ato, o nome é Vtx Digital Ltda" in page.text


@pytest.mark.parametrize(
    ("failure", "status", "message"),
    [
        (RuntimeError(), 503, "Não foi possível abrir o ato no SEI"),
        (None, 400, "Não reconheci a tabela"),
    ],
)
def test_failed_reading_leaves_the_form_available(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    failure: Exception | None,
    status: int,
    message: str,
) -> None:
    """Sem a leitura, a pessoa ainda cadastra à mão, com o link já digitado."""
    monkeypatch.setattr(
        ute_registration,
        "fetch_document",
        Mock(side_effect=failure, return_value="<p>Outro documento</p>"),
    )

    response = client.post("/cadastro/ute/leitura", data={"act_url": ACT_URL})

    page = HtmlPage(response.text)
    assert response.status_code == status
    assert message in page.text
    assert page.fields["act_url"][0] == ACT_URL
    assert "Gravar UTE" in page.buttons


def test_save_opens_the_new_ute(client: TestClient, saved: list) -> None:
    """A UTE gravada abre na consulta."""
    response = client.post("/cadastro/ute", data=VALID_FORM, follow_redirects=False)

    assert response.status_code == 303
    assert str(response.next_request.url.path) == "/consulta/ute/9"
    assert len(saved) == 1


def test_refused_save_keeps_what_was_typed(client: TestClient, saved: list) -> None:
    """Com erro, o formulário volta com a mensagem e os valores digitados."""
    response = client.post(
        "/cadastro/ute", data={**VALID_FORM, "end_date": "2026-01-01"}
    )

    page = HtmlPage(response.text)
    assert response.status_code == 400
    assert "não pode ser anterior ao início" in page.text
    assert page.fields["station_locations"][:2] == ["Rua Sapucaí", ""]
    assert saved == []


def test_group_scope_is_offered_to_the_coordinator(
    coordinator: TestClient, saved: list
) -> None:
    """O coordenador escolhe entre o evento e o grupo dele."""
    page = HtmlPage(coordinator.get("/cadastro/ute").text)
    assert "Todos os eventos do grupo Copa" in page.text

    coordinator.post("/cadastro/ute", data={**VALID_FORM, "scope": "grupo"})
    assert saved[0][0].event_group_id == 3


def test_query_lists_and_searches(client: TestClient) -> None:
    """A lista mostra as UTEs, e a busca diz quem usa a frequência."""
    page = HtmlPage(client.get("/consulta/ute").text)
    assert "Vtx Digital" in page.text and "Ato 665/2026" in page.text
    assert "/consulta/ute/9" in page.links

    found = HtmlPage(client.get("/consulta/ute?frequency=467,15").text)
    assert "1 autorização(ões) tocam 467,15 MHz" in found.text
    assert "Sambódromo · Rio de Janeiro/RJ" in found.text

    absent = HtmlPage(client.get("/consulta/ute?frequency=100").text)
    assert "Nenhuma UTE deste evento autoriza 100 MHz" in absent.text

    invalid = HtmlPage(client.get("/consulta/ute?frequency=abc").text)
    assert "Informe a frequência em MHz" in invalid.text


def test_outsider_reads_but_does_not_edit(client: TestClient, sign_in) -> None:
    """Quem não é da equipe abre a UTE, sem editar nem excluir."""
    outsider = sign_in("fiscal", {}, [EVENT], FISCAL_ID)
    outsider.post("/contexto", data={"event_id": 5}, follow_redirects=False)

    assert "/consulta/ute/9" in HtmlPage(outsider.get("/consulta/ute").text).links
    page = HtmlPage(outsider.get("/consulta/ute/9?edit=1").text)
    assert "467,15 MHz" in page.text and "Somente leitura" in page.text
    assert "Editar UTE" not in page.link_targets
    assert not {"Excluir UTE", "Salvar alterações"} & set(page.buttons)


def test_detail_shows_the_act_and_the_frequencies(client: TestClient) -> None:
    """O detalhe traz o ato, com o link do SEI, e as frequências de cada estação."""
    page = HtmlPage(client.get("/consulta/ute/9").text)

    assert "665, de 17/01/2026" in page.text
    assert "467,15 MHz 12,5 kHz" in page.text
    # HtmlPage guarda só o caminho dos links.
    assert page.link_targets["15052828"] == ACT_URL.removeprefix(
        "https://sei.anatel.gov.br"
    )
    assert "Excluir UTE" not in page.buttons


def test_ute_of_another_event_is_not_found(client: TestClient) -> None:
    """Uma UTE que não vale no evento de trabalho não é aberta."""
    assert client.get("/consulta/ute/10").status_code == 404


@pytest.fixture
def updated(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Substitui a gravação das alterações; a entidade 8 é a da UTE."""
    update = Mock(return_value=True)
    monkeypatch.setattr(UteHandler, "update_ute", update)
    monkeypatch.setattr(UteHandler, "get_entity", lambda *_: ENTITY)
    return update


def test_team_edits_the_ute_of_the_event(client: TestClient, updated: Mock) -> None:
    """O formulário abre com o que está gravado, e enviá-lo de volta nada muda."""
    page = HtmlPage(client.get("/consulta/ute/9?edit=1").text)
    names = {name for name in UteFormData.model_fields if name in page.fields}
    # O modelo de estação da página não é enviado pelo navegador.
    data = {name: page.fields[name][0] for name in names}
    data["scope"] = "evento"
    assert data["station_frequencies"] == "467,15 / 12,5"

    response = client.post("/consulta/ute/9", data=data, follow_redirects=False)

    assert response.headers["location"] == "9"
    ute_id, ute = updated.call_args.args
    assert (ute_id, ute.entity.id, ute.event_id) == (9, 8, 5)
    assert (ute.act_number, ute.act_date) == (665, date(2026, 1, 17))
    assert ute.stations == (
        UteStation(
            1,
            (UteFrequency(Decimal("467.15"), Decimal("12.5")),),
            "Sambódromo",
            3304557,
            Decimal("-22.911389"),
            Decimal("-43.196667"),
        ),
    )


def test_refused_edit_keeps_what_was_typed(client: TestClient, updated: Mock) -> None:
    """Com erro, a edição volta aberta, com a mensagem e os valores digitados."""
    response = client.post("/consulta/ute/9", data={**VALID_FORM, "end_date": ""})

    page = HtmlPage(response.text)
    assert response.status_code == 400
    assert "Informe o fim do período" in page.text
    assert page.fields["station_locations"][0] == "Rua Sapucaí"
    updated.assert_not_called()


@pytest.mark.parametrize(
    ("group_id", "scope"), [(3, "evento"), (None, "grupo")], ids=["was", "becomes"]
)
def test_team_does_not_edit_the_ute_of_the_group(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    updated: Mock,
    group_id: int | None,
    scope: str,
) -> None:
    """A UTE que é ou passaria a ser do grupo só é alterada pelo coordenador."""
    row = ute_row(ID_EVENTO=None if group_id else 5, ID_GRUPO_EVENTO=group_id)
    monkeypatch.setattr(UteHandler, "list_utes", lambda *_: [row])

    response = client.post("/consulta/ute/9", data={**VALID_FORM, "scope": scope})

    assert response.status_code == 403
    updated.assert_not_called()


def test_group_ute_used_elsewhere_stays_in_the_group(
    monkeypatch: pytest.MonkeyPatch, coordinator: TestClient, updated: Mock
) -> None:
    """Restringir ao evento deixaria sem UTE o registro de outro evento."""
    row = ute_row(ID_EVENTO=None, ID_GRUPO_EVENTO=3)
    records = ([{"ID_TESTE_ETIQUETAGEM": 4, "ID_EVENTO": 6}], [])
    monkeypatch.setattr(UteHandler, "list_utes", lambda *_: [row])
    monkeypatch.setattr(UteHandler, "list_ute_records", lambda *_: records)

    response = coordinator.post("/consulta/ute/9", data=VALID_FORM)
    assert response.status_code == 400
    assert "Outros eventos do grupo têm registros" in response.text
    updated.assert_not_called()

    coordinator.post("/consulta/ute/9", data={**VALID_FORM, "scope": "grupo"})
    updated.assert_called_once()


def test_ute_in_use_is_not_deleted(
    monkeypatch: pytest.MonkeyPatch, coordinator: TestClient
) -> None:
    """A UTE indicada mostra onde está, e a exclusão é recusada."""
    records = (
        [{"ID_TESTE_ETIQUETAGEM": 4, "ID_EVENTO": 5}],
        [{"ID_EMISSAO_SUSPEITA": 7, "ID_EVENTO": 6}],
    )
    delete = Mock()
    monkeypatch.setattr(UteHandler, "list_ute_records", lambda *_: records)
    monkeypatch.setattr(UteHandler, "delete_ute", delete)

    page = HtmlPage(coordinator.get("/consulta/ute/9").text)
    assert page.link_targets["Teste 4"] == "/consulta/teste-e-etiquetagem/4"
    assert "1 em outros eventos do grupo" in page.text
    assert "/consulta/ute/9/excluir" not in page.forms

    assert coordinator.post("/consulta/ute/9/excluir").status_code == 409
    delete.assert_not_called()


def test_coordinator_deletes_a_ute(
    monkeypatch: pytest.MonkeyPatch, coordinator: TestClient
) -> None:
    """O coordenador exclui a UTE e volta à lista."""
    delete = Mock(return_value=True)
    monkeypatch.setattr(UteHandler, "delete_ute", delete)

    response = coordinator.post("/consulta/ute/9/excluir", follow_redirects=False)

    assert str(response.next_request.url.path) == "/consulta/ute"
    delete.assert_called_once_with(9)
