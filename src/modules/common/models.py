"""Tabelas, formulário e erro comuns ao teste, à emissão suspeita e ao incidente.

O ticket também fica aqui: a emissão e o incidente abrem um ao serem gravados.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from pydantic import BaseModel

from src.infra.db_handler import DbRow

MAX_INTEGER = 2_147_483_647  # Limite do tipo INTEGER do PostgreSQL.
# Limites das colunas do banco, repetidos no formulário.
MAX_ENTITY_NAME_LENGTH = 200  # NO_ENTIDADE e NO_RESPONSAVEL
MAX_DOCUMENT_LENGTH = 20  # CO_DOCUMENTO da entidade e do responsável
MAX_PHONE_LENGTH = 30  # CO_TELEFONE do responsável
MAX_EMAIL_LENGTH = 254  # ED_EMAIL do responsável

# Anexos (TB_<TABELA>_ANEXO). O NGINX do container aceita corpos de até 100 MB:
# um envio fica abaixo disso com o resto do formulário.
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024  # Por arquivo.
MAX_UPLOAD_BYTES = 90 * 1024 * 1024  # Soma dos arquivos de um envio.
MAX_ATTACHMENTS = 20  # Por registro, somando os já gravados.
MAX_ATTACHMENT_NAME_LENGTH = 255  # NO_ARQUIVO
MAX_LOCATION_LENGTH = 200  # DE_LOCAL, DE_LOCAL_REGIAO


class RegistrationError(ValueError):
    """Base dos erros de cadastro: indica por que o registro não foi gravado.

    Cada módulo tem a sua subclasse (TaggingError, EventError...), e as regras
    comuns levantam a do módulo que as chamou.

    Args:
        message (str): Motivo da falha, exibido ao usuário.
        unavailable (bool): True quando o banco ou outra dependência falhou e
            False quando o usuário pode corrigir os dados.

    Returns:
        RegistrationError: Erro para reapresentar no formulário.
    """

    def __init__(self, message: str, *, unavailable: bool = False) -> None:
        super().__init__(message)
        self.unavailable = unavailable


class EntityFormData(BaseModel):
    """Campos da entidade e dos responsáveis, comuns aos formulários que os pedem.

    Os nomes dos campos são os atributos `name` do formulário. As listas
    `responsible_*` andam juntas: o item N de cada uma forma o responsável N.

    Args:
        entity_id (str): Entidade já cadastrada escolhida na busca, ou vazio.
        entity_profile_code (str): Perfil da nova entidade (CO_PERFIL).
        entity_name (str): Nome ou razão social da nova entidade.
        entity_document_code (str): CPF, CNPJ ou documento estrangeiro.
        responsible_ids (list[str]): ID_RESPONSAVEL de cada responsável da
            lista, vazio para pessoa nova. Pessoa já cadastrada (da busca ou
            já vinculada) tem nome e contato atualizados; o documento é o do
            banco.
        responsible_names (list[str]): Nomes dos responsáveis.
        responsible_document_codes (list[str]): CPF, ou documento estrangeiro.
        responsible_is_foreign (list[str]): 1 se o documento é estrangeiro, 0 se CPF.
        responsible_phone_codes (list[str]): Telefones.
        responsible_emails (list[str]): E-mails.
        own_phone_code (str): Telefone da entidade pessoa física, que é a própria
            responsável; as listas `responsible_*` não valem para ela.
        own_email (str): E-mail da entidade pessoa física.

    Returns:
        EntityFormData: Valores ainda sujeitos às regras de validação.
    """

    entity_id: str = ""
    entity_profile_code: str = ""
    entity_name: str = ""
    entity_document_code: str = ""
    responsible_ids: list[str] = []
    responsible_names: list[str] = []
    responsible_document_codes: list[str] = []
    responsible_is_foreign: list[str] = []
    responsible_phone_codes: list[str] = []
    responsible_emails: list[str] = []
    own_phone_code: str = ""
    own_email: str = ""


class RecordFormData(EntityFormData):
    """Campos iguais nos formulários de teste, emissão suspeita e incidente.

    Args:
        opened_at (str): Momento de abertura do formulário, em ISO 8601.
        location (str): Local ou referência do registro.
        fiscal_ids (list[str]): IDs dos fiscais envolvidos.
        frequencies_mhz (list[str]): Frequências em MHz. As três listas de
            frequência são paralelas.
        bandwidths_khz (list[str]): Larguras de banda em kHz, como digitadas.
        application_type_ids (list[str]): Tipos de aplicação (ID_TIPO_APLICACAO).
        notes (str): Observação ou descrição (TX_OBSERVACAO).
        removed_attachment_ids (list[str]): Anexos gravados marcados para
            exclusão, só na edição.

    Returns:
        RecordFormData: Valores ainda sujeitos às regras de validação.
    """

    opened_at: str = ""
    location: str = ""
    fiscal_ids: list[str] = []
    frequencies_mhz: list[str] = []
    bandwidths_khz: list[str] = []
    application_type_ids: list[str] = []
    notes: str = ""
    removed_attachment_ids: list[str] = []


class PlacedRecordFormData(RecordFormData):
    """Campos iguais em emissão suspeita e incidente: o ponto do registro.

    Args:
        municipality_ibge_code (str): Município (CO_MUNICIPIO_IBGE).
        latitude (str): Latitude em graus decimais.
        longitude (str): Longitude em graus decimais.

    Returns:
        PlacedRecordFormData: Valores ainda sujeitos às regras de validação.
    """

    municipality_ibge_code: str = ""
    latitude: str = ""
    longitude: str = ""


@dataclass(frozen=True)
class Entity:
    """Entidade dona do equipamento ou envolvida no registro (TB_ENTIDADE).

    A entidade não guarda dados de contato: quem a representa em cada evento
    fica em TB_RESPONSAVEL, ligado por TB_RESPONSAVEL_VINCULO.

    Args:
        profile_code (str): CO_PERFIL (PF, PJ ou ESTRANGEIRO).
        name (str): NO_ENTIDADE.
        document_code (str | None): CO_DOCUMENTO; sem pontuação para CPF/CNPJ.
        id (int | None): ID_ENTIDADE da entidade já cadastrada; None na nova.

    Returns:
        Entity: Entidade validada.
    """

    TABLE: ClassVar[str] = "TB_ENTIDADE"

    profile_code: str
    name: str
    document_code: str | None = None
    id: int | None = None

    @classmethod
    def from_row(cls, row: DbRow) -> "Entity":
        """Converte uma linha de TB_ENTIDADE.

        Args:
            row (DbRow): `ID_ENTIDADE`, `CO_PERFIL`, `NO_ENTIDADE` e `CO_DOCUMENTO`.

        Returns:
            Entity: Entidade já cadastrada.
        """
        return cls(
            profile_code=row["CO_PERFIL"],
            name=row["NO_ENTIDADE"],
            document_code=row["CO_DOCUMENTO"],
            id=row["ID_ENTIDADE"],
        )

    def columns(self) -> dict[str, object]:
        """Monta as colunas de TB_ENTIDADE.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores; ID e DH_CRIACAO vêm do banco.
        """
        return {
            "CO_PERFIL": self.profile_code,
            "NO_ENTIDADE": self.name,
            "CO_DOCUMENTO": self.document_code,
        }


@dataclass(frozen=True)
class Responsible:
    """Pessoa que representa a entidade no evento (TB_RESPONSAVEL).

    Com `id`, é uma pessoa já cadastrada cujos nome e contato podem ter sido
    corrigidos; sem `id`, uma pessoa nova (ou já cadastrada com o mesmo CPF).

    Args:
        name (str): NO_RESPONSAVEL.
        document_code (str | None): CO_DOCUMENTO; CPF sem pontuação, ou
            passaporte ou outra identificação quando `is_foreign`.
        is_foreign (bool): IC_ESTRANGEIRO, documento estrangeiro.
        phone_code (str | None): CO_TELEFONE.
        email (str | None): ED_EMAIL.
        id (int | None): ID_RESPONSAVEL da pessoa já cadastrada, ou None.

    Returns:
        Responsible: Responsável validado.
    """

    TABLE: ClassVar[str] = "TB_RESPONSAVEL"
    LINK_TABLE: ClassVar[str] = "TB_RESPONSAVEL_VINCULO"

    name: str
    document_code: str | None = None
    is_foreign: bool = False
    phone_code: str | None = None
    email: str | None = None
    id: int | None = None

    def columns(self) -> dict[str, object]:
        """Monta as colunas de TB_RESPONSAVEL.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores; ID e DH_CRIACAO vêm do banco.
        """
        return {
            "NO_RESPONSAVEL": self.name,
            "CO_DOCUMENTO": self.document_code,
            "IC_ESTRANGEIRO": int(self.is_foreign),
            "CO_TELEFONE": self.phone_code,
            "ED_EMAIL": self.email,
        }


@dataclass(frozen=True)
class EmittedFrequency:
    """Uma emissão de RF de um registro do evento (TB_FREQ_EMITIDA).

    O registro é um teste de etiquetagem, uma emissão suspeita ou um incidente.

    O pai só é conhecido na gravação: columns() recebe a coluna e o ID dele.

    Args:
        frequency_mhz (Decimal): VR_FREQUENCIA_MHZ.
        bandwidth_khz (Decimal): VR_BW_KHZ, a largura de banda em kHz.
        application_type_id (int): ID_TIPO_APLICACAO, um tipo de TB_TIPO_APLICACAO.

    Returns:
        EmittedFrequency: Emissão validada.
    """

    TABLE: ClassVar[str] = "TB_FREQ_EMITIDA"

    frequency_mhz: Decimal
    bandwidth_khz: Decimal
    application_type_id: int

    def columns(
        self, event_id: int, parent_column: str, parent_id: int
    ) -> dict[str, object]:
        """Monta as colunas de TB_FREQ_EMITIDA.

        O banco exige exatamente um pai (CHECK num_nonnulls = 1); só a coluna
        dele entra no resultado.

        Args:
            event_id (int): ID_EVENTO, o mesmo do pai; a FK composta recusa
                outro evento.
            parent_column (str): Coluna do pai, como `ID_INCIDENTE`.
            parent_id (int): ID do pai.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_EVENTO": event_id,
            parent_column: parent_id,
            "VR_FREQUENCIA_MHZ": self.frequency_mhz,
            "VR_BW_KHZ": self.bandwidth_khz,
            "ID_TIPO_APLICACAO": self.application_type_id,
        }


