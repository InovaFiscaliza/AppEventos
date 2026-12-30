"""Consulta e grava tickets, seus vínculos e o histórico."""

from collections.abc import Collection, Sequence

from src.infra.db_handler import DbRow
from src.modules.common.models import (
    TICKET_CHECKED,
    TICKET_EDITABLE,
    TICKET_IN_PROGRESS,
    Ticket,
    TicketEmission,
    TicketFiscal,
    TicketIssue,
    TicketOperation,
)
from src.modules.common.ticket_opening_handler import TicketOpeningHandler

# TB_SITUACAO: a emissão ou o incidente cujo tratamento terminou.
_RECORD_SETTLED = "RELATADA"
# Tabela do vínculo, tabela do registro e chave do registro.
_RECORDS = (
    (TicketEmission.TABLE, "TB_EMISSAO_SUSPEITA", "ID_EMISSAO_SUSPEITA"),
    (TicketIssue.TABLE, "TB_INCIDENTE", "ID_INCIDENTE"),
)


class TicketHandler(TicketOpeningHandler):
    """Lê os tickets de um evento e grava as mudanças com o histórico.

    A abertura vem de TicketOpeningHandler, comum à emissão e ao incidente.

    Args:
        None.

    Returns:
        TicketHandler: Handler configurado para abrir a sessão sob demanda.
    """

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
                e `INCIDENTES` (IDs) e `DEVOLVIDO` (bool).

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
            DbRow | None: As chaves de list_tickets, `ID_FISCAIS` e `HISTORICO`
                (linhas de TL_TICKET com `NO_FISCAL` do autor, None quando foi
                o sistema, da mais recente à mais antiga); None se o ticket não existir.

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
            names = self.list_fiscal_names(
                {
                    int(str(item["CO_RESPONSAVEL"]))
                    for item in history
                    if item["CO_RESPONSAVEL"] is not None
                }
            )
        return {
            **ticket,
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

        Args:
            ticket_id (int): ID_TICKET.
            ticket (Ticket): Novos dados validados.
            operations (Sequence[TicketOperation]): Uma por campo alterado.

        Returns:
            bool: False se o ticket não existir ou já estiver relatado ou conferido.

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
            for table in (TicketFiscal.TABLE, TicketEmission.TABLE, TicketIssue.TABLE):
                self._delete_batch(table, {"ID_TICKET": ticket_id})
            self._insert_links(ticket_id, ticket)
            self._insert_operations(ticket_id, operations)
        return True

    def move_ticket(
        self,
        ticket_id: int,
        allowed_statuses: Collection[str],
        new_status: str | None,
        operation: TicketOperation,
    ) -> bool:
        """Registra uma operação e, se houver, a nova situação do ticket.

        Ao conferir, as emissões e os incidentes sem outro ticket aberto passam
        a RELATADA, na mesma transação.

        Args:
            ticket_id (int): ID_TICKET.
            allowed_statuses (Collection[str]): Situações em que a operação vale.
            new_status (str | None): Nova CO_SITUACAO; None só registra a operação.
            operation (TicketOperation): Linha do histórico.

        Returns:
            bool: False se o ticket não existir ou estiver em outra situação.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
        """
        with self._unit_of_work():
            # O bloqueio impede que duas pessoas mudem a mesma situação.
            locked = self._select_batch(
                Ticket.TABLE,
                {"ID_TICKET": ticket_id, "CO_SITUACAO__in": list(allowed_statuses)},
                columns=("ID_TICKET",),
                for_update=True,
            )
            if not locked:
                return False
            if new_status is not None:
                self._update_row(
                    Ticket.TABLE, {"CO_SITUACAO": new_status}, {"ID_TICKET": ticket_id}
                )
            self._insert_operations(ticket_id, (operation,))
            if new_status == TICKET_CHECKED:
                self._settle_records(ticket_id)
        return True

    # --- Auxiliares ---

    def _with_links(self, tickets: list[DbRow]) -> list[DbRow]:
        """Acrescenta aos tickets os fiscais, os registros e o indicador de devolução.

        Args:
            tickets (list[DbRow]): Linhas de TB_TICKET.

        Returns:
            list[DbRow]: As linhas com `ID_FISCAIS`, `FISCAIS`, `EMISSOES`,
                `INCIDENTES` e `DEVOLVIDO`.
        """
        where = {"ID_TICKET__in": [row["ID_TICKET"] for row in tickets]}
        fiscais = self._linked_ids(TicketFiscal.TABLE, "ID_FISCAL", where)
        emissions = self._linked_ids(TicketEmission.TABLE, "ID_EMISSAO_SUSPEITA", where)
        issues = self._linked_ids(TicketIssue.TABLE, "ID_INCIDENTE", where)
        names = self.list_fiscal_names(
            {item for ids in fiscais.values() for item in ids}
        )
        returned = {
            row["ID_TICKET"]
            for row in self._select_batch(
                TicketOperation.TABLE,
                {**where, "CO_OPERACAO": "DEVOLUCAO"},
                columns=("ID_TICKET",),
            )
        }
        return [
            {
                **row,
                "ID_FISCAIS": fiscais.get(row["ID_TICKET"], []),
                "FISCAIS": sorted(names[i] for i in fiscais.get(row["ID_TICKET"], [])),
                "EMISSOES": emissions.get(row["ID_TICKET"], []),
                "INCIDENTES": issues.get(row["ID_TICKET"], []),
                # O relato tira o ticket de Em andamento; só a devolução o traz de volta.
                "DEVOLVIDO": row["CO_SITUACAO"] == TICKET_IN_PROGRESS
                and row["ID_TICKET"] in returned,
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

    def _settle_records(self, ticket_id: int) -> None:
        """Marca como RELATADA o que o ticket tratou e não está em outro aberto.

        Args:
            ticket_id (int): Ticket recém-conferido.

        Returns:
            None.
        """
        for link_table, record_table, key in _RECORDS:
            linked = self._linked_ids(link_table, key, {"ID_TICKET": ticket_id})
            ids = linked.get(ticket_id, [])
            # Bloqueia os registros antes de conferir os outros tickets: se dois
            # que os dividem forem conferidos juntos, o segundo já vê o primeiro.
            self._select_batch(
                record_table,
                {f"{key}__in": ids},
                columns=(key,),
                order_by=((key, "ASC"),),
                for_update=True,
            )
            still_open = self._select_batch(
                link_table,
                {f"{key}__in": ids},
                columns=(key,),
                join=(Ticket.TABLE, "ID_TICKET", "ID_TICKET"),
                joined_where={"CO_SITUACAO__ne": TICKET_CHECKED},
            )
            settled = set(ids) - {row[key] for row in still_open}
            self._update_batch(
                record_table,
                {"CO_SITUACAO": _RECORD_SETTLED},
                {f"{key}__in": sorted(settled)},
            )
