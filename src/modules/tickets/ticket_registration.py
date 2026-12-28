"""Valida, abre e edita tickets."""

from collections.abc import Collection, Iterator, Mapping
from contextlib import closing, contextmanager

from psycopg import Error
from psycopg.errors import ForeignKeyViolation

from src.infra.db_handler import DbRow
from src.modules.common.models import (
    Ticket,
    TicketEmission,
    TicketFiscal,
    TicketIssue,
    TicketOperation,
)
from src.modules.common.registration import Registration
from src.modules.tickets.models import TicketError, TicketFormData
from src.modules.tickets.ticket_handler import TicketHandler

_EDITED = "EDICAO"


@contextmanager
def translate_db_error() -> Iterator[None]:
    """Traduz falhas do banco em mensagens para as telas de ticket.

    Args:
        None.

    Returns:
        Iterator[None]: Contexto da operação.

    Raises:
        TicketError: Se o banco rejeitar a gravação.
    """
    try:
        yield
    except ForeignKeyViolation as error:
        raise TicketError(
            "Um dos valores escolhidos não existe mais. "
            "Recarregue a página e tente novamente."
        ) from error
    except Error as error:
        raise TicketError(
            "Não foi possível gravar o ticket no banco de dados.", unavailable=True
        ) from error


class TicketRegistration(Registration):
    """Aplica as regras da abertura manual e da edição de um ticket.

    A autorização (equipe do evento, coordenador ou modo elevado) é conferida
    pela rota antes de chamar esta classe.

    Args:
        None.

    Returns:
        TicketRegistration: Fluxo de cadastro, sem estado próprio.
    """

    error = TicketError

    def register(
        self,
        data: TicketFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, object],
        author_id: int,
    ) -> int:
        """Valida e abre um ticket pendente.

        Args:
            data (TicketFormData): Valores recebidos do formulário.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, object]): `priorities`, `emissions` e
                `issues`, lidos pelo TicketHandler.
            author_id (int): Fiscal que abre.

        Returns:
            int: ID_TICKET gravado.

        Raises:
            TicketError: Se os dados forem inválidos ou o banco falhar.
        """
        ticket = self._validate(data, event_id, team, options)
        with translate_db_error(), closing(TicketHandler()) as handler:
            return handler.open_ticket(ticket, author_id, automatic=False)

    def update(
        self,
        saved: DbRow,
        data: TicketFormData,
        team: Collection[int],
        options: Mapping[str, object],
        author_id: int,
    ) -> None:
        """Valida e atualiza um ticket pendente, com uma operação por campo alterado.

        Sem mudança, nada é gravado nem registrado no histórico.

        Args:
            saved (DbRow): Ticket lido por TicketHandler.get_ticket.
            data (TicketFormData): Valores recebidos do formulário.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, object]): Os mesmos de register.
            author_id (int): Fiscal que edita.

        Returns:
            None.

        Raises:
            TicketError: Se os dados forem inválidos, o ticket não estiver mais
                pendente ou o banco falhar.
        """
        ticket = self._validate(data, int(str(saved["ID_EVENTO"])), team, options)
        operations = self._changes(saved, ticket, author_id)
        if not operations:
            return
        with translate_db_error(), closing(TicketHandler()) as handler:
            found = handler.update_ticket(
                int(str(saved["ID_TICKET"])), ticket, operations
            )
        if not found:
            raise TicketError("Só um ticket pendente pode ser editado.")

    # --- Validação ---

    def _validate(
        self,
        data: TicketFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, object],
    ) -> Ticket:
        """Confere todos os campos e monta o ticket a gravar.

        Args:
            data (TicketFormData): Valores recebidos.
            event_id (int): Evento do ticket.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, object]): Valores válidos das listas.

        Returns:
            Ticket: Ticket validado.

        Raises:
            TicketError: Na primeira regra violada.
        """
        priority = self._choice(
            data.priority_code, options["priorities"], "Escolha a prioridade do ticket."
        )
        notes = data.notes.strip() or None
        emissions = self._validate_records(
            data.emission_ids, options["emissions"], "ID_EMISSAO_SUSPEITA"
        )
        issues = self._validate_records(
            data.issue_ids, options["issues"], "ID_INCIDENTE"
        )
        if not (notes or emissions or issues):
            raise TicketError(
                "Descreva o problema ou vincule uma emissão ou um incidente."
            )
        fiscais = self._validate_fiscais(data.fiscal_ids, team)
        return Ticket(
            event_id,
            priority_code=priority,
            notes=notes,
            fiscais=tuple(TicketFiscal(item) for item in fiscais),
            emissions=tuple(TicketEmission(item) for item in emissions),
            issues=tuple(TicketIssue(item) for item in issues),
        )

    def _validate_records(
        self, values: list[str], records: list[DbRow], key: str
    ) -> list[int]:
        """Exige que os registros vinculados sejam do evento.

        Args:
            values (list[str]): IDs recebidos.
            records (list[DbRow]): Registros do evento.
            key (str): Chave do registro, como ID_INCIDENTE.

        Returns:
            list[int]: IDs únicos em ordem crescente.

        Raises:
            TicketError: Se algum não for do evento.
        """
        chosen = set(values)
        if not chosen <= self._values(records, key):
            raise TicketError("Só registros do evento podem ser vinculados ao ticket.")
        return sorted(int(value) for value in chosen)

    @staticmethod
    def _changes(saved: DbRow, ticket: Ticket, author_id: int) -> list[TicketOperation]:
        """Compara o ticket gravado com o novo, campo a campo.

        Args:
            saved (DbRow): Ticket lido por TicketHandler.get_ticket.
            ticket (Ticket): Novos dados validados.
            author_id (int): Fiscal que edita.

        Returns:
            list[TicketOperation]: Uma operação por campo alterado, com o valor
                anterior e o novo; os vínculos vão como IDs separados por vírgula.
        """

        def joined(ids: list[int]) -> str | None:
            return ", ".join(str(item) for item in ids) or None

        fields = {
            "CO_PRIORIDADE": (saved["CO_PRIORIDADE"], ticket.priority_code),
            "TX_OBSERVACAO": (saved["TX_OBSERVACAO"], ticket.notes),
            "ID_FISCAL": (
                joined(saved["ID_FISCAIS"]),
                joined([item.fiscal_id for item in ticket.fiscais]),
            ),
            "ID_EMISSAO_SUSPEITA": (
                joined(saved["EMISSOES"]),
                joined([item.emission_id for item in ticket.emissions]),
            ),
            "ID_INCIDENTE": (
                joined(saved["INCIDENTES"]),
                joined([item.issue_id for item in ticket.issues]),
            ),
        }
        return [
            TicketOperation(
                _EDITED,
                author_id,
                field_name=name,
                previous_value=previous,
                new_value=new,
            )
            for name, (previous, new) in fields.items()
            if (previous or None) != (new or None)
        ]
