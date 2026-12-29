"""Tipos de dados e constantes dos incidentes."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from pydantic import Field

from src.modules.common.models import (
    Attachment,
    EmittedFrequency,
    Entity,
    EntityFormData,
    RegistrationError,
    Responsible,
)

# Limite da coluna do banco, repetido no formulário. Os de entidade, responsável e
# anexos ficam em src.modules.common.models.
MAX_LOCATION_LENGTH = 200  # DE_LOCAL


class IssueFormData(EntityFormData):
    """Agrupa os valores recebidos do formulário de incidente.

    Os nomes dos campos são os atributos `name` do formulário e seguem a regra
    das colunas (AGENTS.md). Os da entidade e dos responsáveis vêm de
    EntityFormData. As listas das frequências (`frequencies_mhz`,
    `bandwidths_khz`, `application_type_ids`) andam juntas: o item N de cada
    uma forma a frequência N. O evento não vem do formulário: é o evento de
    trabalho da sessão.

    Args:
        opened_at (str): Momento de abertura do formulário, em ISO 8601.
        notes (str): Descrição do incidente (TX_OBSERVACAO).
        municipality_ibge_code (str): Município (CO_MUNICIPIO_IBGE).
        location (str): Local ou referência (DE_LOCAL).
        latitude (str): Latitude em graus decimais.
        longitude (str): Longitude em graus decimais.
        fiscal_ids (list[str]): IDs dos fiscais envolvidos.
        type_code (str): Tipo (CO_TIPO_INCIDENTE), como BSR ou ERB_FAKE.
        status_code (str): Situação (CO_SITUACAO): PENDENTE ou RELATADA.
        frequencies_mhz (list[str]): Frequências em MHz.
        bandwidths_khz (list[str]): Larguras de banda em kHz, como digitadas.
        application_type_ids (list[str]): Tipos de aplicação (ID_TIPO_APLICACAO).
        removed_attachment_ids (list[str]): Anexos gravados marcados para
            exclusão; só na edição.

    Returns:
        IssueFormData: Valores ainda sujeitos às regras de validação.
    """

    opened_at: str = ""
    notes: str = ""
    municipality_ibge_code: str = ""
    location: str = ""
    latitude: str = ""
    longitude: str = ""
    fiscal_ids: list[str] = Field(default_factory=list)
    type_code: str = ""
    status_code: str = ""
    frequencies_mhz: list[str] = Field(default_factory=list)
    bandwidths_khz: list[str] = Field(default_factory=list)
    application_type_ids: list[str] = Field(default_factory=list)
    removed_attachment_ids: list[str] = Field(default_factory=list)


class IssueError(RegistrationError):
    """Indica por que o incidente não foi gravado.

    Args:
        message (str): Motivo da falha, exibido ao usuário.
        unavailable (bool): True quando o banco falhou e False quando o
            usuário pode corrigir os dados.

    Returns:
        IssueError: Erro para reapresentar no formulário.
    """


# --- Uma classe por tabela gravada no cadastro ---


@dataclass(frozen=True)
class IssueFiscal:
    """Um fiscal envolvido no incidente (TB_INCIDENTE_FISCAL).

    Args:
        fiscal_id (int): ID_FISCAL, da equipe do evento.

    Returns:
        IssueFiscal: Vínculo validado.
    """

    TABLE: ClassVar[str] = "TB_INCIDENTE_FISCAL"

    fiscal_id: int

    def columns(self, issue_id: int) -> dict[str, object]:
        """Monta as colunas de TB_INCIDENTE_FISCAL.

        Args:
            issue_id (int): ID_INCIDENTE.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {"ID_INCIDENTE": issue_id, "ID_FISCAL": self.fiscal_id}


@dataclass(frozen=True)
class IssueAttachment(Attachment):
    """Uma foto, vídeo ou documento do incidente (TB_INCIDENTE_ANEXO).

    As colunas são as de Attachment, com o incidente como pai.

    Args:
        Os mesmos de Attachment.

    Returns:
        IssueAttachment: Anexo já gravado em disco.
    """

    TABLE: ClassVar[str] = "TB_INCIDENTE_ANEXO"
    PARENT_COLUMN: ClassVar[str] = "ID_INCIDENTE"


@dataclass(frozen=True)
class Issue:
    """Incidente (TB_INCIDENTE) com tudo o que é gravado junto.

    É o objeto dono das tabelas filhas: frequências, fiscais e anexos novos.
    A entidade e as frequências são opcionais: nem todo incidente tem um
    responsável identificado ou uma emissão medida. Os responsáveis vêm com a
    entidade e ficam vinculados a ela no evento.

    Args:
        event_id (int): ID_EVENTO, o evento de trabalho.
        type_code (str): CO_TIPO_INCIDENTE (TB_TIPO_INCIDENTE).
        status_code (str): CO_SITUACAO (TB_SITUACAO).
        municipality_ibge_code (int): CO_MUNICIPIO_IBGE.
        location (str): DE_LOCAL.
        latitude (Decimal): VR_LATITUDE.
        longitude (Decimal): VR_LONGITUDE.
        notes (str): TX_OBSERVACAO, a descrição; obrigatória na tabela.
        entity (Entity | None): Entidade escolhida (com `id`) ou nova (sem
            `id`), gravada em ID_ENTIDADE; None quando não identificada.
        created_at (datetime | None): DH_CRIACAO; None usa o padrão do banco.
        responsibles (tuple[Responsible, ...]): Pessoas a gravar ou atualizar
            e vincular à entidade no evento; vazia sem entidade.
        frequencies (tuple[EmittedFrequency, ...]): Linhas de TB_FREQ_EMITIDA.
        fiscais (tuple[IssueFiscal, ...]): Linhas de TB_INCIDENTE_FISCAL.
        attachments (tuple[IssueAttachment, ...]): Anexos novos, já em disco.
        id (int | None): ID_INCIDENTE na edição; None na inclusão.

    Returns:
        Issue: Incidente validado, pronto para o IssueHandler.
    """

    TABLE: ClassVar[str] = "TB_INCIDENTE"

    event_id: int
    type_code: str
    status_code: str
    municipality_ibge_code: int
    location: str
    latitude: Decimal
    longitude: Decimal
    notes: str
    entity: Entity | None = None
    created_at: datetime | None = None
    responsibles: tuple[Responsible, ...] = ()
    frequencies: tuple[EmittedFrequency, ...] = ()
    fiscais: tuple[IssueFiscal, ...] = ()
    attachments: tuple[IssueAttachment, ...] = ()
    id: int | None = None

    def columns(self, entity_id: int | None) -> dict[str, object]:
        """Monta as colunas editáveis de TB_INCIDENTE.

        ID_EVENTO e DH_CRIACAO ficam de fora: só são gravados na inclusão.

        Args:
            entity_id (int | None): ID_ENTIDADE, a de `entity` ou a
                recém-gravada; None sem entidade.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "CO_TIPO_INCIDENTE": self.type_code,
            "CO_SITUACAO": self.status_code,
            "CO_MUNICIPIO_IBGE": self.municipality_ibge_code,
            "DE_LOCAL": self.location,
            "VR_LATITUDE": self.latitude,
            "VR_LONGITUDE": self.longitude,
            "ID_ENTIDADE": entity_id,
            "TX_OBSERVACAO": self.notes,
        }
