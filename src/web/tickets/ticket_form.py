"""Dados das telas de ticket: lista, formulário e histórico."""

import logging
from contextlib import closing

from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.common.models import (
    DEFAULT_TICKET_PRIORITY,
    TICKET_CLOSED,
    TICKET_IN_PROGRESS,
    TICKET_PENDING,
    TICKET_REPORTED,
)
from src.modules.events.event_handler import EventHandler
from src.modules.tickets.models import TicketFormData
from src.modules.tickets.ticket_handler import TicketHandler
from src.web.common.record_form import TIMEZONE, attachment_items

logger = logging.getLogger(__name__)

# Classe CSS do selo de cada situação, na ordem do tratamento (cores de query-<n>.css).
_STATUS_CLASSES = {
    TICKET_PENDING: "previsto",
    TICKET_IN_PROGRESS: "andamento",
    # Sem cor própria: o âmbar do selo pede a atenção do coordenador.
    TICKET_REPORTED: "relatado",
    TICKET_CLOSED: "encerrado",
}
# Campos do histórico (NO_CAMPO) como o usuário os conhece.
_FIELD_LABELS = {
    "CO_SITUACAO": "Situação",
    "CO_PRIORIDADE": "Prioridade",
    "TX_OBSERVACAO": "Descrição",
    "ID_FISCAL": "Fiscais",
    "ID_EMISSAO_SUSPEITA": "Emissões suspeitas",
    "ID_INCIDENTE": "Incidentes",
    "NO_ARQUIVO": "Anexos excluídos",
}
# Selo e título do ticket que voltou aos fiscais, pela operação que o trouxe.
_SENT_BACK_LABELS = {"DEVOLUCAO": "Devolvido", "REABERTURA": "Reaberto"}
# O que o painel de anexos (common/partials/record_attachments.html) lê de RecordPages.
ATTACHMENTS_PAGE = {
    "the_record": "o ticket",
    "singular": "ticket",
    "id_name": "ticket_id",
    "routes": {"attachment": "ticket_attachment"},
}


def ticket_form_data(event_id: int) -> dict | None:
    """Coleta: lê do banco a equipe, as listas e os registros do evento.

    Args:
        event_id (int): Evento de trabalho.

    Returns:
        dict | None: `team` (fiscais da equipe), `domains` (descrições por
            código), `emissions` e `issues` (registros que o ticket pode
            tratar); None se o banco falhar.
    """
    try:
        with closing(EventHandler()) as events:
            team = events.list_team(event_id)
        with closing(TicketHandler()) as tickets:
            return {
                "team": team,
                "domains": tickets.list_domains(),
                **tickets.list_records(event_id),
            }
    except Error:
        logger.exception("Falha ao carregar os dados do ticket.")
        return None


def ticket_options(form: dict) -> dict[str, object]:
    """Manipulação: listas que a operação usa para validar o formulário.

    Args:
        form (dict): Resultado de ticket_form_data.

    Returns:
        dict[str, object]: `priorities`, `emissions` e `issues`.
    """
    return {
        "priorities": form["domains"]["priorities"],
        "emissions": form["emissions"],
        "issues": form["issues"],
    }


def ticket_form_context(form: dict, data: TicketFormData) -> dict:
    """Manipulação: prepara o formulário de ticket para o template.

    Args:
        form (dict): Resultado de ticket_form_data.
        data (TicketFormData): Valores a exibir.

    Returns:
        dict: `form`, `team`, `priorities` (na ordem Alta, Média, Baixa) e
            `records` (de ticket_records).
    """
    priorities = form["domains"]["priorities"]
    return {
        "form": data,
        "team": form["team"],
        "priorities": {
            code: priorities[code]
            for code in sorted(priorities, key=_priority_position)
        },
        "records": ticket_records(form),
    }


def new_ticket_values(fiscal_id: int | None) -> TicketFormData:
    """Manipulação: valores de um formulário novo, com quem abre já incluído.

    Args:
        fiscal_id (int | None): Fiscal da sessão.

    Returns:
        TicketFormData: Prioridade padrão e o fiscal da sessão.
    """
    return TicketFormData(
        priority_code=DEFAULT_TICKET_PRIORITY, fiscal_ids=[str(fiscal_id or "")]
    )


def ticket_form_values(ticket: DbRow) -> TicketFormData:
    """Converte o ticket gravado nos valores do formulário.

    Args:
        ticket (DbRow): Ticket lido por TicketHandler.get_ticket.

    Returns:
        TicketFormData: Valores em texto, como o formulário os envia.
    """
    return TicketFormData(
        priority_code=ticket["CO_PRIORIDADE"],
        notes=ticket["TX_OBSERVACAO"] or "",
        fiscal_ids=[str(item) for item in ticket["ID_FISCAIS"]],
        emission_ids=[str(item) for item in ticket["EMISSOES"]],
        issue_ids=[str(item) for item in ticket["INCIDENTES"]],
    )