@dataclass(frozen=True)
class AttachmentUpload:
    """Arquivo enviado com o formulário, ainda não validado.

    Args:
        file_name (str): Nome do arquivo no computador de quem enviou.
        content (bytes): Conteúdo lido, que pode ter um byte além do limite.

    Returns:
        AttachmentUpload: Arquivo a validar.
    """

    file_name: str
    content: bytes


@dataclass(frozen=True)
class Attachment:
    """Um documento ou evidência já gravado em disco (TB_<TABELA>_ANEXO).

    As tabelas de anexo têm as mesmas colunas e mudam só no pai: cada módulo
    define uma subclasse com `TABLE`, `ID_COLUMN`, `PARENT_TABLE` e `PARENT_COLUMN`. A
    tabela guarda o nome original e a referência do arquivo gravado na pasta de anexos.

    Args:
        file_name (str): NO_ARQUIVO, o nome exibido e usado no download.
        content_type (str): DE_TIPO_CONTEUDO, deduzido da extensão conferida.
        size_bytes (int): QT_TAMANHO_BYTES.
        file_reference (str): TX_REFERENCIA_ARQUIVO, relativa à pasta de anexos.
        path_name (str): NO_PATH, o caminho absoluto do arquivo gravado.

    Returns:
        Attachment: Anexo já gravado em disco.
    """

    TABLE: ClassVar[str]
    ID_COLUMN: ClassVar[str]
    PARENT_TABLE: ClassVar[str]
    PARENT_COLUMN: ClassVar[str]

    file_name: str
    content_type: str
    size_bytes: int
    file_reference: str
    path_name: str

    def columns(self, parent_id: int) -> dict[str, object]:
        """Monta as colunas da tabela de anexos.

        Args:
            parent_id (int): ID do registro dono do anexo, em `PARENT_COLUMN`.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            self.PARENT_COLUMN: parent_id,
            "NO_ARQUIVO": self.file_name,
            "DE_TIPO_CONTEUDO": self.content_type,
            "QT_TAMANHO_BYTES": self.size_bytes,
            "TX_REFERENCIA_ARQUIVO": self.file_reference,
            "NO_PATH": self.path_name,
        }


@dataclass(frozen=True)
class FiscalLink:
    """Vínculo de um fiscal com um registro (TB_<TABELA>_FISCAL).

    As tabelas de vínculo mudam só no pai: cada uma tem uma subclasse com
    `TABLE` e `PARENT_COLUMN`.

    Args:
        fiscal_id (int): ID_FISCAL, da equipe do evento.

    Returns:
        FiscalLink: Vínculo validado.
    """

    TABLE: ClassVar[str]
    PARENT_COLUMN: ClassVar[str]

    fiscal_id: int

    def columns(self, parent_id: int) -> dict[str, object]:
        """Monta as colunas da tabela de vínculo.

        Args:
            parent_id (int): ID do registro, em `PARENT_COLUMN`.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {self.PARENT_COLUMN: parent_id, "ID_FISCAL": self.fiscal_id}


