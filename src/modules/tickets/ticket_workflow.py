"""Conduz o tratamento do ticket: comentário, relato, conclusão e reabertura."""

from collections.abc import Collection, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from typing import cast

from src.infra.db_handler import DbRow
from src.modules.common.models import (
    TICKET_CLOSED,
    TICKET_IN_PROGRESS,
    TICKET_PENDING,
    TICKET_REPORTED,
    AttachmentUpload,
    TicketOperation,
)
from src.modules.common.registration import Registration
from src.modules.tickets.models import (
    TICKET_FAILURE,
    TicketError,
    TicketTreatmentData,
)
from src.modules.tickets.ticket_attachments import TicketAttachments
from src.modules.tickets.ticket_handler import TicketHandler


@dataclass(frozen=True, kw_only=True)
class TicketAction:
    """Uma operação do tratamento e as condições em que ela vale.

    Args:
        operation_code (str): CO_OPERACAO registrada em TL_TICKET.
        moves (Mapping[str, str | None]): Situações em que a operação vale, cada
            uma com a nova CO_SITUACAO; None quando não muda.
        label (str): Nome da operação na tela.
        help_text (str): O que escrever e o que acontece com o ticket.
        required_message (str): Mensagem quando falta o texto.
        success (str): Aviso exibido depois da gravação.
        needs_coordinator (bool): True quando só o coordenador do evento ou o
            modo elevado a faz.
        optional_text (Collection[str]): Situações em que o texto é opcional.
        files_replace_text (bool): True quando um arquivo dispensa o texto.

    Returns:
        TicketAction: Regra da operação.
    """

    operation_code: str
    moves: Mapping[str, str | None]
    label: str
    help_text: str
    required_message: str
    success: str
    needs_coordinator: bool = False
    optional_text: Collection[str] = ()
    files_replace_text: bool = False


# Pelo valor enviado no formulário de tratamento, na ordem da tela.
TICKET_ACTIONS = {
    "comentar": TicketAction(
        operation_code="RELATO",
        moves={
            TICKET_PENDING: TICKET_IN_PROGRESS,
            TICKET_IN_PROGRESS: None,
            TICKET_REPORTED: None,
        },
        label="Comentar",
        help_text="Conte o que foi feito até agora ou só anexe arquivos. "
        "O ticket continua aberto.",
        required_message="Escreva um comentário ou anexe um arquivo.",
        success="O comentário foi gravado no histórico.",
        files_replace_text=True,
    ),
    "relatar": TicketAction(
        operation_code="CONCLUSAO_FISCAL",
        moves={TICKET_PENDING: TICKET_REPORTED, TICKET_IN_PROGRESS: TICKET_REPORTED},
        label="Relatar ao coordenador",
        help_text="O trabalho em campo terminou: descreva a providência tomada. "
        "O coordenador conclui o ticket ou o devolve.",
        required_message="Descreva a providência tomada.",
        success="O ticket foi relatado e espera o coordenador do evento.",
    ),
    "devolver": TicketAction(
        operation_code="DEVOLUCAO",
        moves={TICKET_REPORTED: TICKET_IN_PROGRESS},
        label="Devolver aos fiscais",
        help_text="Falta alguma coisa: escreva o quê. O ticket volta a Em andamento.",
        required_message="Informe o motivo da devolução.",
        success="O ticket voltou aos fiscais, em andamento.",
        needs_coordinator=True,
    ),
    "concluir": TicketAction(
        operation_code="CONCLUSAO_COORD",
        moves={
            TICKET_PENDING: TICKET_CLOSED,
            TICKET_IN_PROGRESS: TICKET_CLOSED,
            TICKET_REPORTED: TICKET_CLOSED,
        },
        label="Concluir ticket",
        help_text="O problema está resolvido. As emissões e os incidentes "
        "vinculados também ficam concluídos.",
        required_message="Descreva a providência tomada.",
        success="O ticket foi concluído.",
        needs_coordinator=True,
        # O fiscal já descreveu a providência ao relatar.
        optional_text=(TICKET_REPORTED,),
    ),
    "reabrir": TicketAction(
        operation_code="REABERTURA",
        moves={TICKET_CLOSED: TICKET_IN_PROGRESS},
        label="Reabrir ticket",
        help_text="Escreva o motivo. O ticket volta a Em andamento, e as emissões "
        "e os incidentes vinculados, a Pendente.",
        required_message="Informe o motivo da reabertura.",
        success="O ticket foi reaberto, em andamento.",
    ),
}


