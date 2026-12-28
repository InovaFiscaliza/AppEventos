"""Tipos de dados e constantes da UTE (Uso Temporário do Espectro)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import ClassVar

from pydantic import Field

from src.modules.common.models import Entity, EntityFormData, RegistrationError

# Limites das colunas do banco, repetidos no formulário.
MAX_PROCESS_LENGTH = 30  # CO_PROCESSO
MAX_SEI_DOCUMENT_LENGTH = 20  # CO_DOCUMENTO_SEI
MAX_STATION_LOCATION_LENGTH = 300  # DE_LOCAL
MAX_ACT_URL_LENGTH = 2000  # ED_ATO
# Tamanho aceito num cadastro, bem acima dos atos conhecidos (17 estações e 155
# frequências no maior).
MAX_STATIONS = 150
MAX_FREQUENCIES = 3000

# Alcance da UTE no formulário (campo `scope`).
EVENT_SCOPE = "evento"
GROUP_SCOPE = "grupo"


class UteFormData(EntityFormData):
    """Agrupa os valores recebidos do formulário de UTE.

    Os nomes dos campos são os atributos `name` do formulário e seguem a regra
    das colunas (AGENTS.md). As listas `station_*` andam juntas: o item N de
    cada uma forma a estação N. O evento não vem do formulário: é o evento de
    trabalho da sessão. A entidade usa os campos `entity_*` de EntityFormData;
    a UTE não tem responsáveis, e os outros campos dela são ignorados.

    Args:
        act_url (str): Endereço do ato no SEI (ED_ATO).
        act_number (str): Número do ato (NU_ATO).
        act_date (str): Data do ato, AAAA-MM-DD (DT_ATO).
        process_code (str): Processo do SEI (CO_PROCESSO).
        sei_document_code (str): Número do documento no SEI (CO_DOCUMENTO_SEI).
        start_date (str): Primeiro dia autorizado, AAAA-MM-DD (DT_INICIO).
        end_date (str): Último dia autorizado, AAAA-MM-DD (DT_FIM).
        notes (str): Observação (TX_OBSERVACAO).
        scope (str): EVENT_SCOPE ou GROUP_SCOPE.
        station_numbers (list[str]): Números das estações no ato (NU_ESTACAO).
        station_locations (list[str]): Locais (DE_LOCAL).
        station_municipalities (list[str]): Municípios, como "Rio de Janeiro/RJ".
        station_latitudes (list[str]): Latitudes em graus decimais.
        station_longitudes (list[str]): Longitudes em graus decimais.
        station_frequencies (list[str]): Frequências de cada estação, uma por
            linha: MHz e kHz separados por barra.

    Returns:
        UteFormData: Valores ainda sujeitos às regras de validação.
    """

    act_url: str = ""
    act_number: str = ""
    act_date: str = ""
    process_code: str = ""
    sei_document_code: str = ""
    start_date: str = ""
    end_date: str = ""
    notes: str = ""
    scope: str = EVENT_SCOPE
    station_numbers: list[str] = Field(default_factory=list)
    station_locations: list[str] = Field(default_factory=list)
    station_municipalities: list[str] = Field(default_factory=list)
    station_latitudes: list[str] = Field(default_factory=list)
    station_longitudes: list[str] = Field(default_factory=list)
    station_frequencies: list[str] = Field(default_factory=list)


class UteError(RegistrationError):
    """Indica por que a UTE não foi lida ou gravada.

    Args:
        message (str): Motivo da falha, exibido ao usuário.
        unavailable (bool): True quando o banco ou o SEI falhou e False quando
            o usuário pode corrigir os dados.

    Returns:
        UteError: Erro para reapresentar no formulário.
    """


# --- Uma classe por tabela ---


@dataclass(frozen=True)
class UteFrequency:
    """Uma frequência autorizada a uma estação (TB_UTE_FREQUENCIA).

    Args:
        frequency_mhz (Decimal): VR_FREQUENCIA_MHZ, a frequência central.
        bandwidth_khz (Decimal): VR_BW_KHZ.

    Returns:
        UteFrequency: Frequência validada.
    """

    TABLE: ClassVar[str] = "TB_UTE_FREQUENCIA"

    frequency_mhz: Decimal
    bandwidth_khz: Decimal

    def columns(self, station_id: int) -> dict[str, object]:
        """Monta as colunas de TB_UTE_FREQUENCIA.

        Args:
            station_id (int): ID_UTE_ESTACAO.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_UTE_ESTACAO": station_id,
            "VR_FREQUENCIA_MHZ": self.frequency_mhz,
            "VR_BW_KHZ": self.bandwidth_khz,
        }


