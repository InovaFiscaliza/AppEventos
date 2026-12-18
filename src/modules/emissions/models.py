"""Tipos de dados e constantes das emissões suspeitas."""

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

# Limites das colunas do banco, repetidos no formulário. Os de entidade,
# responsável e anexos ficam em src.modules.common.models.
MAX_LOCATION_LENGTH = 200  # DE_LOCAL_REGIAO
MAX_UTE_LENGTH = 30  # CO_UTE


class EmissionFormData(EntityFormData):
    """Agrupa os valores recebidos do formulário de emissão suspeita.

    Os nomes dos campos são os atributos `name` do formulário e seguem a regra
    das colunas (AGENTS.md). Os da entidade e dos responsáveis vêm de
    EntityFormData. As listas das frequências (`frequencies_mhz`,
    `bandwidths_khz`, `application_type_ids`) andam juntas: o item N de cada
    uma forma a frequência N. O evento não vem do formulário: é o evento de
    trabalho da sessão.

    Args:
        opened_at (str): Momento de abertura do formulário, em ISO 8601.
        emitted_at (str): Quando a emissão foi observada (DH_EMISSAO), como o
            campo datetime-local envia: "2027-06-01T14:30".
        notes (str): Descrição do que foi observado (TX_OBSERVACAO).
        municipality_ibge_code (str): Município (CO_MUNICIPIO_IBGE).
        location (str): Local ou região da emissão (DE_LOCAL_REGIAO).
        latitude (str): Latitude em graus decimais.
        longitude (str): Longitude em graus decimais.
        fiscal_ids (list[str]): IDs dos fiscais envolvidos.
        identification_code (str): Identificação (CO_IDENTIFICACAO).
        is_interferer (str): 1 se a emissão é interferente, 0 se não.
        ute_code (str): Autorização de Uso Temporário do Espectro, se houver.
        status_code (str): Situação (CO_SITUACAO): PENDENTE ou RELATADA.
        frequencies_mhz (list[str]): Frequências em MHz.
        bandwidths_khz (list[str]): Larguras de banda em kHz, como digitadas.
        application_type_ids (list[str]): Tipos de aplicação (ID_TIPO_APLICACAO).
        removed_attachment_ids (list[str]): Anexos gravados marcados para
            exclusão, na edição. Os arquivos novos vêm à parte.

    Returns:
        EmissionFormData: Valores ainda sujeitos às regras de validação.
    """

    opened_at: str = ""
    emitted_at: str = ""
    notes: str = ""
    municipality_ibge_code: str = ""
    location: str = ""
    latitude: str = ""
    longitude: str = ""
    fiscal_ids: list[str] = Field(default_factory=list)
    identification_code: str = ""
    is_interferer: str = ""
    ute_code: str = ""
    status_code: str = ""
    frequencies_mhz: list[str] = Field(default_factory=list)
    bandwidths_khz: list[str] = Field(default_factory=list)
    application_type_ids: list[str] = Field(default_factory=list)
    removed_attachment_ids: list[str] = Field(default_factory=list)


class EmissionError(RegistrationError):
    """Indica por que a emissão suspeita não foi gravada.

    Args:
        message (str): Motivo da falha, exibido ao usuário.
        unavailable (bool): True quando o banco falhou e False quando o
            usuário pode corrigir os dados.

    Returns:
        EmissionError: Erro para reapresentar no formulário.
    """


# --- Uma classe por tabela gravada no cadastro ---


