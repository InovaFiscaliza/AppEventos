"""Substitutos de handlers e dados dos três registros: teste, emissão e incidente."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.infra.db_handler import DbRow
from src.modules.common.record_handler import RecordHandler
from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.events.event_handler import EventHandler
from src.modules.issues.issue_handler import IssueHandler
from src.modules.tagging.tagging_handler import TaggingHandler
from src.modules.utes.ute_handler import UteHandler

FISCAL_ID = 42
ACT_URL = "https://sei.anatel.gov.br/sei/modulos/pesquisa/doc.php?id=8-74Kn"
EVENT = {"ID_EVENTO": 5, "NO_EVENTO": "Carnaval"}
TEAM = [
    {"ID_FISCAL": 7, "NO_FISCAL": "Daniel"},
    {"ID_FISCAL": FISCAL_ID, "NO_FISCAL": "Eric"},
]
MUNICIPALITIES = [
    {"CO_MUNICIPIO_IBGE": 3303302, "NO_MUNICIPIO": "Niterói", "SG_UF": "RJ"},
    {"CO_MUNICIPIO_IBGE": 3304557, "NO_MUNICIPIO": "Rio de Janeiro", "SG_UF": "RJ"},
]
GLOBO = {
    "ID_ENTIDADE": 3,
    "CO_PERFIL": "PJ",
    "NO_ENTIDADE": "Globo",
    "CO_DOCUMENTO": "27865757000102",
}
CARLOS = {
    "ID_RESPONSAVEL": 10,
    "NO_RESPONSAVEL": "Carlos",
    "CO_DOCUMENTO": "52998224725",
    "IC_ESTRANGEIRO": 0,
    "CO_TELEFONE": None,
    "ED_EMAIL": None,
}
# Lotes do evento 5: 00001-02000 permitido em todos e 21001-25000 não permitido.
BATCHES = [
    {
        "ID_LOTE_ETIQUETA": number,
        "ID_GRUPO_EVENTO": 8,
        "ID_EVENTO": None,
        "CO_PERMISSAO": permission,
        "NU_INICIAL": first,
        "NU_FINAL": last,
        "SG_LOTE": acronym,
        "CO_COR": color,
    }
    for number, permission, first, last, acronym, color in (
        (1, "TODOS", 1, 2000, "RIO", "#FB7405"),
        (2, "NAO_PERMITIDO", 21001, 25000, "DO NOT USE / <NÃO USE>", "#D50100"),
    )
]


def domain(name: str, **labels: str) -> list[DbRow]:
    """Linhas de uma tabela de domínio, com `CO_<nome>` e `DE_<nome>`."""
    return [{f"CO_{name}": code, f"DE_{name}": label} for code, label in labels.items()]


COMMON_LISTS = {
    "list_profiles": domain("PERFIL", PJ="Pessoa Jurídica", PF="Pessoa Física"),
    "list_application_types": [
        {
            "ID_TIPO_APLICACAO": number,
            "DE_TIPO_APLICACAO": label,
            "VR_FREQ_INICIAL_MHZ": first,
            "VR_FREQ_FINAL_MHZ": last,
        }
        for number, label, first, last in (
            (1, "SLP / UHF", Decimal("360.000"), Decimal("470.000")),
            (2, "Radiação Restrita", None, None),
        )
    ],
}
PLACED_LISTS = {
    "list_statuses": domain("SITUACAO", PENDENTE="Pendente", RELATADA="Relatada"),
    "list_municipalities": MUNICIPALITIES,
}
LISTS: dict[type[RecordHandler], dict[str, list[DbRow]]] = {
    TaggingHandler: {
        "list_licenses": domain("LICENCA", OUTORGADO="Outorgado", UTE="UTE"),
        "list_permissions": domain(
            "PERMISSAO", TODOS="Permitido em todos", NAO_PERMITIDO="Não permitido"
        ),
        "list_equipment_types": domain(
            "TIPO_EQUIPAMENTO", RADIO="Rádio <portátil>", OUTROS="Outros"
        ),
        "list_used_labels": [],
        "list_event_frequencies": [],
    },
    EmissionHandler: {
        **PLACED_LISTS,
        "list_identifications": domain(
            "IDENTIFICACAO", RUIDO="Ruído", NAO_IDENTIFICADO="Não identificado"
        ),
    },
    IssueHandler: {
        **PLACED_LISTS,
        "list_types": domain(
            "TIPO_INCIDENTE", BSR="Bloqueador de sinal", ERB_FAKE="ERB Fake"
        ),
    },
}

# O que o formulário envia.
FREQUENCY_FORM = {
    "frequencies_mhz": ["433.92"],
    "bandwidths_khz": ["12,5"],
    "application_type_ids": ["1"],
}
NO_RESPONSIBLES: dict[str, object] = {
    "responsible_ids": [],
    "responsible_names": [],
    "responsible_document_codes": [],
    "responsible_is_foreign": [],
    "responsible_phone_codes": [],
    "responsible_emails": [],
}
ENTITY_FORM = {
    "entity_profile_code": "PJ",
    "entity_name": "Rádio Teste Ltda",
    "entity_document_code": "11.222.333/0001-81",
    "responsible_ids": [""],
    "responsible_names": ["João da Silva"],
    "responsible_document_codes": ["529.982.247-25"],
    "responsible_is_foreign": ["0"],
    "responsible_phone_codes": [""],
    "responsible_emails": [""],
}
PLACED_FORM = {
    "municipality_ibge_code": "3304557",
    "location": "Portão 3",
    "latitude": "-22.9121674",
    "longitude": "-43.230182",
    "fiscal_ids": ["42"],
    "status_code": "PENDENTE",
}
TAGGING_FORM = {
    **ENTITY_FORM,
    **FREQUENCY_FORM,
    "location": "Cabine 01",
    "fiscal_ids": ["42"],
    "equipment_type_code": "RADIO",
    "equipment_quantity": "2",
    "is_equipment_approved": "1",
    "approval_number": "01234-20-01234",
    "notes": "Rádio reserva",
    "license_code": "OUTORGADO",
    "permission_code": "TODOS",
    "label_codes": ["00001", "00001", "00002"],
}
# Emissão clandestina e incidente: sem entidade nem responsáveis.
EMISSION_FORM = {
    **PLACED_FORM,
    **FREQUENCY_FORM,
    "emitted_at": "2026-06-01T14:30",
    "identification_code": "RUIDO",
    "is_interferer": "1",
    "ute_id": "",
    "notes": "  ",
}
ISSUE_FORM = {**PLACED_FORM, "notes": " Bloqueador ligado ", "type_code": "BSR"}

# O que está gravado: o registro 7, do evento 5.
_STORED = {
    "ID_EVENTO": 5,
    "ID_ENTIDADE": None,
    "DH_CRIACAO": datetime(2026, 6, 1, 17, 30, tzinfo=UTC),
    "FREQUENCIAS": [
        {
            "VR_FREQUENCIA_MHZ": Decimal("433.920000"),
            "VR_BW_KHZ": Decimal("12.500"),
            "ID_TIPO_APLICACAO": 1,
        }
    ],
    "FISCAIS": [42],
    "ANEXOS": [],
}
_STORED_PLACE = {
    "CO_MUNICIPIO_IBGE": 3304557,
    "VR_LATITUDE": Decimal("-22.912167"),
    "VR_LONGITUDE": Decimal("-43.230182"),
    "CO_SITUACAO": "PENDENTE",
    "TX_OBSERVACAO": "Sinal <perto do palco>",
}
STORED: dict[type[RecordHandler], DbRow] = {
    TaggingHandler: {
        **_STORED,
        "ID_TESTE_ETIQUETAGEM": 7,
        "ID_ENTIDADE": 3,
        "CO_LICENCA": "OUTORGADO",
        "ID_UTE": None,
        "CO_TIPO_EQUIPAMENTO": "RADIO",
        "CO_PERMISSAO": "TODOS",
        "DE_LOCAL": "Cabine 01",
        "IC_EQUIPAMENTO_HOMOLOGADO": 1,
        "QT_EQUIPAMENTO": 1,
        "TX_OBSERVACAO": {
            "codHomologacao": "01234-20-01234",
            "textObservacao": "Rádio reserva",
        },
        "DE_TIPO_EQUIPAMENTO": "Rádio <portátil>",
        "ETIQUETAS": ["00001"],
    },
    EmissionHandler: {
        **_STORED,
        **_STORED_PLACE,
        "ID_EMISSAO_SUSPEITA": 7,
        "DH_EMISSAO": datetime(2026, 6, 1, 17, 30, tzinfo=UTC),
        "DE_LOCAL_REGIAO": "Portão 3",
        "CO_IDENTIFICACAO": "RUIDO",
        "IC_INTERFERENTE": 1,
        "ID_UTE": 9,
    },
    IssueHandler: {
        **_STORED,
        **_STORED_PLACE,
        "ID_INCIDENTE": 7,
        "CO_TIPO_INCIDENTE": "BSR",
        "DE_LOCAL": "Portão 3",
    },
}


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


def stub(monkeypatch: pytest.MonkeyPatch, owner: type, **methods: object) -> None:
    """Troca métodos de uma classe.

    Uma função ou um Mock entra como está, uma exceção é lançada pelo método e
    qualquer outro valor passa a ser o retorno dele.
    """
    for name, value in methods.items():
        if isinstance(value, Exception):
            replacement: object = Mock(side_effect=value)
        elif callable(value):
            replacement = value
        else:
            replacement = Mock(return_value=value)
        monkeypatch.setattr(owner, name, replacement)


@dataclass
class FakeRecords:
    """Registros em memória, no lugar da leitura e da gravação dos três handlers.

    `rows` guarda o que está gravado, e o teste pode mudá-lo; `inserted` recebe
    os cadastros e `updated`, os pares (registro, anexos excluídos).
    """

    rows: dict[type[RecordHandler], DbRow]
    inserted: list = field(default_factory=list)
    updated: list = field(default_factory=list)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Troca os métodos de leitura e de gravação dos handlers."""
        for handler in self.rows:
            stub(monkeypatch, handler, **self._methods(handler))

    def _methods(self, handler: type[RecordHandler]) -> dict[str, Callable]:
        """Métodos falsos de um handler, sobre a linha dele em `rows`."""
        attachment_id = handler.attachment.ID_COLUMN

        def get_record(_, record_id: int) -> DbRow | None:
            row = self.rows[handler]
            return {7: row, 6: {**row, "ID_EVENTO": 6}}.get(record_id)

        def get_attachment(_, record_id: int, wanted: int) -> DbRow | None:
            row = get_record(_, record_id) or {"ANEXOS": []}
            found = [item for item in row["ANEXOS"] if item[attachment_id] == wanted]
            return {**found[0], "ID_EVENTO": row["ID_EVENTO"]} if found else None

        def insert_record(_, record: object, author_id: int) -> tuple:
            self.inserted.append(record)
            entity = record.entity
            return 7, None if entity is None else entity.id or 55

        def update_record(_, record: object, removed: tuple = ()) -> bool:
            self.updated.append((record, removed))
            return True

        return {
            "get_record": get_record,
            "get_attachment": get_attachment,
            "insert_record": insert_record,
            "update_record": update_record,
            "list_attachments": lambda *_: self.rows[handler]["ANEXOS"],
            "list_records": lambda *_: [
                {**self.rows[handler], "NO_ENTIDADE": None},
                {
                    **self.rows[handler],
                    handler.record.ID_COLUMN: 8,
                    "NO_ENTIDADE": "Rádio Teste Ltda",
                    "CO_SITUACAO": "RELATADA",
                },
            ],
        }