@dataclass(frozen=True, kw_only=True)
class Record:
    """Registro do evento de trabalho: teste, emissão suspeita ou incidente.

    Cada módulo define uma subclasse com `TABLE`, `ID_COLUMN` e os campos
    próprios. A equipe e o acesso vêm do evento, por isso ele não muda na edição.

    Args:
        event_id (int): ID_EVENTO, o evento de trabalho.
        location (str): Local ou referência.
        entity (Entity | None): Entidade escolhida (com `id`) ou nova (sem
            `id`); None quando não foi identificada.
        notes (str | None): Observação ou descrição (TX_OBSERVACAO).
        created_at (datetime | None): DH_CRIACAO; None usa o padrão do banco.
        id (int | None): Identificador; None antes de gravar.
        responsibles (tuple[Responsible, ...]): Pessoas a gravar ou atualizar
            e a vincular à entidade no evento.
        frequencies (tuple[EmittedFrequency, ...]): Linhas de TB_FREQ_EMITIDA.
        fiscais (tuple[FiscalLink, ...]): Fiscais envolvidos.
        attachments (tuple[Attachment, ...]): Anexos novos, já em disco.

    Returns:
        Record: Registro validado.
    """

    TABLE: ClassVar[str]
    ID_COLUMN: ClassVar[str]

    event_id: int
    location: str
    entity: Entity | None = None
    notes: str | None = None
    created_at: datetime | None = None
    id: int | None = None
    responsibles: tuple[Responsible, ...] = ()
    frequencies: tuple[EmittedFrequency, ...] = ()
    fiscais: tuple[FiscalLink, ...] = ()
    attachments: tuple[Attachment, ...] = ()

    def columns(self, entity_id: int | None) -> dict[str, object]:
        """Monta as colunas editáveis da tabela do registro.

        O evento e o DH_CRIACAO ficam fora: só entram na inclusão.

        Args:
            entity_id (int | None): ID_ENTIDADE, a de `entity` ou a
                recém-inserida; None sem entidade.

        Returns:
            dict[str, object]: Colunas e valores.

        Raises:
            NotImplementedError: Se a subclasse não definir as colunas.
        """
        raise NotImplementedError