@dataclass(frozen=True)
class EmissionFiscal:
    """Um fiscal envolvido na emissão (TB_EMISSAO_SUSPEITA_FISCAL).

    Args:
        fiscal_id (int): ID_FISCAL, da equipe do evento.

    Returns:
        EmissionFiscal: Vínculo validado.
    """

    TABLE: ClassVar[str] = "TB_EMISSAO_SUSPEITA_FISCAL"

    fiscal_id: int

    def columns(self, emission_id: int) -> dict[str, object]:
        """Monta as colunas de TB_EMISSAO_SUSPEITA_FISCAL.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {"ID_EMISSAO_SUSPEITA": emission_id, "ID_FISCAL": self.fiscal_id}


@dataclass(frozen=True)
class EmissionAttachment(Attachment):
    """Uma foto, vídeo ou documento da emissão (TB_EMISSAO_SUSPEITA_ANEXO).

    As colunas são as de Attachment, com a emissão como pai.

    Args:
        Os mesmos de Attachment.

    Returns:
        EmissionAttachment: Anexo já gravado em disco.
    """

    TABLE: ClassVar[str] = "TB_EMISSAO_SUSPEITA_ANEXO"
    PARENT_COLUMN: ClassVar[str] = "ID_EMISSAO_SUSPEITA"


@dataclass(frozen=True)
class Emission:
    """Emissão suspeita (TB_EMISSAO_SUSPEITA) com tudo o que é gravado junto.

    É o objeto dono das tabelas filhas: frequências, fiscais e anexos novos.
    A entidade é opcional: só existe quando se sabe de quem é a emissão. Os
    responsáveis vêm com ela e, como no teste, ficam vinculados à entidade no
    evento.

    Args:
        event_id (int): ID_EVENTO, o evento de trabalho.
        emitted_at (datetime): DH_EMISSAO, quando a emissão foi observada.
        municipality_ibge_code (int): CO_MUNICIPIO_IBGE.
        location (str): DE_LOCAL_REGIAO.
        latitude (Decimal): VR_LATITUDE.
        longitude (Decimal): VR_LONGITUDE.
        identification_code (str): CO_IDENTIFICACAO
            (TB_EMISSAO_SUSPEITA_IDENTIFICACAO).
        is_interferer (bool): IC_INTERFERENTE.
        status_code (str): CO_SITUACAO (TB_SITUACAO).
        entity (Entity | None): Entidade escolhida (com `id`) ou nova (sem
            `id`), gravada em ID_ENTIDADE; None quando não se sabe de quem é.
        ute_code (str | None): CO_UTE.
        notes (str | None): TX_OBSERVACAO, a descrição.
        created_at (datetime | None): DH_CRIACAO; None usa o padrão do banco.
        id (int | None): ID_EMISSAO_SUSPEITA; None antes de gravar.
        responsibles (tuple[Responsible, ...]): Pessoas a gravar ou atualizar
            e vincular à entidade no evento; vazia sem entidade.
        frequencies (tuple[EmittedFrequency, ...]): Linhas de TB_FREQ_EMITIDA.
        fiscais (tuple[EmissionFiscal, ...]): Linhas de
            TB_EMISSAO_SUSPEITA_FISCAL.
        attachments (tuple[EmissionAttachment, ...]): Anexos novos, já em disco.

    Returns:
        Emission: Emissão validada, pronta para o EmissionHandler.
    """

    TABLE: ClassVar[str] = "TB_EMISSAO_SUSPEITA"

    event_id: int
    emitted_at: datetime
    municipality_ibge_code: int
    location: str
    latitude: Decimal
    longitude: Decimal
    identification_code: str
    is_interferer: bool
    status_code: str
    entity: Entity | None = None
    ute_code: str | None = None
    notes: str | None = None
    created_at: datetime | None = None
    id: int | None = None
    responsibles: tuple[Responsible, ...] = ()
    frequencies: tuple[EmittedFrequency, ...] = ()
    fiscais: tuple[EmissionFiscal, ...] = ()
    attachments: tuple[EmissionAttachment, ...] = ()

    def columns(self, entity_id: int | None) -> dict[str, object]:
        """Monta as colunas editáveis de TB_EMISSAO_SUSPEITA.

        ID_EVENTO e DH_CRIACAO ficam de fora: só são gravados na inclusão.

        Args:
            entity_id (int | None): ID_ENTIDADE, a de `entity` ou a
                recém-gravada; None sem entidade.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "DH_EMISSAO": self.emitted_at,
            "CO_MUNICIPIO_IBGE": self.municipality_ibge_code,
            "DE_LOCAL_REGIAO": self.location,
            "VR_LATITUDE": self.latitude,
            "VR_LONGITUDE": self.longitude,
            "ID_ENTIDADE": entity_id,
            "CO_IDENTIFICACAO": self.identification_code,
            "IC_INTERFERENTE": int(self.is_interferer),
            "CO_UTE": self.ute_code,
            "CO_SITUACAO": self.status_code,
            "TX_OBSERVACAO": self.notes,
        }
