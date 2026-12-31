"""Abre tickets (TB_TICKET) e mantém a situação dos registros que eles tratam."""

from collections.abc import Collection

from src.infra.events_db import EventsDb
from src.modules.common.models import (
    RECORD_PENDING,
    RECORD_SETTLED,
    TICKET_CLOSED,
    TICKET_PENDING,
    Ticket,
    TicketEmission,
    TicketFiscal,
    TicketIssue,
    TicketOperation,
)

_OPENED = "ABERTURA"
_OPENED_BY_SYSTEM = "ABERTURA_AUTOMATICA"
# Tabela do registro e chave dele, por tabela do vínculo com o ticket.
_RECORDS = {
    TicketEmission.TABLE: ("TB_EMISSAO_SUSPEITA", "ID_EMISSAO_SUSPEITA"),
    TicketIssue.TABLE: ("TB_INCIDENTE", "ID_INCIDENTE"),
}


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

        Um registro já concluído volta a pendente com o novo ticket.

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
            ticket_id = self._insert_returning(
                Ticket.TABLE,
                {
                    **ticket.columns(),
                    "ID_EVENTO": ticket.event_id,
                    "CO_SITUACAO": TICKET_PENDING,
                },
                "ID_TICKET",
            )
            self._insert_links(ticket_id, ticket)
            operation = TicketOperation(
                _OPENED_BY_SYSTEM if automatic else _OPENED, author_id
            )
            self._insert_batch(TicketOperation.TABLE, [operation.columns(ticket_id)])
            self._sync_records(
                TicketEmission.TABLE, [item.emission_id for item in ticket.emissions]
            )
            self._sync_records(
                TicketIssue.TABLE, [item.issue_id for item in ticket.issues]
            )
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

    def _sync_records(self, link_table: str, record_ids: Collection[int]) -> None:
        """Leva aos registros a situação dos tickets que os tratam.

        Fica pendente o registro com algum ticket aberto e concluído o que tem
        todos concluídos. O que não está em ticket nenhum não muda.

        Args:
            link_table (str): Tabela do vínculo, chave de `_RECORDS`.
            record_ids (Collection[int]): Emissões ou incidentes a conferir.

        Returns:
            None.
        """
        if not record_ids:
            return
        record_table, key = _RECORDS[link_table]
        where = {f"{key}__in": sorted(record_ids)}
        # Bloqueia os registros antes de ler os tickets: se dois que os dividem
        # mudarem juntos, o segundo já vê o primeiro.
        self._select_batch(
            record_table,
            where,
            columns=(key,),
            order_by=((key, "ASC"),),
            for_update=True,
        )
        links = self._select_batch(
            link_table,
            where,
            columns={
                key: (link_table, key),
                "CO_SITUACAO": (Ticket.TABLE, "CO_SITUACAO"),
            },
            join=(Ticket.TABLE, "ID_TICKET", "ID_TICKET"),
        )
        still_open = {row[key] for row in links if row["CO_SITUACAO"] != TICKET_CLOSED}
        settled = {row[key] for row in links} - still_open
        for status, ids in ((RECORD_PENDING, still_open), (RECORD_SETTLED, settled)):
            if ids:
                self._update_batch(
                    record_table, {"CO_SITUACAO": status}, {f"{key}__in": sorted(ids)}
                )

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
