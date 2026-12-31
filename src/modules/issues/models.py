"""Tipos de dados e constantes dos incidentes."""

from dataclasses import dataclass
from typing import ClassVar

from src.modules.common.models import (
    Attachment,
    FiscalLink,
    PlacedRecord,
    PlacedRecordFormData,
    RegistrationError,
)

# Limite da coluna do banco, repetido no formulário. Os de entidade, responsável e
# anexos ficam em src.modules.common.models.


class IssueFormData(PlacedRecordFormData):
    """Agrupa os valores recebidos do formulário de incidente.

    Os campos comuns, da entidade às frequências, vêm de PlacedRecordFormData. Os
    nomes são os atributos `name` do formulário e seguem a regra das colunas
    (AGENTS.md). O evento não vem do formulário: é o evento de trabalho da sessão.

    Args:
        type_code (str): Tipo (CO_TIPO_INCIDENTE), como BSR ou ERB_FAKE.

    Returns:
        IssueFormData: Valores ainda sujeitos às regras de validação.
    """

    type_code: str = ""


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


class IssueFiscal(FiscalLink):
    """Um fiscal envolvido no incidente (TB_INCIDENTE_FISCAL).

    Args:
        Os mesmos de FiscalLink.

    Returns:
        IssueFiscal: Vínculo validado.
    """

    TABLE: ClassVar[str] = "TB_INCIDENTE_FISCAL"
    PARENT_COLUMN: ClassVar[str] = "ID_INCIDENTE"


class IssueAttachment(Attachment):
    """Uma foto, vídeo ou documento do incidente (TB_INCIDENTE_ANEXO).

    As colunas são as de Attachment, com o incidente como pai.

    Args:
        Os mesmos de Attachment.

    Returns:
        IssueAttachment: Anexo já gravado em disco.
    """

    TABLE: ClassVar[str] = "TB_INCIDENTE_ANEXO"
    ID_COLUMN: ClassVar[str] = "ID_INCIDENTE_ANEXO"
    PARENT_TABLE: ClassVar[str] = "TB_INCIDENTE"
    PARENT_COLUMN: ClassVar[str] = "ID_INCIDENTE"


@dataclass(frozen=True, kw_only=True)
class Issue(PlacedRecord):
    """Incidente (TB_INCIDENTE) com tudo o que é gravado junto.

    É o objeto dono das tabelas filhas: frequências, fiscais e anexos novos.
    A entidade e as frequências são opcionais: nem todo incidente tem um
    responsável identificado ou uma emissão medida. Os responsáveis vêm com a
    entidade e ficam vinculados a ela no evento.

    Args:
        type_code (str): CO_TIPO_INCIDENTE (TB_TIPO_INCIDENTE).
        notes (str): TX_OBSERVACAO, a descrição; obrigatória na tabela.

    Returns:
        Issue: Incidente validado, pronto para o IssueHandler.
    """

    TABLE: ClassVar[str] = "TB_INCIDENTE"
    ID_COLUMN: ClassVar[str] = "ID_INCIDENTE"

    type_code: str
    notes: str

    def columns(self, entity_id: int | None) -> dict[str, object]:
        """Monta as colunas editáveis de TB_INCIDENTE.

        Args:
            entity_id (int | None): ID_ENTIDADE, a de `entity` ou a recém-gravada.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "CO_TIPO_INCIDENTE": self.type_code,
            "CO_MUNICIPIO_IBGE": self.municipality_ibge_code,
            "DE_LOCAL": self.location,
            "VR_LATITUDE": self.latitude,
            "VR_LONGITUDE": self.longitude,
            "ID_ENTIDADE": entity_id,
            "TX_OBSERVACAO": self.notes,
        }
