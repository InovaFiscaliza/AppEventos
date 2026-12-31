"""Tipos de dados e constantes das emissões suspeitas."""

from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar

from src.modules.common.models import (
    Attachment,
    FiscalLink,
    PlacedRecord,
    PlacedRecordFormData,
    RegistrationError,
)

# Limites das colunas do banco, repetidos no formulário. Os de entidade,
# responsável e anexos ficam em src.modules.common.models.


class EmissionFormData(PlacedRecordFormData):
    """Agrupa os valores recebidos do formulário de emissão suspeita.

    Os campos comuns, da entidade às frequências, vêm de PlacedRecordFormData. Os
    nomes são os atributos `name` do formulário e seguem a regra das colunas
    (AGENTS.md). O evento não vem do formulário: é o evento de trabalho da sessão.

    Args:
        emitted_at (str): Quando a emissão foi observada (DH_EMISSAO), como o
            campo datetime-local envia: "2027-06-01T14:30".
        identification_code (str): Identificação (CO_IDENTIFICACAO).
        is_interferer (str): 1 se a emissão é interferente, 0 se não.
        ute_id (str): UTE apresentada para a emissão (ID_UTE), se houver.

    Returns:
        EmissionFormData: Valores ainda sujeitos às regras de validação.
    """

    emitted_at: str = ""
    identification_code: str = ""
    is_interferer: str = ""
    ute_id: str = ""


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


class EmissionFiscal(FiscalLink):
    """Um fiscal envolvido na emissão (TB_EMISSAO_SUSPEITA_FISCAL).

    Args:
        Os mesmos de FiscalLink.

    Returns:
        EmissionFiscal: Vínculo validado.
    """

    TABLE: ClassVar[str] = "TB_EMISSAO_SUSPEITA_FISCAL"
    PARENT_COLUMN: ClassVar[str] = "ID_EMISSAO_SUSPEITA"


class EmissionAttachment(Attachment):
    """Uma foto, vídeo ou documento da emissão (TB_EMISSAO_SUSPEITA_ANEXO).

    As colunas são as de Attachment, com a emissão como pai.

    Args:
        Os mesmos de Attachment.

    Returns:
        EmissionAttachment: Anexo já gravado em disco.
    """

    TABLE: ClassVar[str] = "TB_EMISSAO_SUSPEITA_ANEXO"
    ID_COLUMN: ClassVar[str] = "ID_EMISSAO_SUSPEITA_ANEXO"
    PARENT_TABLE: ClassVar[str] = "TB_EMISSAO_SUSPEITA"
    PARENT_COLUMN: ClassVar[str] = "ID_EMISSAO_SUSPEITA"


@dataclass(frozen=True, kw_only=True)
class Emission(PlacedRecord):
    """Emissão suspeita (TB_EMISSAO_SUSPEITA) com tudo o que é gravado junto.

    É o objeto dono das tabelas filhas: frequências, fiscais e anexos novos.
    A entidade é opcional: só existe quando se sabe de quem é a emissão. Os
    responsáveis vêm com ela e, como no teste, ficam vinculados à entidade no
    evento.

    Args:
        emitted_at (datetime): DH_EMISSAO, quando a emissão foi observada.
        identification_code (str): CO_IDENTIFICACAO
            (TB_EMISSAO_SUSPEITA_IDENTIFICACAO).
        is_interferer (bool): IC_INTERFERENTE.
        ute_id (int | None): ID_UTE.

    Returns:
        Emission: Emissão validada, pronta para o EmissionHandler.
    """

    TABLE: ClassVar[str] = "TB_EMISSAO_SUSPEITA"
    ID_COLUMN: ClassVar[str] = "ID_EMISSAO_SUSPEITA"

    emitted_at: datetime
    identification_code: str
    is_interferer: bool
    ute_id: int | None = None

    def columns(self, entity_id: int | None) -> dict[str, object]:
        """Monta as colunas editáveis de TB_EMISSAO_SUSPEITA.

        Args:
            entity_id (int | None): ID_ENTIDADE, a de `entity` ou a recém-gravada.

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
            "ID_UTE": self.ute_id,
            "TX_OBSERVACAO": self.notes,
        }
