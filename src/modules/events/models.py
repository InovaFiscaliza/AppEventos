"""Tipos de dados e constantes compartilhados pelas classes de eventos."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import ClassVar
from zoneinfo import ZoneInfo

from pydantic import Field

from src.infra.db_handler import DbRow
from src.modules.common.models import RegistrationError
from src.modules.tagging.models import LabelFieldsData, LabelRangesData

# Limite de NO_EVENTO, também aplicado ao nome sugerido pela ação.
MAX_NAME_LENGTH = 200
# Limite de NO_GRUPO_EVENTO.
MAX_GROUP_NAME_LENGTH = 200

# As chaves são os valores enviados pelo menu de perfis e guardados na sessão;
# os rótulos são exibidos ao usuário. Os papéis globais vêm de TB_ROLES.NA_ROLE
# e só valem quando o usuário ativa o modo correspondente no menu.
DEFAULT_ROLE = "fiscal"
GLOBAL_ROLES = {"admin": "Administrador", "developer": "Desenvolvedor"}
ROLES = {DEFAULT_ROLE: "Fiscal", **GLOBAL_ROLES}
# Situação e período dos eventos são calculados no horário de Brasília.
_TIMEZONE = ZoneInfo("America/Sao_Paulo")


@dataclass(frozen=True)
class Event:
    """Evento a gravar em TB_EVENTO, já validado.

    A equipe (TB_EVENTO_FISCAL) e os lotes de etiquetas são gravados junto,
    mas chegam ao EventHandler à parte: a equipe muda com regras próprias na
    edição, e os lotes só existem no cadastro.

    Args:
        name (str): NO_EVENTO.
        start_date (date): DT_INICIO.
        end_date (date): DT_FIM.
        latitude (Decimal): VR_LATITUDE, com seis casas.
        longitude (Decimal): VR_LONGITUDE, com seis casas.
        municipality_ibge_code (int): CO_MUNICIPIO_IBGE do ponto.
        state (str): SG_UF, a UF do município.
        responsible_fiscal_id (int | None): ID_FISCAL_RESPONSAVEL; None só
            até o responsável novo da ação ser gravado em TB_FISCAL.
        has_labeling_test (bool): IC_TESTE_ETIQUETAGEM.
        notes (str | None): TX_OBSERVACAO.
        inspection_action_code (int | None): CO_ACAO_INSPECAO; None enquanto o
            evento não tem ação.
        inspection_action (str | None): TX_ACAO_INSPECAO, o identificador da ação.
        event_group_id (int | None): ID_GRUPO_EVENTO; None no evento isolado.
        id (int | None): ID_EVENTO; None antes de gravar.

    Returns:
        Event: Evento pronto para o EventHandler.
    """

    TABLE: ClassVar[str] = "TB_EVENTO"

    name: str
    start_date: date
    end_date: date
    latitude: Decimal
    longitude: Decimal
    municipality_ibge_code: int
    state: str
    responsible_fiscal_id: int | None
    has_labeling_test: bool
    notes: str | None
    inspection_action_code: int | None
    inspection_action: str | None
    event_group_id: int | None = None
    id: int | None = None

    def columns(self) -> dict[str, object]:
        """Monta as colunas editáveis de TB_EVENTO.

        ID_EVENTO, DH_CRIACAO e IC_ATIVO vêm do banco.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "NO_EVENTO": self.name,
            "DT_INICIO": self.start_date,
            "DT_FIM": self.end_date,
            "VR_LATITUDE": self.latitude,
            "VR_LONGITUDE": self.longitude,
            "CO_MUNICIPIO_IBGE": self.municipality_ibge_code,
            "SG_UF": self.state,
            "ID_FISCAL_RESPONSAVEL": self.responsible_fiscal_id,
            "IC_TESTE_ETIQUETAGEM": int(self.has_labeling_test),
            "TX_OBSERVACAO": self.notes,
            "CO_ACAO_INSPECAO": self.inspection_action_code,
            "TX_ACAO_INSPECAO": self.inspection_action,
            "ID_GRUPO_EVENTO": self.event_group_id,
        }