def install_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dá às três telas as listas, a equipe, a UTE, as entidades e as pessoas."""
    stub(
        monkeypatch,
        EventHandler,
        get_event=lambda _, event_id: {
            "ID_EVENTO": event_id,
            "ID_GRUPO_EVENTO": None,
            "SG_UF": "RJ",
            "CO_MUNICIPIO_IBGE": 3304557,
        },
        list_team=TEAM,
    )
    stub(monkeypatch, UteHandler, list_utes=[ute_row()])
    stub(
        monkeypatch,
        ResponsibleHandler,
        list_responsibles=[],
        get_responsible=lambda _, number: CARLOS if number == 10 else None,
        get_entity=lambda _, number: GLOBO if number == 3 else None,
        get_entity_by_document=None,
    )
    for handler, lists in LISTS.items():
        stub(monkeypatch, handler, **COMMON_LISTS, **lists)
    stub(
        monkeypatch,
        TaggingHandler,
        list_label_batches=lambda _, event_id: BATCHES if event_id == 5 else [],
    )
    for handler in (EmissionHandler, IssueHandler):
        stub(monkeypatch, handler, get_municipality=None)


def files_in(folder: Path) -> list[Path]:
    """Arquivos gravados sob a pasta, em qualquer subpasta."""
    return sorted(path for path in folder.rglob("*") if path.is_file())