def ticket_records(form: dict) -> dict[str, list[dict[str, object]]]:
    """Manipulação: descreve as emissões e os incidentes do evento.

    Args:
        form (dict): Resultado de ticket_form_data.

    Returns:
        dict[str, list[dict[str, object]]]: `emissions` e `issues`, cada item
            com `id`, `label` (como "Emissão 7 · Ruído · Portão 3") e `status`.
    """
    domains = form["domains"]
    statuses = domains["record_statuses"]
    return {
        "emissions": [
            {
                "id": row["ID_EMISSAO_SUSPEITA"],
                "label": f"Emissão {row['ID_EMISSAO_SUSPEITA']} · "
                f"{domains['identifications'][row['CO_IDENTIFICACAO']]} · "
                f"{row['DE_LOCAL_REGIAO']}",
                "status": statuses[row["CO_SITUACAO"]],
            }
            for row in form["emissions"]
        ],
        "issues": [
            {
                "id": row["ID_INCIDENTE"],
                "label": f"Incidente {row['ID_INCIDENTE']} · "
                f"{domains['issue_types'][row['CO_TIPO_INCIDENTE']]} · "
                f"{row['DE_LOCAL']}",
                "status": statuses[row["CO_SITUACAO"]],
            }
            for row in form["issues"]
        ],
    }


def ticket_items(
    rows: list[DbRow], form: dict, fiscal_id: int | None
) -> list[dict[str, object]]:
    """Manipulação: prepara os tickets para os cartões, os mais urgentes primeiro.

    Devolvidos e reabertos vêm antes; depois os pendentes, em andamento,
    relatados e concluídos, cada grupo por prioridade.

    Args:
        rows (list[DbRow]): Tickets lidos por TicketHandler.list_tickets.
        form (dict): Resultado de ticket_form_data.
        fiscal_id (int | None): Fiscal da sessão, para marcar os dele.

    Returns:
        list[dict[str, object]]: Cada ticket com `status`, `status_class`,
            `sent_back` (Devolvido, Reaberto ou None), `priority`, `records`
            (rótulos), `created_at` (horário de Brasília) e `is_mine`.
    """
    labels = {
        kind: {item["id"]: item["label"] for item in items}
        for kind, items in ticket_records(form).items()
    }
    domains = form["domains"]
    items = [
        {
            **row,
            "status": domains["statuses"][row["CO_SITUACAO"]],
            "status_class": _STATUS_CLASSES[row["CO_SITUACAO"]],
            "sent_back": _SENT_BACK_LABELS.get(row["RETORNO"]),
            "priority": domains["priorities"][row["CO_PRIORIDADE"]],
            "records": [labels["emissions"][item] for item in row["EMISSOES"]]
            + [labels["issues"][item] for item in row["INCIDENTES"]],
            "created_at": row["DH_CRIACAO"].astimezone(TIMEZONE),
            "is_mine": fiscal_id in row["ID_FISCAIS"],
        }
        for row in rows
    ]
    statuses = list(_STATUS_CLASSES)
    return sorted(
        items,
        key=lambda item: (
            item["sent_back"] is None,
            statuses.index(item["CO_SITUACAO"]),
            _priority_position(item["CO_PRIORIDADE"]),
        ),
    )


def ticket_history(ticket: DbRow, form: dict) -> list[dict[str, object]]:
    """Manipulação: prepara o histórico do ticket, com códigos e IDs por extenso.

    Args:
        ticket (DbRow): Ticket lido por TicketHandler.get_ticket.
        form (dict): Resultado de ticket_form_data.

    Returns:
        list[dict[str, object]]: Da operação mais recente à mais antiga, com
            `code`, `operation`, `author`, `at` (horário de Brasília), `content`,
            `attachments` (enviados com a operação, como em attachment_items) e,
            na mudança de um campo, `field`, `previous` e `new` (None quando os
            anexos foram excluídos).
    """
    domains = form["domains"]
    descriptions = {
        "CO_SITUACAO": domains["statuses"],
        "CO_PRIORIDADE": domains["priorities"],
        "ID_FISCAL": {str(row["ID_FISCAL"]): row["NO_FISCAL"] for row in form["team"]},
    }

    def described(field: str | None, value: str | None) -> str:
        if not value:
            return "vazio"
        if field not in descriptions:
            return value
        # Os vínculos são gravados como IDs separados por vírgula.
        return ", ".join(
            descriptions[field].get(item, item) for item in value.split(", ")
        )

    sent: dict[object, list[dict[str, object]]] = {}
    for row, item in zip(
        ticket["ANEXOS"],
        attachment_items(ticket["ANEXOS"], "ID_TICKET_ANEXO"),
        strict=True,
    ):
        sent.setdefault(row["ID_MOVIMENTACAO_TICKET"], []).append(item)
    return [
        {
            "code": row["CO_OPERACAO"],
            "operation": domains["operations"][row["CO_OPERACAO"]],
            "author": row["NO_FISCAL"] or "Sistema",
            "at": row["DH_OPERACAO"].astimezone(TIMEZONE),
            "content": row["TX_CONTEUDO"],
            "attachments": sent.get(row["ID_MOVIMENTACAO_TICKET"], []),
            "field": _FIELD_LABELS.get(row["NO_CAMPO"], row["NO_CAMPO"]),
            "previous": described(row["NO_CAMPO"], row["TX_VALOR_ANTERIOR"]),
            "new": None
            if row["NO_CAMPO"] == "NO_ARQUIVO"
            else described(row["NO_CAMPO"], row["TX_VALOR_NOVO"]),
        }
        for row in ticket["HISTORICO"]
    ]


def _priority_position(code: str) -> int:
    """Posição da prioridade nas listas: Alta, Média e Baixa.

    Args:
        code (str): CO_PRIORIDADE.

    Returns:
        int: Posição; uma prioridade nova no banco vai para o fim.
    """
    order = ("ALTA", "MEDIA", "BAIXA")
    return order.index(code) if code in order else len(order)
