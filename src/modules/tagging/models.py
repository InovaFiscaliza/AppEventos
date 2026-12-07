"""Tipos de dados e constantes do teste e etiquetagem."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from pydantic import BaseModel

# Limites das colunas do banco, repetidos no formulário.
MAX_LOCATION_LENGTH = 200  # DE_LOCAL
MAX_ENTITY_NAME_LENGTH = 200  # NO_ENTIDADE e NO_RESPONSAVEL_CONTATO
MAX_DOCUMENT_LENGTH = 20  # CO_CPF_CNPJ
MAX_PHONE_LENGTH = 30  # CO_TELEFONE
MAX_EMAIL_LENGTH = 254  # ED_EMAIL
MAX_LABEL_LENGTH = 30  # CO_ETIQUETA
MAX_DESCRIPTION_LENGTH = 100  # DE_TIPO_EQUIPAMENTO e DE_CLASSIFICACAO


class TaggingFormData(BaseModel):
    """Agrupa os valores recebidos do formulário de teste e etiquetagem.

    Os nomes dos campos são os atributos `name` do formulário. As listas de
    emissões (`frequencies`, `bandwidths`, `classifications`) andam juntas:
    o item N de cada uma forma a emissão N.

    Args:
        opened_at (str): Momento de abertura do formulário, em ISO 8601.
        location (str): Descrição do ponto do teste (DE_LOCAL).
        fiscal_ids (list[str]): IDs dos fiscais envolvidos.
        entity_id (str): Entidade já cadastrada escolhida na busca, ou vazio.
        entity_profile (str): Perfil da nova entidade (CO_PERFIL).
        entity_name (str): Nome ou razão social da nova entidade.
        entity_document (str): CPF, CNPJ ou documento estrangeiro.
        entity_contact (str): Responsável pelo contato.
        entity_phone (str): Telefone.
        entity_email (str): E-mail.
        equipment_type (str): Descrição do tipo de equipamento.
        quantity (str): Quantidade de equipamentos.
        type_approved (str): 1 se o equipamento é homologado, 0 se não.
        license (str): Código da licença.
        permission (str): Código da permissão da etiqueta.
        labels (list[str]): Números das etiquetas afixadas.
        frequencies (list[str]): Frequências em MHz.
        bandwidths (list[str]): Larguras de banda em kHz.
        classifications (list[str]): Descrições das classificações.
        notes (str): Observações.

    Returns:
        TaggingFormData: Valores ainda sujeitos às regras de validação.
    """

    opened_at: str = ""
    location: str = ""
    fiscal_ids: list[str] = []
    entity_id: str = ""
    entity_profile: str = ""
    entity_name: str = ""
    entity_document: str = ""
    entity_contact: str = ""
    entity_phone: str = ""
    entity_email: str = ""
    equipment_type: str = ""
    quantity: str = "1"
    type_approved: str = "0"
    license: str = ""
    permission: str = ""
    labels: list[str] = []
    frequencies: list[str] = []
    bandwidths: list[str] = []
    classifications: list[str] = []
    notes: str = ""


class TaggingError(ValueError):
    """Indica por que o teste não foi gravado.

    Args:
        message (str): Motivo da falha, exibido ao usuário.
        unavailable (bool): True quando o banco falhou e False quando o
            usuário pode corrigir os dados.

    Returns:
        TaggingError: Erro para reapresentar no formulário.
    """

    def __init__(self, message: str, *, unavailable: bool = False) -> None:
        super().__init__(message)
        self.unavailable = unavailable


# --- Uma classe por tabela gravada no cadastro ---


@dataclass(frozen=True)
class Entity:
    """Entidade nova, dona do equipamento (TB_ENTIDADE).

    Args:
        profile (str): CO_PERFIL.
        name (str): NO_ENTIDADE.
        document (str | None): CO_CPF_CNPJ, só dígitos para CPF/CNPJ.
        contact (str | None): NO_RESPONSAVEL_CONTATO.
        phone (str | None): CO_TELEFONE.
        email (str | None): ED_EMAIL.

    Returns:
        Entity: Entidade validada.
    """

    TABLE: ClassVar[str] = "TB_ENTIDADE"

    profile: str
    name: str
    document: str | None = None
    contact: str | None = None
    phone: str | None = None
    email: str | None = None

    def columns(self) -> dict[str, object]:
        """Monta as colunas de TB_ENTIDADE.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores; ID e DH_CRIACAO vêm do banco.
        """
        return {
            "CO_PERFIL": self.profile,
            "NO_ENTIDADE": self.name,
            "CO_CPF_CNPJ": self.document,
            "NO_RESPONSAVEL_CONTATO": self.contact,
            "CO_TELEFONE": self.phone,
            "ED_EMAIL": self.email,
        }


@dataclass(frozen=True)
class TaggingTest:
    """Dados próprios do teste (TB_TESTE_ETIQUETAGEM).

    O tipo de equipamento chega como descrição; o handler resolve o código
    (reaproveita o existente ou cria um novo) antes de gravar.

    Args:
        event_id (int): ID_EVENTO.
        location (str): DE_LOCAL.
        equipment_type (str): Descrição do tipo de equipamento.
        quantity (int): QT_EQUIPAMENTO.
        type_approved (int): IC_EQUIPAMENTO_HOMOLOGADO, 0 ou 1.
        license (str): CO_LICENCA.
        permission (str): CO_PERMISSAO.
        notes (str | None): TX_OBSERVACAO.
        created_at (datetime | None): DH_CRIACAO; None usa o padrão do banco.

    Returns:
        TaggingTest: Teste validado.
    """

    TABLE: ClassVar[str] = "TB_TESTE_ETIQUETAGEM"

    event_id: int
    location: str
    equipment_type: str
    quantity: int
    type_approved: int
    license: str
    permission: str
    notes: str | None = None
    created_at: datetime | None = None

    def columns(self, entity_id: int, equipment_type_code: str) -> dict[str, object]:
        """Monta as colunas editáveis de TB_TESTE_ETIQUETAGEM.

        ID_EVENTO e DH_CRIACAO ficam de fora: só são gravados na inclusão.

        Args:
            entity_id (int): ID_ENTIDADE escolhida ou recém-criada.
            equipment_type_code (str): CO_TIPO_EQUIPAMENTO resolvido.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_ENTIDADE": entity_id,
            "CO_LICENCA": self.license,
            "CO_TIPO_EQUIPAMENTO": equipment_type_code,
            "CO_PERMISSAO": self.permission,
            "DE_LOCAL": self.location,
            "IC_EQUIPAMENTO_HOMOLOGADO": self.type_approved,
            "QT_EQUIPAMENTO": self.quantity,
            "TX_OBSERVACAO": self.notes,
        }


