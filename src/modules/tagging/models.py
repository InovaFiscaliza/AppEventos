"""Tipos de dados e constantes do teste e etiquetagem."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from src.infra.db_handler import DbRow
from src.modules.arts.models import LabelArt

# Limites das colunas do banco, repetidos no formulário.
MAX_LOCATION_LENGTH = 200  # DE_LOCAL
MAX_ENTITY_NAME_LENGTH = 200  # NO_ENTIDADE e NO_RESPONSAVEL
MAX_DOCUMENT_LENGTH = 20  # CO_DOCUMENTO da entidade e do responsável
MAX_PHONE_LENGTH = 30  # CO_TELEFONE do responsável
MAX_EMAIL_LENGTH = 254  # ED_EMAIL do responsável
MAX_LABEL_LENGTH = 30  # CO_ETIQUETA
MAX_OTHER_EQUIPMENT_LENGTH = 100  # "tpEquipamento" em TX_OBSERVACAO
MAX_APPROVAL_NUMBER_LENGTH = 30  # "codHomologacao" em TX_OBSERVACAO

# Anexos do teste (TB_TESTE_ETIQUETAGEM_ANEXO). O NGINX do container aceita
# corpos de até 100 MB: um envio fica abaixo disso com o resto do formulário.
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024  # Por arquivo.
MAX_UPLOAD_BYTES = 90 * 1024 * 1024  # Soma dos arquivos de um envio.
MAX_ATTACHMENTS = 20  # Por teste, somando os já gravados.
MAX_ATTACHMENT_NAME_LENGTH = 255  # NO_ARQUIVO

# Tipo de equipamento que pede a descrição digitada (CO_TIPO_EQUIPAMENTO).
OTHER_EQUIPMENT_TYPE = "OUTROS"
# CO_PERMISSAO do lote de sede: a etiqueta só vale no evento ligado ao lote.
SINGLE_PLACE = "UM_LOCAL"
MAX_BATCH_CODE_LENGTH = 30  # SG_LOTE
# Onde um lote novo vale (campo scope) e o CO_PERMISSAO gravado. "waiting" é o
# lote de uma sede do grupo cujo evento ainda não foi cadastrado.
BATCH_SCOPES = {
    "event": SINGLE_PLACE,
    "waiting": SINGLE_PLACE,
    "all": "TODOS",
    "forbidden": "NAO_PERMITIDO",
}


class TaggingFormData(BaseModel):
    """Agrupa os valores recebidos do formulário de teste e etiquetagem.

    Os nomes dos campos são os atributos `name` do formulário. Listas paralelas
    andam juntas, o item N de cada uma formando o registro N: as emissões
    (`frequencies`, `bandwidths`, `application_type_ids`) e os responsáveis
    (`responsible_ids`, `responsible_names` e as demais `responsible_*`).

    A permissão não vem do formulário: é a do lote em que as etiquetas caem.

    Args:
        opened_at (str): Momento de abertura do formulário, em ISO 8601.
        location (str): Descrição do ponto do teste (DE_LOCAL).
        fiscal_ids (list[str]): IDs dos fiscais envolvidos.
        entity_id (str): Entidade já cadastrada escolhida na busca, ou vazio.
        entity_profile (str): Perfil da nova entidade (CO_PERFIL).
        entity_name (str): Nome ou razão social da nova entidade.
        entity_document (str): CPF, CNPJ ou documento estrangeiro.
        responsible_ids (list[str]): ID_RESPONSAVEL de cada responsável da
            lista, vazio para pessoa nova. Pessoa já cadastrada (da busca ou
            já vinculada) tem nome e contato atualizados; o documento é o do
            banco.
        responsible_names (list[str]): Nomes dos responsáveis.
        responsible_documents (list[str]): CPF, ou documento estrangeiro.
        responsible_foreign (list[str]): 1 se o documento é estrangeiro, 0 se CPF.
        responsible_phones (list[str]): Telefones.
        responsible_emails (list[str]): E-mails.
        own_phone (str): Telefone da entidade pessoa física, que é a própria
            responsável; as listas `responsible_*` não valem para ela.
        own_email (str): E-mail da entidade pessoa física.
        equipment_type (str): Código do tipo de equipamento (CO_TIPO_EQUIPAMENTO).
        equipment_type_other (str): Tipo digitado quando o código é "OUTROS".
        quantity (str): Quantidade de equipamentos.
        type_approved (str): 1 se o equipamento é homologado, 0 se não.
        approval_number (str): Número de homologação, quando homologado.
        license (str): Código da licença.
        permission (str): Permissão das etiquetas (CO_PERMISSAO); define em
            quais lotes do evento as etiquetas são procuradas.
        labels (list[str]): Números das etiquetas afixadas, como impressos.
        frequencies (list[str]): Frequências em MHz.
        bandwidths (list[str]): Larguras de banda em kHz, como digitadas.
        application_type_ids (list[str]): Tipos de aplicação (ID_TIPO_APLICACAO).
        notes (str): Observações.
        removed_attachment_ids (list[str]): Anexos gravados marcados para
            exclusão, na edição. Os arquivos novos vêm à parte.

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
    responsible_ids: list[str] = []
    responsible_names: list[str] = []
    responsible_documents: list[str] = []
    responsible_foreign: list[str] = []
    responsible_phones: list[str] = []
    responsible_emails: list[str] = []
    own_phone: str = ""
    own_email: str = ""
    equipment_type: str = ""
    equipment_type_other: str = ""
    quantity: str = "1"
    type_approved: str = "0"
    approval_number: str = ""
    license: str = ""
    permission: str = ""
    labels: list[str] = []
    frequencies: list[str] = []
    bandwidths: list[str] = []
    application_type_ids: list[str] = []
    notes: str = ""
    removed_attachment_ids: list[str] = []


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

    A entidade não guarda dados de contato: quem a representa em cada evento
    fica em TB_RESPONSAVEL, ligado por TB_RESPONSAVEL_VINCULO.

    Args:
        profile (str): CO_PERFIL (PF, PJ ou ESTRANGEIRO).
        name (str): NO_ENTIDADE.
        document (str | None): CO_DOCUMENTO; sem pontuação para CPF/CNPJ.

    Returns:
        Entity: Entidade validada.
    """

    TABLE: ClassVar[str] = "TB_ENTIDADE"

    profile: str
    name: str
    document: str | None = None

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
            "CO_DOCUMENTO": self.document,
        }


@dataclass(frozen=True)
class Responsible:
    """Pessoa que representa a entidade no evento (TB_RESPONSAVEL).

    Com `id`, é uma pessoa já cadastrada cujos nome e contato podem ter sido
    corrigidos; sem `id`, uma pessoa nova (ou já cadastrada com o mesmo CPF).

    Args:
        name (str): NO_RESPONSAVEL.
        document (str | None): CO_DOCUMENTO; CPF sem pontuação, ou passaporte
            ou outra identificação quando `foreign` é 1.
        foreign (int): IC_ESTRANGEIRO, 1 se o documento é estrangeiro.
        phone (str | None): CO_TELEFONE.
        email (str | None): ED_EMAIL.
        id (int | None): ID_RESPONSAVEL da pessoa já cadastrada, ou None.

    Returns:
        Responsible: Responsável validado.
    """

    TABLE: ClassVar[str] = "TB_RESPONSAVEL"
    LINK_TABLE: ClassVar[str] = "TB_RESPONSAVEL_VINCULO"

    name: str
    document: str | None = None
    foreign: int = 0
    phone: str | None = None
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
            "CO_DOCUMENTO": self.document,
            "IC_ESTRANGEIRO": self.foreign,
            "CO_TELEFONE": self.phone,
            "ED_EMAIL": self.email,
        }


@dataclass(frozen=True)
class TaggingTest:
    """Dados próprios do teste (TB_TESTE_ETIQUETAGEM).

    Args:
        event_id (int): ID_EVENTO.
        location (str): DE_LOCAL.
        equipment_type (str): CO_TIPO_EQUIPAMENTO.
        quantity (int): QT_EQUIPAMENTO.
        type_approved (int): IC_EQUIPAMENTO_HOMOLOGADO, 0 ou 1.
        license (str): CO_LICENCA.
        permission (str): CO_PERMISSAO, escolhida no formulário; todas as
            etiquetas vêm de lotes com essa permissão.
        notes (str | None): Texto livre das observações.
        approval_number (str | None): Número de homologação, só quando
            `type_approved` é 1.
        equipment_type_other (str | None): Tipo digitado, só quando
            `equipment_type` é "OUTROS".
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
    approval_number: str | None = None
    equipment_type_other: str | None = None
    created_at: datetime | None = None

    def columns(self, entity_id: int) -> dict[str, object]:
        """Monta as colunas editáveis de TB_TESTE_ETIQUETAGEM.

        ID_EVENTO e DH_CRIACAO ficam de fora: só são gravados na inclusão.

        Args:
            entity_id (int): ID_ENTIDADE escolhida ou recém-criada.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_ENTIDADE": entity_id,
            "CO_LICENCA": self.license,
            "CO_TIPO_EQUIPAMENTO": self.equipment_type,
            "CO_PERMISSAO": self.permission,
            "DE_LOCAL": self.location,
            "IC_EQUIPAMENTO_HOMOLOGADO": self.type_approved,
            "QT_EQUIPAMENTO": self.quantity,
            "TX_OBSERVACAO": self.observation(),
        }

    def observation(self) -> Jsonb | None:
        """Monta TX_OBSERVACAO (JSONB) com homologação, tipo "Outros" e o texto.

        O JSONB é um campo coringa: cada informação fixa do teste ganha uma
        chave própria (hoje `codHomologacao` e `tpEquipamento`) ao lado do texto livre
        (`textObservacao`). Novas chaves entram aqui sem mudar o banco.

        Returns:
            Jsonb | None: Objeto só com as chaves preenchidas (ex.:
                {"codHomologacao": "01234-20-01234"}), ou None se todas
                estiverem vazias.
        """
        values = {
            "codHomologacao": self.approval_number,
            "tpEquipamento": self.equipment_type_other,
            "textObservacao": self.notes,
        }
        filled = {key: value for key, value in values.items() if value}
        return Jsonb(filled) if filled else None


@dataclass(frozen=True)
class TaggingFrequency:
    """Uma emissão de RF do equipamento testado (TB_FREQ_EMITIDA).

    Args:
        frequency (Decimal): VR_FREQUENCIA_MHZ.
        bandwidth (Decimal): VR_BW_KHZ, a largura de banda em kHz.
        application_type_id (int): ID_TIPO_APLICACAO, um tipo de TB_TIPO_APLICACAO.

    Returns:
        TaggingFrequency: Emissão validada.
    """

    TABLE: ClassVar[str] = "TB_FREQ_EMITIDA"

    frequency: Decimal
    bandwidth: Decimal
    application_type_id: int

    def columns(self, test_id: int, event_id: int) -> dict[str, object]:
        """Monta as colunas de TB_FREQ_EMITIDA.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            event_id (int): ID_EVENTO, o mesmo do teste; a FK composta recusa
                outro evento.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_EVENTO": event_id,
            "ID_TESTE_ETIQUETAGEM": test_id,
            "VR_FREQUENCIA_MHZ": self.frequency,
            "VR_BW_KHZ": self.bandwidth,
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
class TaggingAttachment:
    """Um documento ou evidência do teste (TB_TESTE_ETIQUETAGEM_ANEXO).

    O arquivo fica na pasta de anexos; a tabela guarda o nome original e a
    referência do arquivo gravado.

    Args:
        file_name (str): NO_ARQUIVO, o nome exibido e usado no download.
        content_type (str): DE_TIPO_CONTEUDO, deduzido da extensão conferida.
        size (int): QT_TAMANHO_BYTES.
        reference (str): TX_REFERENCIA_ARQUIVO, relativa à pasta de anexos.
        path (str): NO_PATH, o caminho absoluto do arquivo gravado.

    Returns:
        TaggingAttachment: Anexo já gravado em disco.
    """

    TABLE: ClassVar[str] = "TB_TESTE_ETIQUETAGEM_ANEXO"

    file_name: str
    content_type: str
    size: int
    reference: str
    path: str

    def columns(self, test_id: int) -> dict[str, object]:
        """Monta as colunas de TB_TESTE_ETIQUETAGEM_ANEXO.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_TESTE_ETIQUETAGEM": test_id,
            "NO_ARQUIVO": self.file_name,
            "DE_TIPO_CONTEUDO": self.content_type,
            "QT_TAMANHO_BYTES": self.size,
            "TX_REFERENCIA_ARQUIVO": self.reference,
            "NO_PATH": self.path,
        }


@dataclass(frozen=True)
class TaggingLabel:
    """Uma etiqueta afixada no equipamento (TB_ETIQUETA).

    Args:
        code (str): CO_ETIQUETA, o número como impresso no rolo (ex.: "00015").
        batch_id (int): ID_LOTE_ETIQUETA, o lote do evento em que o número cai.

    Returns:
        TaggingLabel: Etiqueta validada.
    """

    TABLE: ClassVar[str] = "TB_ETIQUETA"

    code: str
    batch_id: int

    def columns(self, test_id: int) -> dict[str, object]:
        """Monta as colunas de TB_ETIQUETA.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_TESTE_ETIQUETAGEM": test_id,
            "ID_LOTE_ETIQUETA": self.batch_id,
            "CO_ETIQUETA": self.code,
        }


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
    ID ou nova), os responsáveis da entidade no evento e as listas das tabelas
    anexas. Os responsáveis são da entidade no evento, não do teste: valem
    para todos os testes dela naquele evento.

    Args:
        test (TaggingTest): Linha de TB_TESTE_ETIQUETAGEM.
        entity_id (int | None): Entidade já cadastrada, ou None para gravar `entity`.
        entity (Entity | None): Entidade nova, quando não há `entity_id`.
        responsibles (tuple[Responsible, ...]): Pessoas a gravar (novas) ou
            atualizar (já cadastradas) e vincular.
        frequencies (tuple[TaggingFrequency, ...]): Linhas de
            TB_FREQ_EMITIDA.
        labels (tuple[TaggingLabel, ...]): Linhas de TB_ETIQUETA.
        fiscais (tuple[TaggingFiscal, ...]): Linhas de TB_TESTE_ETIQUETAGEM_FISCAL.
        attachments (tuple[TaggingAttachment, ...]): Anexos novos, já em disco.
        removed_attachment_ids (tuple[int, ...]): Anexos gravados a apagar,
            só na edição.

    Returns:
        TaggingRecord: Registro pronto para o TaggingHandler.
    """

    test: TaggingTest
    entity_id: int | None = None
    entity: Entity | None = None
    responsibles: tuple[Responsible, ...] = ()
    frequencies: tuple[TaggingFrequency, ...] = ()
    labels: tuple[TaggingLabel, ...] = ()
    fiscais: tuple[TaggingFiscal, ...] = ()
    attachments: tuple[TaggingAttachment, ...] = ()
    removed_attachment_ids: tuple[int, ...] = ()


# --- Lotes de etiqueta ---


class LabelRangesData(BaseModel):
    """Faixas de etiquetas adicionadas num formulário, em listas paralelas.

    Args:
        label_codes (list[str]): Prefixos (SG_LOTE); vazio na faixa sem prefixo.
        label_firsts (list[str]): Primeira etiqueta de cada faixa.
        label_lasts (list[str]): Última etiqueta de cada faixa.

    Returns:
        LabelRangesData: Valores recebidos, ainda sem validação.
    """

    label_codes: list[str] = []
    label_firsts: list[str] = []
    label_lasts: list[str] = []


class LabelBatchFormData(LabelRangesData):
    """Campos do formulário Novo lote de etiquetas; cada faixa vira um lote.

    Args:
        scope (str): Onde o lote vale; uma das chaves de BATCH_SCOPES.

    Returns:
        LabelBatchFormData: Valores recebidos, ainda sem validação.
    """

    scope: str = ""


class LabelFieldsData(LabelRangesData):
    """Campos de etiquetas dos cadastros de evento e de grupo.

    Só valem quando há teste de etiquetagem. Os arquivos enviados vêm à parte.

    Args:
        label_identity (str): Aparência das etiquetas, em JSON (LabelIdentity).
        forbidden_codes (list[str]): Prefixos das etiquetas de uso não permitido.
        forbidden_firsts (list[str]): Primeira etiqueta de cada faixa delas.
        forbidden_lasts (list[str]): Última etiqueta de cada faixa delas.
        forbidden_identity (str): Aparência delas, em JSON.

    Returns:
        LabelFieldsData: Valores recebidos, ainda sem validação.
    """

    label_identity: str = ""
    forbidden_codes: list[str] = []
    forbidden_firsts: list[str] = []
    forbidden_lasts: list[str] = []
    forbidden_identity: str = ""


class GroupLabelFieldsData(LabelFieldsData):
    """Campos de etiquetas do cadastro de grupo, com as etiquetas locais.

    Args:
        local_codes (list[str]): Prefixo de cada faixa local: a sigla da sede.
        local_firsts (list[str]): Primeira etiqueta de cada faixa local.
        local_lasts (list[str]): Última etiqueta de cada faixa local.
        local_identity (str): Aparência delas, em JSON (LabelIdentity).

    Returns:
        GroupLabelFieldsData: Valores recebidos, ainda sem validação.
    """

    local_codes: list[str] = []
    local_firsts: list[str] = []
    local_lasts: list[str] = []
    local_identity: str = ""


@dataclass(frozen=True)
class LabelBatch:
    """Faixa de etiquetas destinada a um evento ou grupo (TB_ETIQUETA_LOTE).

    Args:
        group_id (int | None): ID_GRUPO_EVENTO; None no lote de evento isolado.
        event_id (int | None): ID_EVENTO; None se vale no grupo inteiro ou se
            aguarda o evento da sede.
        permission (str): CO_PERMISSAO.
        first (int): NU_INICIAL.
        last (int): NU_FINAL.
        code (str | None): SG_LOTE.
        color (str | None): CO_COR.
        id (int | None): ID_LOTE_ETIQUETA; None antes de gravar.
        event_name (str | None): Nome do evento ligado, para exibição.
        used (int): Quantas etiquetas do lote já estão em testes.
        art (LabelArt | None): Arte própria; None usa o desenho da aplicação.

    Returns:
        LabelBatch: Lote tipado.
    """

    TABLE: ClassVar[str] = "TB_ETIQUETA_LOTE"

    group_id: int | None
    event_id: int | None
    permission: str
    first: int
    last: int
    code: str | None = None
    color: str | None = None
    id: int | None = None
    event_name: str | None = None
    used: int = 0
    art: LabelArt | None = None

    @classmethod
    def from_row(
        cls,
        row: DbRow,
        event_name: str | None = None,
        used: int = 0,
        art: LabelArt | None = None,
    ) -> "LabelBatch":
        """Converte uma linha de TB_ETIQUETA_LOTE.

        Args:
            row (DbRow): Todas as colunas da tabela.
            event_name (str | None): Nome do evento ligado.
            used (int): Etiquetas do lote já usadas.
            art (LabelArt | None): Arte do lote.

        Returns:
            LabelBatch: Lote tipado.
        """
        return cls(
            group_id=row["ID_GRUPO_EVENTO"],
            event_id=row["ID_EVENTO"],
            permission=row["CO_PERMISSAO"],
            first=row["NU_INICIAL"],
            last=row["NU_FINAL"],
            code=row["SG_LOTE"],
            color=row["CO_COR"],
            id=row["ID_LOTE_ETIQUETA"],
            event_name=event_name,
            used=used,
            art=art,
        )

    def columns(self) -> dict[str, object]:
        """Monta as colunas gravadas em TB_ETIQUETA_LOTE.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_GRUPO_EVENTO": self.group_id,
            "ID_EVENTO": self.event_id,
            "CO_PERMISSAO": self.permission,
            "NU_INICIAL": self.first,
            "NU_FINAL": self.last,
            "SG_LOTE": self.code,
            "CO_COR": self.color,
        }

    def meets(self, other: "LabelBatch") -> bool:
        """Indica se os dois lotes podem ser usados no mesmo evento.

        No teste, a etiqueta é achada só pelo número: lotes que se encontram
        num evento não podem repeti-lo, mesmo com prefixos diferentes.

        Args:
            other (LabelBatch): Outro lote do mesmo dono.

        Returns:
            bool: False só para lotes de sede de eventos diferentes ou que ainda
                aguardam o evento.
        """
        if self.permission != SINGLE_PLACE or other.permission != SINGLE_PLACE:
            return True
        return self.event_id is not None and self.event_id == other.event_id

    @staticmethod
    def group_by_model(batches: list["LabelBatch"]) -> list[list["LabelBatch"]]:
        """Junta os lotes do mesmo modelo, que dividem prefixo e arte.

        Args:
            batches (list[LabelBatch]): Lotes em ordem de numeração.

        Returns:
            list[list[LabelBatch]]: Um item por modelo, na ordem do primeiro
                lote de cada um.
        """
        models: dict[tuple, list[LabelBatch]] = {}
        for batch in batches:
            models.setdefault(tuple(batch.model().values()), []).append(batch)
        return list(models.values())

    def model(self) -> dict[str, object]:
        """Identifica o modelo impresso, comum aos trechos de uma numeração.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas do dono, da permissão e da sigla, que
                também servem de filtro em TB_ETIQUETA_LOTE.
        """
        return {
            "ID_GRUPO_EVENTO": self.group_id,
            "ID_EVENTO": self.event_id,
            "CO_PERMISSAO": self.permission,
            "SG_LOTE": self.code,
        }

    @property
    def is_waiting(self) -> bool:
        """Indica se é um lote de sede ainda sem evento, que não pode ser usado.

        Args:
            None.

        Returns:
            bool: True para o lote UM_LOCAL de um grupo sem evento ligado.
        """
        return self.event_id is None and self.permission == SINGLE_PLACE

    @property
    def range_text(self) -> str:
        """Escreve a numeração como impressa, com cinco dígitos.

        Args:
            None.

        Returns:
            str: Ex.: "00001 a 02000".
        """
        return f"{self.first:05d} a {self.last:05d}"

    @property
    def title(self) -> str:
        """Identifica o lote nas mensagens.

        Args:
            None.

        Returns:
            str: Ex.: "RIO (00001 a 02000)", ou só a numeração sem sigla.
        """
        return f"{self.code} ({self.range_text})" if self.code else self.range_text


@dataclass(frozen=True)
class LabelBatchChanges:
    """Mudanças nos lotes de um grupo, gravadas juntas.

    Args:
        updated (list[LabelBatch]): Lotes gravados com prefixo, faixa ou evento
            novos; o `id` diz qual.
        deleted_ids (list[int]): Lotes a excluir.
        added (list[LabelBatch]): Lotes novos, ainda sem `id`.

    Returns:
        LabelBatchChanges: Mudanças validadas.
    """

    updated: list[LabelBatch] = field(default_factory=list)
    deleted_ids: list[int] = field(default_factory=list)
    added: list[LabelBatch] = field(default_factory=list)


class BatchOverlapError(ValueError):
    """Indica que a faixa de um lote novo já é, em parte, de outro lote.

    Args:
        batch (LabelBatch): Lote que seria gravado.
        existing (LabelBatch): Lote que já ocupa parte da faixa.

    Returns:
        BatchOverlapError: Erro com a mensagem exibida ao usuário.
    """

    def __init__(self, batch: LabelBatch, existing: LabelBatch) -> None:
        super().__init__(
            f"A faixa {batch.range_text} se sobrepõe à do lote {existing.title}."
        )
