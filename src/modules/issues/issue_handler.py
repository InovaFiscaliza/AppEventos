"""Consulta e grava incidentes e suas tabelas anexas."""

from typing import cast

from src.infra.db_handler import DbRow
from src.modules.common.frequency_handler import FrequencyHandler
from src.modules.common.models import (
    EmittedFrequency,
    Ticket,
    TicketFiscal,
    TicketIssue,
)
from src.modules.common.municipality_handler import MunicipalityHandler
from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.common.ticket_opening_handler import TicketOpeningHandler
from src.modules.issues.models import Issue, IssueAttachment, IssueFiscal

# Tabelas filhas substituídas na edição. Os anexos ficam fora: a edição apaga
# só os marcados, não substitui a lista.
_CHILD_TABLES = (EmittedFrequency.TABLE, IssueFiscal.TABLE)
_ATTACHMENT_COLUMNS = (
    "ID_INCIDENTE_ANEXO",
    "NO_ARQUIVO",
    "DE_TIPO_CONTEUDO",
    "QT_TAMANHO_BYTES",
    "TX_REFERENCIA_ARQUIVO",
    "DH_CRIACAO",
)
_LIST_COLUMNS = (
    "ID_INCIDENTE",
    "CO_TIPO_INCIDENTE",
    "CO_SITUACAO",
    "CO_MUNICIPIO_IBGE",
    "DE_LOCAL",
    "ID_ENTIDADE",
    "DH_CRIACAO",
)