@dataclass(frozen=True)
class TaggingFrequency:
    """Uma emissão de RF do equipamento testado (TB_TESTE_ETIQUETAGEM_FREQUENCIA).

    Args:
        frequency (Decimal): VR_FREQUENCIA_MHZ.
        bandwidth (Decimal): VR_LARGURA_KHZ.
        classification (str): Descrição da classificação; o handler resolve o código.

    Returns:
        TaggingFrequency: Emissão validada.
    """

    TABLE: ClassVar[str] = "TB_TESTE_ETIQUETAGEM_FREQUENCIA"

    frequency: Decimal
    bandwidth: Decimal
    classification: str

    def columns(self, test_id: int, classification_code: str) -> dict[str, object]:
        """Monta as colunas de TB_TESTE_ETIQUETAGEM_FREQUENCIA.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            classification_code (str): CO_CLASSIFICACAO resolvido.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_TESTE_ETIQUETAGEM": test_id,
            "VR_FREQUENCIA_MHZ": self.frequency,
            "VR_LARGURA_KHZ": self.bandwidth,
            "CO_CLASSIFICACAO": classification_code,
        }


@dataclass(frozen=True)
class TaggingLabel:
    """Uma etiqueta afixada no equipamento (TB_TESTE_ETIQUETAGEM_ETIQUETA).

    Args:
        code (str): CO_ETIQUETA, o número da etiqueta.

    Returns:
        TaggingLabel: Etiqueta validada.
    """

    TABLE: ClassVar[str] = "TB_TESTE_ETIQUETAGEM_ETIQUETA"

    code: str

    def columns(self, test_id: int) -> dict[str, object]:
        """Monta as colunas de TB_TESTE_ETIQUETAGEM_ETIQUETA.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {"ID_TESTE_ETIQUETAGEM": test_id, "CO_ETIQUETA": self.code}


@dataclass(frozen=True)
class TaggingFiscal:
    """Um fiscal envolvido no teste (TB_TESTE_ETIQUETAGEM_FISCAL).

    Args:
        fiscal_id (int): ID_FISCAL, da equipe do evento.

    Returns:
        TaggingFiscal: Vínculo validado.
    """

    TABLE: ClassVar[str] = "TB_TESTE_ETIQUETAGEM_FISCAL"

    fiscal_id: int

    def columns(self, test_id: int) -> dict[str, object]:
        """Monta as colunas de TB_TESTE_ETIQUETAGEM_FISCAL.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {"ID_TESTE_ETIQUETAGEM": test_id, "ID_FISCAL": self.fiscal_id}


@dataclass(frozen=True)
class TaggingRecord:
    """Teste validado com tudo o que é gravado junto, numa só transação.

    Junta uma instância de cada tabela: o teste, a entidade (escolhida pelo
    ID ou nova) e as listas das tabelas anexas.

    Args:
        test (TaggingTest): Linha de TB_TESTE_ETIQUETAGEM.
        entity_id (int | None): Entidade já cadastrada, ou None para gravar `entity`.
        entity (Entity | None): Entidade nova, quando não há `entity_id`.
        frequencies (tuple[TaggingFrequency, ...]): Linhas de
            TB_TESTE_ETIQUETAGEM_FREQUENCIA.
        labels (tuple[TaggingLabel, ...]): Linhas de TB_TESTE_ETIQUETAGEM_ETIQUETA.
        fiscais (tuple[TaggingFiscal, ...]): Linhas de TB_TESTE_ETIQUETAGEM_FISCAL.

    Returns:
        TaggingRecord: Registro pronto para o TaggingHandler.
    """

    test: TaggingTest
    entity_id: int | None = None
    entity: Entity | None = None
    frequencies: tuple[TaggingFrequency, ...] = ()
    labels: tuple[TaggingLabel, ...] = ()
    fiscais: tuple[TaggingFiscal, ...] = ()