@dataclass(frozen=True)
class UteStation:
    """Uma estação do ato com as frequências dela (TB_UTE_ESTACAO).

    Args:
        number (int): NU_ESTACAO, o número da estação no ato.
        frequencies (tuple[UteFrequency, ...]): Linhas de TB_UTE_FREQUENCIA.
        location (str | None): DE_LOCAL.
        municipality_ibge_code (int | None): CO_MUNICIPIO_IBGE.
        latitude (Decimal | None): VR_LATITUDE; nula junto com a longitude.
        longitude (Decimal | None): VR_LONGITUDE.

    Returns:
        UteStation: Estação validada.
    """

    TABLE: ClassVar[str] = "TB_UTE_ESTACAO"

    number: int
    frequencies: tuple[UteFrequency, ...]
    location: str | None = None
    municipality_ibge_code: int | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None

    def columns(self, ute_id: int) -> dict[str, object]:
        """Monta as colunas de TB_UTE_ESTACAO.

        Args:
            ute_id (int): ID_UTE.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_UTE": ute_id,
            "NU_ESTACAO": self.number,
            "DE_LOCAL": self.location,
            "CO_MUNICIPIO_IBGE": self.municipality_ibge_code,
            "VR_LATITUDE": self.latitude,
            "VR_LONGITUDE": self.longitude,
        }


@dataclass(frozen=True)
class Ute:
    """UTE (TB_UTE) com tudo o que é gravado junto.

    Pertence a um evento ou a um grupo de eventos, nunca aos dois.

    Args:
        entity (Entity): Entidade autorizada, já cadastrada (com `id`) ou nova.
        start_date (date): DT_INICIO.
        end_date (date): DT_FIM.
        stations (tuple[UteStation, ...]): Linhas de TB_UTE_ESTACAO.
        event_id (int | None): ID_EVENTO; None quando vale para o grupo.
        event_group_id (int | None): ID_GRUPO_EVENTO; None quando vale só para
            o evento.
        act_number (int | None): NU_ATO; vem sempre com `act_date`.
        act_date (date | None): DT_ATO.
        process_code (str | None): CO_PROCESSO.
        sei_document_code (str | None): CO_DOCUMENTO_SEI.
        act_url (str | None): ED_ATO.
        notes (str | None): TX_OBSERVACAO.

    Returns:
        Ute: UTE validada, pronta para o UteHandler.
    """

    TABLE: ClassVar[str] = "TB_UTE"

    entity: Entity
    start_date: date
    end_date: date
    stations: tuple[UteStation, ...]
    event_id: int | None = None
    event_group_id: int | None = None
    act_number: int | None = None
    act_date: date | None = None
    process_code: str | None = None
    sei_document_code: str | None = None
    act_url: str | None = None
    notes: str | None = None

    def columns(self, entity_id: int) -> dict[str, object]:
        """Monta as colunas editáveis de TB_UTE.

        ID_FISCAL e DH_CRIACAO ficam de fora: só são gravados na inclusão.

        Args:
            entity_id (int): ID_ENTIDADE, a de `entity` ou a recém-gravada.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_EVENTO": self.event_id,
            "ID_GRUPO_EVENTO": self.event_group_id,
            "ID_ENTIDADE": entity_id,
            "NU_ATO": self.act_number,
            "DT_ATO": self.act_date,
            "CO_PROCESSO": self.process_code,
            "CO_DOCUMENTO_SEI": self.sei_document_code,
            "ED_ATO": self.act_url,
            "DT_INICIO": self.start_date,
            "DT_FIM": self.end_date,
            "TX_OBSERVACAO": self.notes,
        }
