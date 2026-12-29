"""Conduz o tratamento do ticket: relato, conclusão, encerramento e devolução."""

from contextlib import closing
from dataclasses import dataclass

from src.modules.common.models import (
    TICKET_CLOSED,
    TICKET_DONE_BY_FISCAL,
    TICKET_PENDING,
    TicketOperation,
)
from src.modules.common.registration import Registration
from src.modules.tickets.models import TICKET_FAILURE, TicketError
from src.modules.tickets.ticket_handler import TicketHandler


@dataclass(frozen=True)
class TicketAction:
    """Uma operação do tratamento e as condições em que ela vale.

    Args:
        operation_code (str): CO_OPERACAO registrada em TL_TICKET.
        allowed_statuses (tuple[str, ...]): Situações em que a operação vale.
        new_status (str | None): Nova CO_SITUACAO; None quando não muda.
        needs_coordinator (bool): True quando só o coordenador do evento ou o
            modo elevado a faz.
        required_message (str | None): Mensagem quando falta o texto; None
            quando o texto é opcional.
        success (str): Aviso exibido depois da gravação.

    Returns:
        TicketAction: Regra da operação.
    """

    operation_code: str
    allowed_statuses: tuple[str, ...]
    new_status: str | None
    needs_coordinator: bool
    required_message: str | None
    success: str


# Pelo nome usado no endereço (/tickets/{id}/{ação}).
TICKET_ACTIONS = {
    "relatar": TicketAction(
        "RELATO",
        (TICKET_PENDING, TICKET_DONE_BY_FISCAL),
        None,
        False,
        "Escreva o relato.",
        "O relato foi registrado no histórico.",
    ),
    "concluir": TicketAction(
        "CONCLUSAO_FISCAL",
        (TICKET_PENDING,),
        TICKET_DONE_BY_FISCAL,
        False,
        "Descreva a providência tomada.",
        "O ticket foi concluído e aguarda o coordenador.",
    ),
    "encerrar": TicketAction(
        "CONCLUSAO_COORD",
        (TICKET_DONE_BY_FISCAL,),
        TICKET_CLOSED,
        True,
        None,
        "O ticket foi encerrado.",
    ),
    "devolver": TicketAction(
        "DEVOLUCAO",
        (TICKET_DONE_BY_FISCAL,),
        TICKET_PENDING,
        True,
        "Informe o motivo da devolução.",
        "O ticket voltou aos fiscais como pendente.",
    ),
}


class TicketWorkflow(Registration):
    """Aplica as operações de tratamento e grava pelo TicketHandler.

    Args:
        None.

    Returns:
        TicketWorkflow: Fluxo de tratamento, sem estado próprio.
    """

    error = TicketError
    failure_message = TICKET_FAILURE

    @staticmethod
    def list_available(status: str, can_coordinate: bool) -> set[str]:
        """Lista as operações que o usuário pode fazer no ticket agora.

        Args:
            status (str): CO_SITUACAO do ticket.
            can_coordinate (bool): True para o coordenador do evento ou no
                modo elevado.

        Returns:
            set[str]: Chaves de TICKET_ACTIONS.
        """
        return {
            name
            for name, action in TICKET_ACTIONS.items()
            if status in action.allowed_statuses
            and (can_coordinate or not action.needs_coordinator)
        }

    def apply(
        self,
        ticket_id: int,
        status: str,
        action: TicketAction,
        content: str,
        author_id: int,
    ) -> None:
        """Registra a operação e muda a situação do ticket, se for o caso.

        Args:
            ticket_id (int): ID_TICKET.
            status (str): CO_SITUACAO lida, gravada no histórico como anterior.
            action (TicketAction): Operação já autorizada pela rota.
            content (str): Relato, providência ou motivo.
            author_id (int): Fiscal que faz a operação.

        Returns:
            None.

        Raises:
            TicketError: Se faltar o texto, o ticket tiver mudado de situação ou
                o banco falhar.
        """
        text = content.strip()
        if action.required_message and not text:
            raise TicketError(action.required_message)
        moves = action.new_status is not None
        operation = TicketOperation(
            action.operation_code,
            author_id,
            content=text or None,
            field_name="CO_SITUACAO" if moves else None,
            previous_value=status if moves else None,
            new_value=action.new_status,
        )
        # Só vale na situação que o usuário viu: evita concluir o que já mudou.
        allowed = {status} & set(action.allowed_statuses)
        with self._translate_db_error(), closing(TicketHandler()) as handler:
            moved = bool(allowed) and handler.move_ticket(
                ticket_id, allowed, action.new_status, operation
            )
        if not moved:
            raise TicketError(
                "O ticket mudou de situação. Confira o histórico e tente novamente."
            )