@dataclass(frozen=True, kw_only=True)
class PlacedRecord(Record):
    """Registro com ponto próprio, tratado por ticket: emissão suspeita ou incidente.

    A situação não vem aqui: o registro nasce pendente e acompanha os tickets.

    Args:
        municipality_ibge_code (int): CO_MUNICIPIO_IBGE.
        latitude (Decimal): VR_LATITUDE.
        longitude (Decimal): VR_LONGITUDE.

    Returns:
        PlacedRecord: Registro validado.
    """

    municipality_ibge_code: int
    latitude: Decimal
    longitude: Decimal


# --- Ticket ---

# TB_SITUACAO: a emissão ou o incidente com ticket aberto e com todos concluídos.
RECORD_PENDING = "PENDENTE"
RECORD_SETTLED = "RELATADA"

# TB_SITUACAO_TICKET, na ordem do tratamento. Os códigos são os da criação da
# tabela; a descrição exibida (Pendente, Concluído) vem do banco.
TICKET_PENDING = "CRIADA"
TICKET_IN_PROGRESS = "EM_ANDAMENTO"
TICKET_REPORTED = "RELATADO"
TICKET_CLOSED = "CONFERIDO"
# Com os fiscais: o ticket ainda pode ser editado e relatado.
TICKET_EDITABLE = (TICKET_PENDING, TICKET_IN_PROGRESS)
# Prioridade (TB_PRIORIDADE_TICKET) do ticket aberto pelo sistema.
DEFAULT_TICKET_PRIORITY = "MEDIA"


class TicketFiscal(FiscalLink):
    """Um fiscal designado para o ticket (TB_TICKET_FISCAL).

    Args:
        fiscal_id (int): ID_FISCAL.

    Returns:
        TicketFiscal: Vínculo validado.
    """

    TABLE: ClassVar[str] = "TB_TICKET_FISCAL"
    PARENT_COLUMN: ClassVar[str] = "ID_TICKET"