@dataclass(frozen=True)
class EventSummary:
    """Evento gravado, com o município e o coordenador já resolvidos.

    É o que a lista de consulta exibe, montado por list_summaries; não é
    gravado. Período e situação vêm das datas, a cada leitura.

    Args:
        id (int): ID_EVENTO.
        name (str): NO_EVENTO.
        start_date (date | None): DT_INICIO.
        end_date (date | None): DT_FIM.
        municipality (str | None): Município e UF para exibição, como
            "Salvador (BA)"; None sem local.
        state (str | None): SG_UF do município.
        coordinator (str | None): Nome do fiscal responsável.
        is_active (bool): False quando o evento foi excluído (IC_ATIVO = 0).
        group_id (int | None): ID_GRUPO_EVENTO; None no evento isolado.

    Returns:
        EventSummary: Evento pronto para exibir e filtrar.
    """

    id: int
    name: str
    start_date: date | None
    end_date: date | None
    municipality: str | None
    state: str | None
    coordinator: str | None
    is_active: bool
    group_id: int | None = None

    @classmethod
    def from_row(cls, row: DbRow) -> "EventSummary":
        """Converte uma linha de EventHandler.list_summaries.

        Args:
            row (DbRow): Colunas de TB_EVENTO com `MUNICIPIO`, `SG_UF` e
                `COORDENADOR`. `ID_GRUPO_EVENTO` é opcional.

        Returns:
            EventSummary: Evento tipado.
        """
        return cls(
            id=row["ID_EVENTO"],
            name=row["NO_EVENTO"],
            start_date=row["DT_INICIO"],
            end_date=row["DT_FIM"],
            municipality=row["MUNICIPIO"],
            state=row["SG_UF"],
            coordinator=row["COORDENADOR"],
            is_active=row["IC_ATIVO"] == 1,
            group_id=row.get("ID_GRUPO_EVENTO"),
        )

    @property
    def period(self) -> str:
        """Descreve o período do evento.

        Args:
            None.

        Returns:
            str: Uma data, um intervalo ou "Período não informado".
        """
        dates = [f"{day:%d/%m/%Y}" for day in (self.start_date, self.end_date) if day]
        # dict.fromkeys evita repetir a data de um evento de um dia.
        return " a ".join(dict.fromkeys(dates)) or "Período não informado"

    @property
    def status(self) -> str:
        """Situa o evento em relação à data de hoje, em Brasília.

        Args:
            None.

        Returns:
            str: O mesmo que status_on para a data de hoje.
        """
        return self.status_on(datetime.now(_TIMEZONE).date())

    def status_on(self, today: date) -> str:
        """Situa o evento em relação a uma data; os dias de início e fim contam.

        Os valores também compõem classes CSS da lista (`consulta-<situação>`).

        Args:
            today (date): Data de referência.

        Returns:
            str: "previsto", "andamento", "encerrado" ou vazio quando faltam datas.
        """
        if self.start_date and today < self.start_date:
            return "previsto"
        if self.end_date and today > self.end_date:
            return "encerrado"
        return "andamento" if self.start_date and self.end_date else ""


@dataclass(frozen=True)
class EventGroup:
    """Grupo de eventos, como as sedes da Copa do Mundo (TB_GRUPO_EVENTO).

    O grupo é dono da numeração de etiquetas compartilhada pelas sedes.

    Args:
        id (int | None): ID_GRUPO_EVENTO; None antes de gravar.
        name (str): NO_GRUPO_EVENTO.
        has_labeling_test (bool): IC_TESTE_ETIQUETAGEM.

    Returns:
        EventGroup: Grupo de eventos tipado.
    """

    TABLE: ClassVar[str] = "TB_GRUPO_EVENTO"

    id: int | None
    name: str
    has_labeling_test: bool = False

    @classmethod
    def from_row(cls, row: DbRow) -> "EventGroup":
        """Converte uma linha de TB_GRUPO_EVENTO.

        Args:
            row (DbRow): `ID_GRUPO_EVENTO`, `NO_GRUPO_EVENTO` e
                `IC_TESTE_ETIQUETAGEM`.

        Returns:
            EventGroup: Grupo tipado.
        """
        return cls(
            id=row["ID_GRUPO_EVENTO"],
            name=row["NO_GRUPO_EVENTO"],
            has_labeling_test=row["IC_TESTE_ETIQUETAGEM"] == 1,
        )

    def columns(self) -> dict[str, object]:
        """Monta as colunas editáveis de TB_GRUPO_EVENTO.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores; o ID vem do banco.
        """
        return {
            "NO_GRUPO_EVENTO": self.name,
            "IC_TESTE_ETIQUETAGEM": int(self.has_labeling_test),
        }


class EventGroupFormData(LabelFieldsData):
    """Campos do formulário de grupo de eventos, como texto.

    As etiquetas valem em todos os eventos, são proibidas neles ou aguardam o
    evento da sede do prefixo.

    Args:
        name (str): Nome do grupo.
        has_labeling_test (str): Indicador de teste e etiquetagem, 0 ou 1.

    Returns:
        EventGroupFormData: Valores recebidos, ainda sem validação.
    """

    name: str = ""
    has_labeling_test: str = "0"


