"""Consulta as listas do formulário e grava incidentes e suas tabelas anexas."""

from typing import cast

from src.infra.db_handler import DbRow
from src.modules.common.frequency_handler import FrequencyHandler
from src.modules.common.models import Ticket, TicketFiscal, TicketIssue
from src.modules.common.municipality_handler import MunicipalityHandler
from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.common.ticket_opening_handler import TicketOpeningHandler
from src.modules.issues.models import Issue, IssueAttachment, IssueFiscal


class IssueHandler(
    ResponsibleHandler, FrequencyHandler, MunicipalityHandler, TicketOpeningHandler
):
    """Lê as listas próprias do formulário de incidente e grava o incidente.

    Herda os handlers da entidade, do responsável, da frequência emitida, do
    município e da abertura de tickets: o incidente, a entidade nova, os
    responsáveis, as frequências e o ticket são gravados na mesma conexão e
    transação.

    Args:
        None.

    Returns:
        IssueHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Listas do formulário ---

    def list_types(self) -> list[DbRow]:
        """Lista os tipos de incidente (BSR, ERB Fake).

        Args:
            None.

        Returns:
            list[DbRow]: `CO_TIPO_INCIDENTE` e `DE_TIPO_INCIDENTE` em ordem de
                descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_TIPO_INCIDENTE",
            columns=("CO_TIPO_INCIDENTE", "DE_TIPO_INCIDENTE"),
            order_by=(("DE_TIPO_INCIDENTE", "ASC"),),
        )

    def list_statuses(self) -> list[DbRow]:
        """Lista as situações de um incidente (Pendente, Relatada).

        TB_SITUACAO é a mesma das emissões suspeitas.

        Args:
            None.

        Returns:
            list[DbRow]: `CO_SITUACAO` e `DE_SITUACAO` em ordem de descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_SITUACAO",
            columns=("CO_SITUACAO", "DE_SITUACAO"),
            order_by=(("DE_SITUACAO", "ASC"),),
        )

    # --- Gravação ---

    def insert_issue(self, issue: Issue, author_id: int) -> int:
        """Grava o incidente com as tabelas filhas e abre o ticket que o trata.

        Os fiscais do incidente são os designados no ticket. Tudo ocorre em uma única transação: uma falha não deixa nada gravado.

        Args:
            issue (Issue): Incidente validado.
            author_id (int): Fiscal que cadastra, autor da abertura do ticket.

        Returns:
            int: ID_INCIDENTE gravado.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se o insert não devolver o identificador.
        """
        with self._unit_of_work():
            entity_id = None
            if issue.entity is not None:
                entity_id = self.save_entity(issue.entity)
                self.link_responsibles(issue.event_id, entity_id, issue.responsibles)
            columns = {**issue.columns(entity_id), "ID_EVENTO": issue.event_id}
            if issue.created_at is not None:
                columns["DH_CRIACAO"] = issue.created_at
            row = self._insert_row(Issue.TABLE, columns, returning=("ID_INCIDENTE",))
            if row is None:
                raise RuntimeError(
                    "A inserção do incidente não retornou seu identificador."
                )
            issue_id = cast(int, row["ID_INCIDENTE"])
            self.insert_frequencies(
                issue.frequencies, issue.event_id, issue_id=issue_id
            )
            self._insert_batch(
                IssueFiscal.TABLE, [item.columns(issue_id) for item in issue.fiscais]
            )
            self._insert_batch(
                IssueAttachment.TABLE,
                [item.columns(issue_id) for item in issue.attachments],
            )
            self.open_ticket(
                Ticket(
                    issue.event_id,
                    fiscais=tuple(TicketFiscal(i.fiscal_id) for i in issue.fiscais),
                    issues=(TicketIssue(issue_id),),
                ),
                author_id,
                automatic=True,
            )
        return issue_id
