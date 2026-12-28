"""Abre tickets (TB_TICKET) na mesma transação do registro que os origina."""

from typing import cast

from src.infra.events_db import EventsDb
from src.modules.common.models import (
    TICKET_PENDING,
    Ticket,
    TicketEmission,
    TicketFiscal,
    TicketIssue,
    TicketOperation,
)

_OPENED = "ABERTURA"
_OPENED_BY_SYSTEM = "ABERTURA_AUTOMATICA"


class TicketOpeningHandler(EventsDb):
    """Abre o ticket e desfaz a abertura automática que ninguém tratou.

    Os handlers da emissão e do incidente herdam esta classe para abrir o
    ticket com o registro; o do ticket, para a abertura manual.

    Args:
        None.

    Returns:
        TicketOpeningHandler: Handler configurado para abrir a sessão sob demanda.
    """

    def open_ticket(
        self, ticket: Ticket, author_id: int | None, *, automatic: bool
    ) -> int:
        """Grava um ticket pendente, seus vínculos e a abertura no histórico.

        Args:
            ticket (Ticket): Ticket validado.
            author_id (int | None): Fiscal que abre, ou que cadastrou o registro;
                None se não for conhecido.
            automatic (bool): True quando o sistema abre com o registro.

        Returns:
            int: ID_TICKET gravado.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se o insert não devolver o identificador.
        """
        with self._unit_of_work():
            row = self._insert_row(
                Ticket.TABLE,
                {
                    **ticket.columns(),
                    "ID_EVENTO": ticket.event_id,
                    "CO_SITUACAO": TICKET_PENDING,
                },
                returning=("ID_TICKET",),
            )
            if row is None:
                raise RuntimeError(
                    "A inserção do ticket não retornou seu identificador."
                )
            ticket_id = cast(int, row["ID_TICKET"])
            self._insert_links(ticket_id, ticket)
            operation = TicketOperation(
                _OPENED_BY_SYSTEM if automatic else _OPENED, author_id
            )
            self._insert_batch(TicketOperation.TABLE, [operation.columns(ticket_id)])
        return ticket_id

    def delete_untouched_tickets(self, emission_id: int) -> None:
        """Apaga os tickets abertos com a emissão que não tiveram outra operação.

        Os demais ficam, e por isso o banco recusa a exclusão da emissão.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA que será excluída.

        Returns:
            None.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a exclusão.
        """
        with self._unit_of_work():
            links = self._select_batch(
                TicketEmission.TABLE,
                {"ID_EMISSAO_SUSPEITA": emission_id},
                columns=("ID_TICKET",),
            )
            ticket_ids = {row["ID_TICKET"] for row in links}
            treated = self._select_batch(
                TicketOperation.TABLE,
                {
                    "ID_TICKET__in": list(ticket_ids),
                    "CO_OPERACAO__ne": _OPENED_BY_SYSTEM,
                },
                columns=("ID_TICKET",),
            )
            untouched = ticket_ids - {row["ID_TICKET"] for row in treated}
            for table in (
                TicketOperation.TABLE,
                TicketFiscal.TABLE,
                TicketEmission.TABLE,
                TicketIssue.TABLE,
                Ticket.TABLE,
            ):
                self._delete_batch(table, {"ID_TICKET__in": list(untouched)})

    def _insert_links(self, ticket_id: int, ticket: Ticket) -> None:
        """Grava os fiscais, as emissões e os incidentes do ticket.

        Args:
            ticket_id (int): ID_TICKET.
            ticket (Ticket): Ticket validado.

        Returns:
            None.
        """
        self._insert_batch(
            TicketFiscal.TABLE, [item.columns(ticket_id) for item in ticket.fiscais]
        )
        for table, links in (
            (TicketEmission.TABLE, ticket.emissions),
            (TicketIssue.TABLE, ticket.issues),
        ):
            self._insert_batch(
                table, [item.columns(ticket_id, ticket.event_id) for item in links]
            )