@dataclass(frozen=True)
class TicketEmission:
    """Uma emissão suspeita tratada no ticket (TB_TICKET_EMISSAO_SUSPEITA).

    Args:
        emission_id (int): ID_EMISSAO_SUSPEITA.

    Returns:
        TicketEmission: Vínculo validado.
    """

    TABLE: ClassVar[str] = "TB_TICKET_EMISSAO_SUSPEITA"

    emission_id: int

    def columns(self, ticket_id: int, event_id: int) -> dict[str, object]:
        """Monta as colunas de TB_TICKET_EMISSAO_SUSPEITA.

        Args:
            ticket_id (int): ID_TICKET.
            event_id (int): ID_EVENTO do ticket; a FK composta recusa uma
                emissão de outro evento.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_TICKET": ticket_id,
            "ID_EMISSAO_SUSPEITA": self.emission_id,
            "ID_EVENTO": event_id,
        }


@dataclass(frozen=True)
class TicketIssue:
    """Um incidente tratado no ticket (TB_TICKET_INCIDENTE).

    Args:
        issue_id (int): ID_INCIDENTE.

    Returns:
        TicketIssue: Vínculo validado.
    """

    TABLE: ClassVar[str] = "TB_TICKET_INCIDENTE"

    issue_id: int

    def columns(self, ticket_id: int, event_id: int) -> dict[str, object]:
        """Monta as colunas de TB_TICKET_INCIDENTE.

        Args:
            ticket_id (int): ID_TICKET.
            event_id (int): ID_EVENTO do ticket; a FK composta recusa um
                incidente de outro evento.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_TICKET": ticket_id,
            "ID_INCIDENTE": self.issue_id,
            "ID_EVENTO": event_id,
        }


@dataclass(frozen=True)
class TicketOperation:
    """Uma linha do histórico do ticket (TL_TICKET).

    Args:
        code (str): CO_OPERACAO (TB_OPERACAO_TICKET).
        author_id (int | None): ID_FISCAL de quem fez a operação
            (CO_RESPONSAVEL); None quando foi o sistema.
        content (str | None): TX_CONTEUDO: comentário, providência ou motivo.
        field_name (str | None): NO_CAMPO, a coluna alterada.
        previous_value (str | None): TX_VALOR_ANTERIOR.
        new_value (str | None): TX_VALOR_NOVO.

    Returns:
        TicketOperation: Operação a registrar com a mudança que ela descreve.
    """

    TABLE: ClassVar[str] = "TL_TICKET"

    code: str
    author_id: int | None
    content: str | None = None
    field_name: str | None = None
    previous_value: str | None = None
    new_value: str | None = None

    def columns(self, ticket_id: int) -> dict[str, object]:
        """Monta as colunas de TL_TICKET; DH_OPERACAO usa o padrão do banco.

        Args:
            ticket_id (int): ID_TICKET.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_TICKET": ticket_id,
            "CO_OPERACAO": self.code,
            "CO_RESPONSAVEL": None if self.author_id is None else str(self.author_id),
            "NO_CAMPO": self.field_name,
            "TX_VALOR_ANTERIOR": self.previous_value,
            "TX_VALOR_NOVO": self.new_value,
            "TX_CONTEUDO": self.content,
        }


@dataclass(frozen=True)
class Ticket:
    """Ticket de tratamento (TB_TICKET) com os fiscais e os registros vinculados.

    Args:
        event_id (int): ID_EVENTO.
        priority_code (str): CO_PRIORIDADE (TB_PRIORIDADE_TICKET).
        notes (str | None): TX_OBSERVACAO, a descrição do problema.
        fiscais (tuple[TicketFiscal, ...]): Linhas de TB_TICKET_FISCAL.
        emissions (tuple[TicketEmission, ...]): Emissões suspeitas tratadas.
        issues (tuple[TicketIssue, ...]): Incidentes tratados.

    Returns:
        Ticket: Ticket validado. A situação não vem aqui: todo ticket abre
            pendente e só muda pelo TicketWorkflow.
    """

    TABLE: ClassVar[str] = "TB_TICKET"

    event_id: int
    priority_code: str = DEFAULT_TICKET_PRIORITY
    notes: str | None = None
    fiscais: tuple[TicketFiscal, ...] = ()
    emissions: tuple[TicketEmission, ...] = ()
    issues: tuple[TicketIssue, ...] = ()

    def columns(self) -> dict[str, object]:
        """Monta as colunas editáveis de TB_TICKET.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores, sem evento nem situação.
        """
        return {"CO_PRIORIDADE": self.priority_code, "TX_OBSERVACAO": self.notes}