_MOVED = "O ticket mudou de situação. Confira o histórico e tente novamente."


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
    def list_available(status: str, can_coordinate: bool) -> dict[str, TicketAction]:
        """Lista as operações que o usuário pode fazer no ticket agora.

        Quem coordena conclui direto, sem relatar a si mesmo.

        Args:
            status (str): CO_SITUACAO do ticket.
            can_coordinate (bool): True para o coordenador do evento ou no
                modo elevado.

        Returns:
            dict[str, TicketAction]: Parte de TICKET_ACTIONS, na mesma ordem.
        """
        hidden = "relatar" if can_coordinate else None
        return {
            name: action
            for name, action in TICKET_ACTIONS.items()
            if status in action.moves
            and name != hidden
            and (can_coordinate or not action.needs_coordinator)
        }

    def apply(
        self,
        ticket: DbRow,
        action: TicketAction,
        data: TicketTreatmentData,
        uploads: Sequence[AttachmentUpload],
        author_id: int,
    ) -> None:
        """Registra a operação, os anexos e a nova situação do ticket, se houver.

        Os arquivos retirados só são apagados depois que o banco confirma.

        Args:
            ticket (DbRow): Ticket lido por TicketHandler.get_ticket.
            action (TicketAction): Operação já autorizada pela rota.
            data (TicketTreatmentData): Texto e anexos marcados para exclusão.
            uploads (Sequence[AttachmentUpload]): Arquivos novos.
            author_id (int): Fiscal que faz a operação.

        Returns:
            None.

        Raises:
            TicketError: Se faltar o texto, um arquivo for inválido, o ticket
                tiver mudado de situação ou o banco falhar.
        """
        status = str(ticket["CO_SITUACAO"])
        if status not in action.moves:
            raise TicketError(_MOVED)
        text = data.content.strip()
        text_optional = status in action.optional_text or (
            action.files_replace_text and uploads
        )
        if not text and not text_optional:
            raise TicketError(action.required_message)
        files = TicketAttachments()
        saved = {
            cast(int, row["ID_TICKET_ANEXO"]): row
            for row in cast(list[DbRow], ticket["ANEXOS"])
        }
        removed = files.parse_removed(data.removed_attachment_ids, saved)
        new_status = action.moves[status]
        operations = [
            TicketOperation(
                action.operation_code,
                author_id,
                content=text or None,
                field_name="CO_SITUACAO" if new_status else None,
                previous_value=status if new_status else None,
                new_value=new_status,
            )
        ]
        if removed:
            names = ", ".join(str(saved[item]["NO_ARQUIVO"]) for item in removed)
            operations.append(
                TicketOperation(
                    "EDICAO", author_id, field_name="NO_ARQUIVO", previous_value=names
                )
            )
        kept = len(saved) - len(removed)
        with (
            self._translate_db_error(),
            closing(TicketHandler()) as handler,
            files.stored(uploads, kept) as stored,
        ):
            # Só vale na situação que o usuário viu: evita mudar o que já mudou.
            if not handler.move_ticket(
                cast(int, ticket["ID_TICKET"]),
                status,
                new_status,
                operations,
                stored,
                removed,
            ):
                raise TicketError(_MOVED)
        files.discard(str(saved[item]["TX_REFERENCIA_ARQUIVO"]) for item in removed)
