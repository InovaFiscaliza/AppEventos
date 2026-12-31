"""Consulta e grava tickets, seus vínculos e o histórico."""

from collections.abc import Collection, Sequence

from src.infra.db_handler import DbRow
from src.modules.common.attachment_handler import AttachmentHandler
from src.modules.common.models import (
    TICKET_EDITABLE,
    TICKET_IN_PROGRESS,
    Ticket,
    TicketEmission,
    TicketFiscal,
    TicketIssue,
    TicketOperation,
)
from src.modules.common.ticket_opening_handler import TicketOpeningHandler
from src.modules.tickets.models import TicketAttachment

# Chave do registro em cada tabela de vínculo com o ticket.
_LINKS = {
    TicketEmission.TABLE: "ID_EMISSAO_SUSPEITA",
    TicketIssue.TABLE: "ID_INCIDENTE",
}
# Operações que trazem de volta a Em andamento um ticket relatado ou concluído.
_SENT_BACK = ("DEVOLUCAO", "REABERTURA")


class TicketHandler(TicketOpeningHandler, AttachmentHandler):
    """Lê os tickets de um evento e grava as mudanças com o histórico.

    A abertura vem de TicketOpeningHandler, comum à emissão e ao incidente.

    Args:
        None.

    Returns:
        TicketHandler: Handler configurado para abrir a sessão sob demanda.
    """

    attachment = TicketAttachment
    attachment_columns = ("ID_MOVIMENTACAO_TICKET",)

    # --- Listas do formulário ---

    def list_domains(self) -> dict[str, dict[str, str]]:
        """Lê as descrições dos códigos usados nas telas de ticket.

        Args:
            None.

        Returns:
            dict[str, dict[str, str]]: Descrição por código em `priorities`,
                `statuses`, `operations`, `identifications` (da emissão),
                `issue_types` e `record_statuses` (da emissão e do incidente).

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        domains = {
            "priorities": ("TB_PRIORIDADE_TICKET", "PRIORIDADE"),
            "statuses": ("TB_SITUACAO_TICKET", "SITUACAO"),
            "operations": ("TB_OPERACAO_TICKET", "OPERACAO"),
            "identifications": ("TB_EMISSAO_SUSPEITA_IDENTIFICACAO", "IDENTIFICACAO"),
            "issue_types": ("TB_TIPO_INCIDENTE", "TIPO_INCIDENTE"),
            "record_statuses": ("TB_SITUACAO", "SITUACAO"),
        }
        with self._unit_of_work():
            return {
                name: {
                    str(row[f"CO_{suffix}"]): str(row[f"DE_{suffix}"])
                    for row in self._select_batch(table)
                }
                for name, (table, suffix) in domains.items()
            }

    def list_records(self, event_id: int) -> dict[str, list[DbRow]]:
        """Lista as emissões e os incidentes do evento que um ticket pode tratar.

        Args:
            event_id (int): Evento de trabalho.

        Returns:
            dict[str, list[DbRow]]: `emissions` (ID, identificação, local e
                situação) e `issues` (ID, tipo, local e situação), dos mais
                recentes aos mais antigos.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        where = {"ID_EVENTO": event_id}
        with self._unit_of_work():
            return {
                "emissions": self._select_batch(
                    "TB_EMISSAO_SUSPEITA",
                    where,
                    columns=(
                        "ID_EMISSAO_SUSPEITA",
                        "CO_IDENTIFICACAO",
                        "DE_LOCAL_REGIAO",
                        "CO_SITUACAO",
                    ),
                    order_by=(("ID_EMISSAO_SUSPEITA", "DESC"),),
                ),
                "issues": self._select_batch(
                    "TB_INCIDENTE",
                    where,
                    columns=(
                        "ID_INCIDENTE",
                        "CO_TIPO_INCIDENTE",
                        "DE_LOCAL",
                        "CO_SITUACAO",
                    ),
                    order_by=(("ID_INCIDENTE", "DESC"),),
                ),
            }

    # --- Leitura ---

    def list_tickets(self, event_id: int) -> list[DbRow]:
        """Lista os tickets de um evento, do mais recente ao mais antigo.

        Args:
            event_id (int): Evento de trabalho.

        Returns:
            list[DbRow]: Colunas de TB_TICKET com `FISCAIS` (nomes), `EMISSOES`
                e `INCIDENTES` (IDs) e `RETORNO` (a operação que trouxe o
                ticket de volta a Em andamento, DEVOLUCAO ou REABERTURA, ou None).

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            tickets = self._select_batch(
                Ticket.TABLE,
                {"ID_EVENTO": event_id},
                order_by=(("ID_TICKET", "DESC"),),
            )
            return self._with_links(tickets)

    def get_ticket(self, ticket_id: int) -> DbRow | None:
        """Lê um ticket com os vínculos e o histórico.

        Args:
            ticket_id (int): ID_TICKET.

        Returns:
            DbRow | None: As chaves de list_tickets, `ID_FISCAIS`, `ANEXOS`
                (list_attachments) e `HISTORICO` (linhas de TL_TICKET com
                `NO_FISCAL` do autor, None quando foi o sistema, da mais recente
                à mais antiga); None se o ticket não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            row = self._select_row(Ticket.TABLE, {"ID_TICKET": ticket_id})
            if row is None:
                return None
            (ticket,) = self._with_links([row])
            history = self._select_batch(
                TicketOperation.TABLE,
                {"ID_TICKET": ticket_id},
                order_by=(("ID_MOVIMENTACAO_TICKET", "DESC"),),
            )
            attachments = self.list_attachments(ticket_id)
            names = self.list_fiscal_names(
                {
                    int(str(item["CO_RESPONSAVEL"]))
                    for item in history
                    if item["CO_RESPONSAVEL"] is not None
                }
            )
        return {
            **ticket,
            "ANEXOS": attachments,
            "HISTORICO": [
                {
                    **item,
                    "NO_FISCAL": names.get(int(str(item["CO_RESPONSAVEL"] or 0))),
                }
                for item in history
            ],
        }

    def list_fiscal_names(self, fiscal_ids: Collection[int]) -> dict[int, str]:
        """Lê o nome dos fiscais, inclusive dos que saíram da equipe do evento.

        Args:
            fiscal_ids (Collection[int]): IDs procurados.

        Returns:
            dict[int, str]: NO_FISCAL por ID_FISCAL.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        rows = self._select_batch(
            "TB_FISCAL",
            {"ID_FISCAL__in": list(fiscal_ids)},
            columns=("ID_FISCAL", "NO_FISCAL"),
        )
        return {int(str(row["ID_FISCAL"])): str(row["NO_FISCAL"]) for row in rows}

    # --- Gravação ---

    def update_ticket(
        self, ticket_id: int, ticket: Ticket, operations: Sequence[TicketOperation]
    ) -> bool:
        """Atualiza um ticket editável, substitui os vínculos e registra as mudanças.

        Os registros que entraram ou saíram do ticket têm a situação refeita.

        Args:
            ticket_id (int): ID_TICKET.
            ticket (Ticket): Novos dados validados.
            operations (Sequence[TicketOperation]): Uma por campo alterado.

        Returns:
            bool: False se o ticket não existir ou já estiver relatado ou concluído.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
        """
        where = {
            "ID_TICKET": ticket_id,
            "ID_EVENTO": ticket.event_id,
            "CO_SITUACAO__in": list(TICKET_EDITABLE),
        }
        with self._unit_of_work():
            if not self._update_row(Ticket.TABLE, ticket.columns(), where):
                return False
            link = {"ID_TICKET": ticket_id}
            previous = {
                table: self._linked_ids(table, key, link).get(ticket_id, [])
                for table, key in _LINKS.items()
            }
            for table in (TicketFiscal.TABLE, *_LINKS):
                self._delete_batch(table, link)
            self._insert_links(ticket_id, ticket)
            self._insert_operations(ticket_id, operations)
            current = {
                TicketEmission.TABLE: [item.emission_id for item in ticket.emissions],
                TicketIssue.TABLE: [item.issue_id for item in ticket.issues],
            }
            for table, ids in current.items():
                self._sync_records(table, {*previous[table], *ids})
        return True

    def move_ticket(
        self,
        ticket_id: int,
        status: str,
        new_status: str | None,
        operations: Sequence[TicketOperation],
        attachments: Sequence[TicketAttachment] = (),
        removed_attachment_ids: Collection[int] = (),
    ) -> bool:
        """Registra uma operação do tratamento, com os anexos e a nova situação.

        Quando a situação muda, a das emissões e dos incidentes do ticket é
        refeita na mesma transação.

        Args:
            ticket_id (int): ID_TICKET.
            status (str): CO_SITUACAO em que a operação vale, a que o usuário viu.
            new_status (str | None): Nova CO_SITUACAO; None só registra a operação.
            operations (Sequence[TicketOperation]): Linhas do histórico; os
                anexos ficam na primeira.
            attachments (Sequence[TicketAttachment]): Anexos já gravados em disco.
            removed_attachment_ids (Collection[int]): Anexos gravados a apagar.

        Returns:
            bool: False se o ticket não existir ou estiver em outra situação.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se o insert não devolver o identificador da operação.
        """
        where: dict[str, object] = {"ID_TICKET": ticket_id}
        with self._unit_of_work():
            # O bloqueio impede que duas pessoas mudem a mesma situação.
            locked = self._select_batch(
                Ticket.TABLE,
                {**where, "CO_SITUACAO": status},
                columns=("ID_TICKET",),
                for_update=True,
            )
            if not locked:
                return False
            operation_id = self._insert_returning(
                TicketOperation.TABLE,
                operations[0].columns(ticket_id),
                "ID_MOVIMENTACAO_TICKET",
            )
            self._insert_operations(ticket_id, operations[1:])
            if removed_attachment_ids:
                self._delete_batch(
                    TicketAttachment.TABLE,
                    {
                        **where,
                        f"{TicketAttachment.ID_COLUMN}__in": list(
                            removed_attachment_ids
                        ),
                    },
                )
            self._insert_batch(
                TicketAttachment.TABLE,
                [
                    {
                        **item.columns(ticket_id),
                        "ID_MOVIMENTACAO_TICKET": operation_id,
                    }
                    for item in attachments
                ],
            )
            if new_status is not None:
                self._update_row(Ticket.TABLE, {"CO_SITUACAO": new_status}, where)
                for table, key in _LINKS.items():
                    linked = self._linked_ids(table, key, where)
                    self._sync_records(table, linked.get(ticket_id, []))
        return True

    # --- Auxiliares ---

    def _with_links(self, tickets: list[DbRow]) -> list[DbRow]:
        """Acrescenta aos tickets os fiscais, os registros e o motivo do retorno.

        Args:
            tickets (list[DbRow]): Linhas de TB_TICKET.

        Returns:
            list[DbRow]: As linhas com `ID_FISCAIS`, `FISCAIS`, `EMISSOES`,
                `INCIDENTES` e `RETORNO`.
        """
        where = {"ID_TICKET__in": [row["ID_TICKET"] for row in tickets]}
        fiscais = self._linked_ids(TicketFiscal.TABLE, "ID_FISCAL", where)
        emissions = self._linked_ids(TicketEmission.TABLE, "ID_EMISSAO_SUSPEITA", where)
        issues = self._linked_ids(TicketIssue.TABLE, "ID_INCIDENTE", where)
        names = self.list_fiscal_names(
            {item for ids in fiscais.values() for item in ids}
        )
        # Em ordem de gravação: vale a última de cada ticket.
        sent_back = {
            row["ID_TICKET"]: row["CO_OPERACAO"]
            for row in self._select_batch(
                TicketOperation.TABLE,
                {**where, "CO_OPERACAO__in": list(_SENT_BACK)},
                columns=("ID_TICKET", "CO_OPERACAO"),
                order_by=(("ID_MOVIMENTACAO_TICKET", "ASC"),),
            )
        }
        return [
            {
                **row,
                "ID_FISCAIS": fiscais.get(row["ID_TICKET"], []),
                "FISCAIS": sorted(names[i] for i in fiscais.get(row["ID_TICKET"], [])),
                "EMISSOES": emissions.get(row["ID_TICKET"], []),
                "INCIDENTES": issues.get(row["ID_TICKET"], []),
                # Relatado ou concluído, só estas operações o trazem de volta.
                "RETORNO": sent_back.get(row["ID_TICKET"])
                if row["CO_SITUACAO"] == TICKET_IN_PROGRESS
                else None,
            }
            for row in tickets
        ]

    def _linked_ids(
        self, table: str, column: str, where: dict[str, object]
    ) -> dict[object, list[int]]:
        """Agrupa por ticket os IDs de uma tabela de vínculo.

        Args:
            table (str): Tabela do vínculo.
            column (str): Coluna do registro vinculado.
            where (dict[str, object]): Filtro dos tickets.

        Returns:
            dict[object, list[int]]: IDs em ordem crescente por ID_TICKET.
        """
        linked: dict[object, list[int]] = {}
        for row in self._select_batch(
            table, where, columns=("ID_TICKET", column), order_by=((column, "ASC"),)
        ):
            linked.setdefault(row["ID_TICKET"], []).append(int(str(row[column])))
        return linked

    def _insert_operations(
        self, ticket_id: int, operations: Sequence[TicketOperation]
    ) -> None:
        """Grava as linhas do histórico, na ordem recebida.

        Args:
            ticket_id (int): ID_TICKET.
            operations (Sequence[TicketOperation]): Operações da transação.

        Returns:
            None.
        """
        self._insert_batch(
            TicketOperation.TABLE, [item.columns(ticket_id) for item in operations]
        )
