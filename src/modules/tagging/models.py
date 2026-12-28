"""Tipos de dados e constantes do teste e etiquetagem."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from src.infra.db_handler import DbRow
from src.modules.arts.models import LabelArt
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
MAX_LOCATION_LENGTH = 200  # DE_LOCAL
MAX_LABEL_LENGTH = 30  # CO_ETIQUETA
MAX_OTHER_EQUIPMENT_LENGTH = 100  # "tpEquipamento" em TX_OBSERVACAO
MAX_APPROVAL_NUMBER_LENGTH = 30  # "codHomologacao" em TX_OBSERVACAO

# Tipo de equipamento que pede a descrição digitada (CO_TIPO_EQUIPAMENTO).
OTHER_EQUIPMENT_TYPE = "OUTROS"
# Licença que pede a UTE (CO_LICENCA).
UTE_LICENSE = "UTE"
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


class TaggingFormData(EntityFormData):
    """Agrupa os valores recebidos do formulário de teste e etiquetagem.

    Os nomes dos campos são os atributos `name` do formulário. Os da entidade
    e dos responsáveis vêm de EntityFormData. As listas das emissões
    (`frequencies_mhz`, `bandwidths_khz`, `application_type_ids`) andam juntas: o item
    N de cada uma forma a emissão N.

    Args:
        opened_at (str): Momento de abertura do formulário, em ISO 8601.
        location (str): Descrição do ponto do teste (DE_LOCAL).
        fiscal_ids (list[str]): IDs dos fiscais envolvidos.
        equipment_type_code (str): Código do tipo de equipamento (CO_TIPO_EQUIPAMENTO).
        equipment_type_other (str): Tipo digitado quando o código é "OUTROS".
        equipment_quantity (str): Quantidade de equipamentos.
        is_equipment_approved (str): 1 se o equipamento é homologado, 0 se não.
        approval_number (str): Número de homologação, quando homologado.
        license_code (str): Código da licença.
        ute_id (str): UTE que autoriza o equipamento (ID_UTE), só com a licença
            UTE; vazio enquanto o ato não estiver cadastrado.
        permission_code (str): Permissão das etiquetas (CO_PERMISSAO); define em
            quais lotes do evento as etiquetas são procuradas.
        label_codes (list[str]): Números das etiquetas afixadas, como impressos.
        frequencies_mhz (list[str]): Frequências em MHz.
        bandwidths_khz (list[str]): Larguras de banda em kHz, como digitadas.
        application_type_ids (list[str]): Tipos de aplicação (ID_TIPO_APLICACAO).
        notes (str): Observações.
        removed_attachment_ids (list[str]): Anexos gravados marcados para
            exclusão, na edição. Os arquivos novos vêm à parte.

    Returns:
        TaggingFormData: Valores ainda sujeitos às regras de validação.
    """

    opened_at: str = ""
    location: str = ""
    fiscal_ids: list[str] = Field(default_factory=list)
    equipment_type_code: str = ""
    equipment_type_other: str = ""
    equipment_quantity: str = "1"
    is_equipment_approved: str = "0"
    approval_number: str = ""
    license_code: str = ""
    ute_id: str = ""
    permission_code: str = ""
    label_codes: list[str] = Field(default_factory=list)
    frequencies_mhz: list[str] = Field(default_factory=list)
    bandwidths_khz: list[str] = Field(default_factory=list)
    application_type_ids: list[str] = Field(default_factory=list)
    notes: str = ""
    removed_attachment_ids: list[str] = Field(default_factory=list)


class TaggingError(RegistrationError):
    """Indica por que o teste ou o lote de etiquetas não foi gravado.

    Args:
        message (str): Motivo da falha, exibido ao usuário.
        unavailable (bool): True quando o banco falhou e False quando o
            usuário pode corrigir os dados.

    Returns:
        TaggingError: Erro para reapresentar no formulário.
    """


# --- Uma classe por tabela gravada no cadastro ---


@dataclass(frozen=True)
class TaggingLabel:
    """Uma etiqueta afixada no equipamento (TB_ETIQUETA).

    Args:
        code (str): CO_ETIQUETA, o número como impresso no rolo (ex.: "00015").
        label_batch_id (int): ID_LOTE_ETIQUETA, o lote do evento em que o
            número cai.

    Returns:
        TaggingLabel: Etiqueta validada.
    """

    TABLE: ClassVar[str] = "TB_ETIQUETA"

    code: str
    label_batch_id: int

    def columns(self, tagging_test_id: int) -> dict[str, object]:
        """Monta as colunas de TB_ETIQUETA.

        Args:
            tagging_test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_TESTE_ETIQUETAGEM": tagging_test_id,
            "ID_LOTE_ETIQUETA": self.label_batch_id,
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

    def columns(self, tagging_test_id: int) -> dict[str, object]:
        """Monta as colunas de TB_TESTE_ETIQUETAGEM_FISCAL.

        Args:
            tagging_test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {"ID_TESTE_ETIQUETAGEM": tagging_test_id, "ID_FISCAL": self.fiscal_id}


@dataclass(frozen=True)
class TaggingAttachment(Attachment):
    """Um documento ou evidência do teste (TB_TESTE_ETIQUETAGEM_ANEXO).

    As colunas são as de Attachment, com o teste como pai.

    Args:
        Os mesmos de Attachment.

    Returns:
        TaggingAttachment: Anexo já gravado em disco.
    """

    TABLE: ClassVar[str] = "TB_TESTE_ETIQUETAGEM_ANEXO"
    PARENT_COLUMN: ClassVar[str] = "ID_TESTE_ETIQUETAGEM"


@dataclass(frozen=True)
class TaggingTest:
    """Teste de etiquetagem (TB_TESTE_ETIQUETAGEM) com tudo o que é gravado junto.

    É o objeto dono das tabelas filhas: frequências, etiquetas, fiscais e
    anexos novos. A entidade e os responsáveis vêm junto porque são gravados
    na mesma transação, mas os responsáveis são da entidade no evento, não do
    teste: valem para todos os testes dela naquele evento.

    Args:
        event_id (int): ID_EVENTO.
        entity (Entity): Entidade escolhida (com `id`) ou nova (sem `id`),
            gravada em ID_ENTIDADE.
        location (str): DE_LOCAL.
        equipment_type_code (str): CO_TIPO_EQUIPAMENTO.
        equipment_quantity (int): QT_EQUIPAMENTO.
        is_equipment_approved (bool): IC_EQUIPAMENTO_HOMOLOGADO.
        license_code (str): CO_LICENCA.
        ute_id (int | None): ID_UTE; só com `license_code` igual a UTE_LICENSE.
        permission_code (str): CO_PERMISSAO, escolhida no formulário; todas as
            etiquetas vêm de lotes com essa permissão.
        notes (str | None): Texto livre de TX_OBSERVACAO.
        approval_number (str | None): Número de homologação em TX_OBSERVACAO,
            só quando `is_equipment_approved`.
        equipment_type_other (str | None): Tipo digitado em TX_OBSERVACAO, só
            quando `equipment_type_code` é "OUTROS".
        created_at (datetime | None): DH_CRIACAO; None usa o padrão do banco.
        id (int | None): ID_TESTE_ETIQUETAGEM; None antes de gravar.
        responsibles (tuple[Responsible, ...]): Pessoas a gravar (novas) ou
            atualizar (já cadastradas) e vincular à entidade no evento.
        frequencies (tuple[EmittedFrequency, ...]): Linhas de TB_FREQ_EMITIDA.
        labels (tuple[TaggingLabel, ...]): Linhas de TB_ETIQUETA.
        fiscais (tuple[TaggingFiscal, ...]): Linhas de TB_TESTE_ETIQUETAGEM_FISCAL.
        attachments (tuple[TaggingAttachment, ...]): Anexos novos, já em disco.

    Returns:
        TaggingTest: Teste validado, pronto para o TaggingHandler.
    """

    TABLE: ClassVar[str] = "TB_TESTE_ETIQUETAGEM"

    event_id: int
    entity: Entity
    location: str
    equipment_type_code: str
    equipment_quantity: int
    is_equipment_approved: bool
    license_code: str
    permission_code: str
    notes: str | None = None
    approval_number: str | None = None
    equipment_type_other: str | None = None
    created_at: datetime | None = None
    id: int | None = None
    ute_id: int | None = None
    responsibles: tuple[Responsible, ...] = ()
    frequencies: tuple[EmittedFrequency, ...] = ()
    labels: tuple[TaggingLabel, ...] = ()
    fiscais: tuple[TaggingFiscal, ...] = ()
    attachments: tuple[TaggingAttachment, ...] = ()

    def columns(self, entity_id: int) -> dict[str, object]:
        """Monta as colunas editáveis de TB_TESTE_ETIQUETAGEM.

        ID_EVENTO e DH_CRIACAO ficam de fora: só são gravados na inclusão.

        Args:
            entity_id (int): ID_ENTIDADE, a de `entity` ou a recém-gravada.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "ID_ENTIDADE": entity_id,
            "CO_LICENCA": self.license_code,
            "ID_UTE": self.ute_id,
            "CO_TIPO_EQUIPAMENTO": self.equipment_type_code,
            "CO_PERMISSAO": self.permission_code,
            "DE_LOCAL": self.location,
            "IC_EQUIPAMENTO_HOMOLOGADO": int(self.is_equipment_approved),
            "QT_EQUIPAMENTO": self.equipment_quantity,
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