class EventGroupEditData(LabelRangesData):
    """Campos da edição do grupo na Consulta, como texto.

    Os lotes gravados vêm em listas paralelas, uma posição por faixa; os campos
    de LabelRangesData são as faixas novas.

    Args:
        name (str): Nome do grupo.
        has_labeling_test (str): Indicador de teste e etiquetagem, 0 ou 1.
        batch_ids (list[str]): ID_LOTE_ETIQUETA de cada faixa gravada.
        batch_acronyms (list[str]): Prefixo de cada faixa; vazio sem prefixo.
        batch_initial_numbers (list[str]): Primeira etiqueta de cada faixa.
        batch_final_numbers (list[str]): Última etiqueta de cada faixa.
        batch_event_ids (list[str]): Evento da sede ligado a cada faixa; vazio
            quando aguarda ou quando o lote vale em todo o grupo.
        deleted_batch_ids (list[str]): Faixas marcadas para excluir.
        label_event_ids (list[str]): Evento de cada faixa nova permitida em um
            local; vazio nas outras e quando o evento ainda não foi cadastrado.

    Returns:
        EventGroupEditData: Valores recebidos, ainda sem validação.
    """

    name: str = ""
    has_labeling_test: str = "0"
    batch_ids: list[str] = Field(default_factory=list)
    batch_acronyms: list[str] = Field(default_factory=list)
    batch_initial_numbers: list[str] = Field(default_factory=list)
    batch_final_numbers: list[str] = Field(default_factory=list)
    batch_event_ids: list[str] = Field(default_factory=list)
    deleted_batch_ids: list[str] = Field(default_factory=list)
    label_event_ids: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class SuggestedTeam:
    """Equipe da ação do eFiscaliza, separada entre cadastrados e novos.

    Os fiscais novos ainda não existem em TB_FISCAL: só têm o nome, que será
    gravado quando o evento for salvo.

    Args:
        responsible_id (int | None): ID do responsável cadastrado.
        new_responsible (str | None): Nome do responsável ainda não cadastrado.
            No máximo um entre responsible_id e new_responsible é preenchido.
        participant_ids (tuple[int, ...]): IDs dos participantes cadastrados, sem
            o responsável.
        new_participants (tuple[str, ...]): Nomes dos participantes ainda não
            cadastrados, sem o responsável.
        is_incomplete (bool): True quando algum fiscal da ação ficou de fora, por
            haver vários responsáveis ou homônimos locais.

    Returns:
        SuggestedTeam: Responsável e participantes sugeridos.
    """

    responsible_id: int | None
    new_responsible: str | None
    participant_ids: tuple[int, ...]
    new_participants: tuple[str, ...]
    is_incomplete: bool


class EventFormData(LabelFieldsData):
    """Agrupa os valores recebidos para cadastrar o evento.

    Os nomes dos campos são os atributos `name` do formulário de evento. As
    etiquetas proibidas de LabelFieldsData só valem no evento fora de grupo, porque
    num grupo elas são do grupo.

    Args:
        name (str): Nome do evento.
        start_date (str): Data inicial em formato ISO ou texto vazio.
        end_date (str): Data final em formato ISO ou texto vazio.
        latitude (str): Latitude em graus decimais ou texto vazio.
        longitude (str): Longitude em graus decimais ou texto vazio.
        responsible_fiscal_id (str): ID do responsável ou texto vazio.
        has_labeling_test (str): Indicador de teste e etiquetagem, 0 ou 1.
        in_group (str): 1 se o evento faz parte de um grupo de eventos, 0 se não.
        event_group_id (str): ID_GRUPO_EVENTO escolhido, ou texto vazio. Só
            vale quando `in_group` é 1.
        notes (str): Texto livre sobre o evento.
        fiscal_ids (list[str]): IDs dos fiscais selecionados.
        new_responsible_name (str): Nome do responsável ainda não cadastrado, vindo
            da ação, ou texto vazio. Exclui responsible_fiscal_id.
        new_fiscal_names (list[str]): Nomes dos demais fiscais da ação ainda não
            cadastrados, gravados em TB_FISCAL junto com o evento.
        inspection_action_code (str): Código numérico da ação de inspeção; vazio
            enquanto o evento não tem ação.
        action_receipt (str): Comprovante emitido na consulta da ação.
        linked_batch_ids (list[str]): ID_LOTE_ETIQUETA dos lotes do grupo marcados
            para o evento.
        own_batch_ids (list[str]): Lotes que já eram do evento quando a edição foi
            aberta. Os que não estiverem em `linked_batch_ids` voltam ao grupo.

    Returns:
        EventFormData: Valores ainda sujeitos às regras de validação.
    """

    name: str = ""
    start_date: str = ""
    end_date: str = ""
    latitude: str = ""
    longitude: str = ""
    responsible_fiscal_id: str = ""
    has_labeling_test: str = "0"
    in_group: str = "0"
    event_group_id: str = ""
    notes: str = ""
    fiscal_ids: list[str] = Field(default_factory=list)
    new_responsible_name: str = ""
    new_fiscal_names: list[str] = Field(default_factory=list)
    inspection_action_code: str = ""
    action_receipt: str = ""
    linked_batch_ids: list[str] = Field(default_factory=list)
    own_batch_ids: list[str] = Field(default_factory=list)


