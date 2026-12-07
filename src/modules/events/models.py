"""Tipos de dados e constantes compartilhados pelas classes de eventos."""

from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel

from src.infra.db_handler import DbRow

# Limite de NO_EVENTO, também aplicado ao nome sugerido pela ação.
MAX_NAME_LENGTH = 200

# As chaves são os valores enviados pelo menu de perfis e guardados na sessão;
# os rótulos são exibidos ao usuário. Os papéis globais vêm de TB_ROLES.NA_ROLE
# e só valem quando o usuário ativa o modo correspondente no menu.
DEFAULT_ROLE = "fiscal"
GLOBAL_ROLES = {"admin": "Administrador", "developer": "Desenvolvedor"}
ROLES = {DEFAULT_ROLE: "Fiscal", **GLOBAL_ROLES}


class EventFormData(BaseModel):
    """Agrupa os valores recebidos para cadastrar o evento.

    Os nomes dos campos são os atributos `name` do formulário de evento.

    Args:
        name (str): Nome do evento.
        start_date (str): Data inicial em formato ISO ou texto vazio.
        end_date (str): Data final em formato ISO ou texto vazio.
        latitude (str): Latitude em graus decimais ou texto vazio.
        longitude (str): Longitude em graus decimais ou texto vazio.
        responsible_fiscal_id (str): ID do responsável ou texto vazio.
        labeling_test (str): Indicador de teste e etiquetagem, 0 ou 1.
        notes (str): Texto livre sobre o evento.
        fiscal_ids (list[str]): IDs dos fiscais selecionados.
        action_code (str): Código numérico da ação de inspeção.
        action_receipt (str): Comprovante emitido na consulta da ação.

    Returns:
        EventFormData: Valores ainda sujeitos às regras de validação.
    """

    name: str = ""
    start_date: str = ""
    end_date: str = ""
    latitude: str = ""
    longitude: str = ""
    responsible_fiscal_id: str = ""
    labeling_test: str = "0"
    notes: str = ""
    fiscal_ids: list[str] = []
    action_code: str = ""
    action_receipt: str = ""


class RegistrationError(ValueError):
    """Indica por que o cadastro não foi concluído.

    Args:
        message (str): Motivo da falha.
        municipality (str | None): Município já identificado, se houver.
        unavailable (bool): True quando uma dependência falhou e False quando
            o usuário pode corrigir os dados.

    Returns:
        RegistrationError: Erro com o município para reapresentar no formulário.
    """

    def __init__(
        self,
        message: str,
        municipality: str | None = None,
        *,
        unavailable: bool = False,
    ) -> None:
        super().__init__(message)
        self.municipality = municipality
        self.unavailable = unavailable


@dataclass(frozen=True)
class EventFilters:
    """Filtros da lista de eventos da consulta.

    Args:
        state (str | None): Sigla da UF do município do evento.
        start_date (date | None): Início do período procurado.
        end_date (date | None): Fim do período procurado.

    Returns:
        EventFilters: Filtros; os campos None não restringem a lista.
    """

    state: str | None = None
    start_date: date | None = None
    end_date: date | None = None

    @property
    def is_active(self) -> bool:
        """Indica se algum filtro foi informado.

        Args:
            None.

        Returns:
            bool: True quando há ao menos um filtro.
        """
        return any((self.state, self.start_date, self.end_date))


@dataclass
class EventPermissions:
    """Reúne o modo em uso e o que o usuário pode fazer em cada evento.

    Todos os eventos podem ser consultados por qualquer usuário identificado.
    Os fiscais da equipe registram incidentes, emissões e testes, e o
    coordenador do evento também o edita. No modo elevado (Administrador ou
    Desenvolvedor), tudo vale para qualquer evento, e só ele exclui eventos.

    Args:
        roles (dict[str, str]): Identificadores e rótulos dos modos disponíveis.
        role (str): Modo em uso após verificar a autorização.
        team (dict[int, bool]): Eventos em que o usuário integra a equipe, com
            True quando ele os coordena.
        events (list[DbRow]): ID e nome dos eventos de trabalho, oferecidos no
            seletor do cabeçalho: os da equipe, ou todos no modo elevado.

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

    def can_register(self, event_id: int | None) -> bool:
        """Indica se o usuário pode registrar incidentes, emissões e testes no evento.

        Args:
            event_id (int | None): Identificador do evento.

        Returns:
            bool: True quando o evento está entre os de trabalho.
        """
        return any(event["ID_EVENTO"] == event_id for event in self.events)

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
