"""Consulta e grava emissões suspeitas e suas tabelas anexas."""

from typing import ClassVar

from src.infra.db_handler import DbRow
from src.modules.common.models import Ticket, TicketEmission, TicketFiscal
from src.modules.common.record_handler import TicketedRecordHandler
from src.modules.emissions.models import Emission, EmissionAttachment, EmissionFiscal


class EmissionHandler(TicketedRecordHandler):
    """Lê e grava emissões suspeitas e as listas próprias do formulário.

    Attributes:
        Os mesmos de RecordHandler.
    """

    record = Emission
    fiscal = EmissionFiscal
    attachment = EmissionAttachment
    list_order = "DH_EMISSAO"
    list_columns: ClassVar[tuple[str, ...]] = (
        "DH_EMISSAO",
        "CO_MUNICIPIO_IBGE",
        "DE_LOCAL_REGIAO",
        "CO_IDENTIFICACAO",
        "IC_INTERFERENTE",
        "CO_SITUACAO",
    )

    def list_identifications(self) -> list[DbRow]:
        """Lista as identificações possíveis de uma emissão.

        Args:
            None.

        Returns:
            list[DbRow]: `CO_IDENTIFICACAO` e `DE_IDENTIFICACAO` em ordem de
                descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._list_domain("TB_EMISSAO_SUSPEITA_IDENTIFICACAO", "IDENTIFICACAO")

    def _build_ticket(
        self, record_id: int, event_id: int, fiscais: tuple[TicketFiscal, ...]
    ) -> Ticket:
        """Monta o ticket ligado à emissão.

        Args:
            record_id (int): ID_EMISSAO_SUSPEITA recém-gravado.
            event_id (int): ID_EVENTO.
            fiscais (tuple[TicketFiscal, ...]): Fiscais designados.

        Returns:
            Ticket: Ticket com o vínculo da emissão.
        """
        return Ticket(event_id, fiscais=fiscais, emissions=(TicketEmission(record_id),))

    def delete_emission(self, emission_id: int) -> bool:
        """Exclui a emissão e as tabelas anexas.

        A entidade, os responsáveis e seus vínculos com o evento ficam:
        pertencem à entidade no evento, não à emissão. Os arquivos dos anexos
        são apagados por quem chama, depois da exclusão. O ticket aberto com a
        emissão sai junto enquanto ninguém o tratou; ligada a qualquer outro
        (TB_TICKET_EMISSAO_SUSPEITA), a emissão não é excluída: o banco recusa.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.

        Returns:
            bool: False se a emissão não existir.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a exclusão, como na emissão
                ligada a um ticket.
        """
        where = {"ID_EMISSAO_SUSPEITA": emission_id}
        with self._unit_of_work():
            self.delete_untouched_tickets(emission_id)
            self._delete_children(where)
            self._delete_batch(EmissionAttachment.TABLE, where)
            return bool(self._delete_row(Emission.TABLE, where))