# --- Lotes de etiqueta ---


class LabelRangesData(BaseModel):
    """Faixas de etiquetas adicionadas num formulário, em listas paralelas.

    Args:
        label_acronyms (list[str]): Prefixos (SG_LOTE); vazio na faixa sem prefixo.
        label_initial_numbers (list[str]): Primeira etiqueta de cada faixa.
        label_final_numbers (list[str]): Última etiqueta de cada faixa.

    Returns:
        LabelRangesData: Valores recebidos, ainda sem validação.
    """

    label_acronyms: list[str] = []
    label_initial_numbers: list[str] = []
    label_final_numbers: list[str] = []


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
        forbidden_acronyms (list[str]): Prefixos das etiquetas de uso não permitido.
        forbidden_initial_numbers (list[str]): Primeira etiqueta de cada faixa delas.
        forbidden_final_numbers (list[str]): Última etiqueta de cada faixa delas.
        forbidden_identity (str): Aparência delas, em JSON.

    Returns:
        LabelFieldsData: Valores recebidos, ainda sem validação.
    """

    label_identity: str = ""
    forbidden_acronyms: list[str] = []
    forbidden_initial_numbers: list[str] = []
    forbidden_final_numbers: list[str] = []
    forbidden_identity: str = ""


class GroupLabelFieldsData(LabelFieldsData):
    """Campos de etiquetas do cadastro de grupo, com as etiquetas locais.

    Args:
        local_acronyms (list[str]): Prefixo de cada faixa local: a sigla da sede.
        local_initial_numbers (list[str]): Primeira etiqueta de cada faixa local.
        local_final_numbers (list[str]): Última etiqueta de cada faixa local.
        local_identity (str): Aparência delas, em JSON (LabelIdentity).

    Returns:
        GroupLabelFieldsData: Valores recebidos, ainda sem validação.
    """

    local_acronyms: list[str] = []
    local_initial_numbers: list[str] = []
    local_final_numbers: list[str] = []
    local_identity: str = ""


@dataclass(frozen=True)
class LabelBatch:
    """Faixa de etiquetas destinada a um evento ou grupo (TB_ETIQUETA_LOTE).

    Args:
        event_group_id (int | None): ID_GRUPO_EVENTO; None no lote de evento
            isolado.
        event_id (int | None): ID_EVENTO; None se vale no grupo inteiro ou se
            aguarda o evento da sede.
        permission_code (str): CO_PERMISSAO.
        initial_number (int): NU_INICIAL.
        final_number (int): NU_FINAL.
        acronym (str | None): SG_LOTE, a sigla impressa antes do número (o
            "prefixo" da tela).
        color_code (str | None): CO_COR.
        id (int | None): ID_LOTE_ETIQUETA; None antes de gravar.
        event_name (str | None): Nome do evento ligado, para exibição.
        used (int): Quantas etiquetas do lote já estão em testes.
        art (LabelArt | None): Arte própria; None usa o desenho da aplicação.

    Returns:
        LabelBatch: Lote tipado.
    """

    TABLE: ClassVar[str] = "TB_ETIQUETA_LOTE"

    event_group_id: int | None
    event_id: int | None
    permission_code: str
    initial_number: int
    final_number: int
    acronym: str | None = None
    color_code: str | None = None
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
            event_group_id=row["ID_GRUPO_EVENTO"],
            event_id=row["ID_EVENTO"],
            permission_code=row["CO_PERMISSAO"],
            initial_number=row["NU_INICIAL"],
            final_number=row["NU_FINAL"],
            acronym=row["SG_LOTE"],
            color_code=row["CO_COR"],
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
            "ID_GRUPO_EVENTO": self.event_group_id,
            "ID_EVENTO": self.event_id,
            "CO_PERMISSAO": self.permission_code,
            "NU_INICIAL": self.initial_number,
            "NU_FINAL": self.final_number,
            "SG_LOTE": self.acronym,
            "CO_COR": self.color_code,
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
        if (
            self.permission_code != SINGLE_PLACE
            or other.permission_code != SINGLE_PLACE
        ):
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
            "ID_GRUPO_EVENTO": self.event_group_id,
            "ID_EVENTO": self.event_id,
            "CO_PERMISSAO": self.permission_code,
            "SG_LOTE": self.acronym,
        }

    @property
    def is_waiting(self) -> bool:
        """Indica se é um lote de sede ainda sem evento, que não pode ser usado.

        Args:
            None.

        Returns:
            bool: True para o lote UM_LOCAL de um grupo sem evento ligado.
        """
        return self.event_id is None and self.permission_code == SINGLE_PLACE

    def is_valid_in(self, event_id: int) -> bool:
        """Indica se o lote vale no evento, seja para usar ou para proibir.

        Args:
            event_id (int): Evento do mesmo dono do lote.

        Returns:
            bool: False para o lote de sede de outro evento ou sem evento.
        """
        return self.permission_code != SINGLE_PLACE or self.event_id == event_id

    @property
    def range_text(self) -> str:
        """Escreve a numeração como impressa, com cinco dígitos.

        Args:
            None.

        Returns:
            str: Ex.: "00001 a 02000".
        """
        return f"{self.initial_number:05d} a {self.final_number:05d}"

    @property
    def title(self) -> str:
        """Identifica o lote nas mensagens.

        Args:
            None.

        Returns:
            str: Ex.: "RIO (00001 a 02000)", ou só a numeração sem sigla.
        """
        if self.acronym:
            return f"{self.acronym} ({self.range_text})"
        return self.range_text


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
