"""Consulta e grava incidentes e suas tabelas anexas."""

from typing import ClassVar

from src.infra.db_handler import DbRow
from src.modules.common.models import Ticket, TicketFiscal, TicketIssue
from src.modules.common.record_handler import TicketedRecordHandler
from src.modules.issues.models import Issue, IssueAttachment, IssueFiscal


class IssueHandler(TicketedRecordHandler):
    """Lê e grava incidentes e as listas próprias do formulário.

    Attributes:
        Os mesmos de RecordHandler.
    """

    record = Issue
    fiscal = IssueFiscal
    attachment = IssueAttachment
    list_columns: ClassVar[tuple[str, ...]] = (
        "CO_TIPO_INCIDENTE",
        "CO_SITUACAO",
        "CO_MUNICIPIO_IBGE",
        "DE_LOCAL",
    )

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
        return self._list_domain("TB_TIPO_INCIDENTE", "TIPO_INCIDENTE")

    def _build_ticket(
        self, record_id: int, event_id: int, fiscais: tuple[TicketFiscal, ...]
    ) -> Ticket:
        """Monta o ticket ligado ao incidente.

        Args:
            record_id (int): ID_INCIDENTE recém-gravado.
            event_id (int): ID_EVENTO.
            fiscais (tuple[TicketFiscal, ...]): Fiscais designados.

        Returns:
            Ticket: Ticket com o vínculo do incidente.
        """
        return Ticket(event_id, fiscais=fiscais, issues=(TicketIssue(record_id),))