class IssueHandler(
    ResponsibleHandler, FrequencyHandler, MunicipalityHandler, TicketOpeningHandler
):
    """Lê e grava incidentes e as listas próprias do formulário.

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

    # --- Leitura do incidente ---

    def list_issues(self, event_id: int) -> list[DbRow]:
        """Lista os incidentes de um evento, do mais recente ao mais antigo.

        Args:
            event_id (int): Evento.

        Returns:
            list[DbRow]: Colunas principais de TB_INCIDENTE e `NO_ENTIDADE`,
                None no incidente sem entidade.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            issues = self._select_batch(
                Issue.TABLE,
                {"ID_EVENTO": event_id},
                columns=_LIST_COLUMNS,
                order_by=(("DH_CRIACAO", "DESC"), ("ID_INCIDENTE", "DESC")),
            )
            # Duas leituras em vez de JOIN: o JOIN do DbHandler é INNER e
            # deixaria de fora os incidentes sem entidade.
            entity_ids = {row["ID_ENTIDADE"] for row in issues} - {None}
            entities = self._select_batch(
                "TB_ENTIDADE",
                {"ID_ENTIDADE__in": list(entity_ids)},
                columns=("ID_ENTIDADE", "NO_ENTIDADE"),
            )
        names = {row["ID_ENTIDADE"]: row["NO_ENTIDADE"] for row in entities}
        return [{**row, "NO_ENTIDADE": names.get(row["ID_ENTIDADE"])} for row in issues]

    def get_issue(self, issue_id: int) -> DbRow | None:
        """Lê um incidente com as tabelas anexas.

        A entidade e os responsáveis são lidos com o formulário.

        Args:
            issue_id (int): ID_INCIDENTE.

        Returns:
            DbRow | None: Colunas do incidente, `FREQUENCIAS`
                (`VR_FREQUENCIA_MHZ`, `VR_BW_KHZ` e `ID_TIPO_APLICACAO`),
                `FISCAIS` (IDs) e `ANEXOS` (linhas de TB_INCIDENTE_ANEXO).
                None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        where = {"ID_INCIDENTE": issue_id}
        with self._unit_of_work():
            issue = self._select_row(Issue.TABLE, where)
            if issue is None:
                return None
            frequencies = self._select_batch(
                EmittedFrequency.TABLE,
                where,
                columns=("VR_FREQUENCIA_MHZ", "VR_BW_KHZ", "ID_TIPO_APLICACAO"),
                order_by=(("VR_FREQUENCIA_MHZ", "ASC"),),
            )
            fiscais = self._select_batch(
                IssueFiscal.TABLE,
                where,
                columns=("ID_FISCAL",),
                order_by=(("ID_FISCAL", "ASC"),),
            )
            return {
                **issue,
                "FREQUENCIAS": frequencies,
                "FISCAIS": [row["ID_FISCAL"] for row in fiscais],
                "ANEXOS": self.list_attachments(issue_id),
            }

    def list_attachments(self, issue_id: int) -> list[DbRow]:
        """Lista os anexos de um incidente, do mais antigo ao mais recente.

        Args:
            issue_id (int): ID_INCIDENTE.

        Returns:
            list[DbRow]: ID, nome, tipo, tamanho, referência e DH_CRIACAO.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            IssueAttachment.TABLE,
            {"ID_INCIDENTE": issue_id},
            columns=_ATTACHMENT_COLUMNS,
            order_by=(("DH_CRIACAO", "ASC"), ("ID_INCIDENTE_ANEXO", "ASC")),
        )

    def get_attachment(self, issue_id: int, attachment_id: int) -> DbRow | None:
        """Lê um anexo com o evento do incidente, para conferir o acesso.

        Args:
            issue_id (int): ID_INCIDENTE do endereço.
            attachment_id (int): ID_INCIDENTE_ANEXO.

        Returns:
            DbRow | None: Colunas do anexo e `ID_EVENTO`; None se o anexo não
                existir ou for de outro incidente.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        table = IssueAttachment.TABLE
        columns = {name: (table, name) for name in _ATTACHMENT_COLUMNS}
        columns["ID_EVENTO"] = (Issue.TABLE, "ID_EVENTO")
        rows = self._select_batch(
            table,
            {"ID_INCIDENTE_ANEXO": attachment_id, "ID_INCIDENTE": issue_id},
            columns=columns,
            join=(Issue.TABLE, "ID_INCIDENTE", "ID_INCIDENTE"),
            limit=1,
        )
        return rows[0] if rows else None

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
            entity_id = self._save_entity_and_responsibles(issue)
            columns = {**issue.columns(entity_id), "ID_EVENTO": issue.event_id}
            if issue.created_at is not None:
                columns["DH_CRIACAO"] = issue.created_at
            row = self._insert_row(Issue.TABLE, columns, returning=("ID_INCIDENTE",))
            if row is None:
                raise RuntimeError(
                    "A inserção do incidente não retornou seu identificador."
                )
            issue_id = cast(int, row["ID_INCIDENTE"])
            self._insert_children(issue_id, issue)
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

    def update_issue(
        self, issue: Issue, removed_attachment_ids: tuple[int, ...] = ()
    ) -> bool:
        """Atualiza o incidente e substitui o conteúdo das tabelas filhas.

        O evento e o DH_CRIACAO originais são mantidos. Responsáveis novos são
        vinculados; os vínculos existentes ficam, porque valem para os outros
        registros da entidade no evento. Os anexos gravados ficam, menos os
        marcados; os novos se somam. O ticket aberto com o incidente não muda.

        Args:
            issue (Issue): Novos dados validados, com o `id` do incidente.
            removed_attachment_ids (tuple[int, ...]): Anexos gravados a apagar.

        Returns:
            bool: False se o incidente não existir mais.

        Raises:
            ValueError: Se o incidente não trouxer `id`.
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
        """
        if issue.id is None:
            raise ValueError("A edição precisa do ID do incidente.")
        where = {"ID_INCIDENTE": issue.id}
        with self._unit_of_work():
            entity_id = self._save_entity_and_responsibles(issue)
            if not self._update_row(Issue.TABLE, issue.columns(entity_id), where):
                return False
            for table in _CHILD_TABLES:
                self._delete_batch(table, where)
            if removed_attachment_ids:
                self._delete_batch(
                    IssueAttachment.TABLE,
                    {**where, "ID_INCIDENTE_ANEXO__in": list(removed_attachment_ids)},
                )
            self._insert_children(issue.id, issue)
        return True

    # --- Auxiliares de gravação ---

    def _save_entity_and_responsibles(self, issue: Issue) -> int | None:
        """Grava a entidade do incidente, se houver, e vincula os responsáveis.

        Args:
            issue (Issue): Incidente validado.

        Returns:
            int | None: ID_ENTIDADE usada; None no incidente sem entidade.
        """
        if issue.entity is None:
            return None
        entity_id = self.save_entity(issue.entity)
        self.link_responsibles(issue.event_id, entity_id, issue.responsibles)
        return entity_id

    def _insert_children(self, issue_id: int, issue: Issue) -> None:
        """Grava frequências, fiscais e anexos novos do incidente.

        Args:
            issue_id (int): ID_INCIDENTE.
            issue (Issue): Incidente validado.

        Returns:
            None.
        """
        self.insert_frequencies(issue.frequencies, issue.event_id, issue_id=issue_id)
        self._insert_batch(
            IssueFiscal.TABLE, [item.columns(issue_id) for item in issue.fiscais]
        )
        self._insert_batch(
            IssueAttachment.TABLE,
            [item.columns(issue_id) for item in issue.attachments],
        )