class EventError(RegistrationError):
    """Indica por que o cadastro do evento ou do grupo não foi concluído.

    Args:
        message (str): Motivo da falha.
        municipality (str | None): Município já identificado, se houver.
        unavailable (bool): True quando uma dependência falhou e False quando
            o usuário pode corrigir os dados.

    Returns:
        EventError: Erro com o município para reapresentar no formulário.
    """

    def __init__(
        self,
        message: str,
        municipality: str | None = None,
        *,
        unavailable: bool = False,
    ) -> None:
        super().__init__(message, unavailable=unavailable)
        self.municipality = municipality


@dataclass
class EventPermissions:
    """Reúne o modo em uso e o que o usuário pode fazer em cada evento.

    Todos os eventos ativos podem ser escolhidos e consultados por qualquer
    usuário identificado. Os fiscais da equipe registram incidentes, emissões e testes, e o
    coordenador do evento também o edita. No modo elevado (Administrador ou
    Desenvolvedor), tudo vale para qualquer evento, e só ele cadastra e exclui
    eventos.

    Args:
        roles (dict[str, str]): Identificadores e rótulos dos modos disponíveis.
        role (str): Modo em uso após verificar a autorização.
        team (dict[int, bool]): Eventos em que o usuário integra a equipe, com
            True quando ele os coordena.
        events (list[DbRow]): ID e nome de todos os eventos ativos, oferecidos
            no seletor do cabeçalho. Escolher um não dá permissão de registrar.

    Returns:
        EventPermissions: Permissões da sessão autenticada.
    """

    roles: dict[str, str]
    role: str
    team: dict[int, bool]
    events: list[DbRow]

    @property
    def is_elevated(self) -> bool:
        """Indica se o modo Administrador ou Desenvolvedor está em uso.

        Args:
            None.

        Returns:
            bool: True no modo elevado.
        """
        return self.role in GLOBAL_ROLES

    @property
    def work_events(self) -> list[DbRow]:
        """Lista os eventos em que o usuário pode registrar.

        Args:
            None.

        Returns:
            list[DbRow]: Os de `events` em que ele é da equipe, ou todos no
                modo elevado.
        """
        return [
            event
            for event in self.events
            if self.is_elevated or event["ID_EVENTO"] in self.team
        ]

    def can_view(self, event_id: int | None) -> bool:
        """Indica se o evento pode ser escolhido para consulta.

        Args:
            event_id (int | None): Identificador do evento.

        Returns:
            bool: True em qualquer evento ativo, mesmo fora da equipe.
        """
        return any(event["ID_EVENTO"] == event_id for event in self.events)

    def can_register(self, event_id: int | None) -> bool:
        """Indica se o usuário pode registrar incidentes, emissões e testes no evento.

        Args:
            event_id (int | None): Identificador do evento.

        Returns:
            bool: True na equipe do evento ou no modo elevado, se ele estiver ativo.
        """
        return any(event["ID_EVENTO"] == event_id for event in self.work_events)

    def can_edit(self, event_id: int) -> bool:
        """Indica se o usuário pode editar o evento.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            bool: True para o coordenador do evento ou no modo elevado.
        """
        return self.is_elevated or self.team.get(event_id, False)

    def can_delete(self, event_id: int) -> bool:
        """Indica se o usuário pode excluir o evento.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            bool: True no modo Administrador ou Desenvolvedor, em qualquer evento.
        """
        return self.is_elevated

    def can_create_event(self) -> bool:
        """Indica se o usuário pode cadastrar eventos e grupos de eventos.

        Args:
            None.

        Returns:
            bool: True no modo Administrador ou Desenvolvedor.
        """
        return self.is_elevated

    def can_manage_label_batches(self) -> bool:
        """Indica se o usuário pode cadastrar, ligar e excluir lotes de etiquetas.

        Args:
            None.

        Returns:
            bool: True no modo Administrador ou Desenvolvedor.
        """
        return self.is_elevated
