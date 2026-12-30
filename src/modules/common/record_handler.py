"""Base dos handlers dos registros do evento: teste, emissão suspeita e incidente."""

from abc import abstractmethod
from typing import ClassVar, cast

from src.infra.db_handler import DbRow
from src.modules.common.models import (
    Attachment,
    EmittedFrequency,
    Entity,
    FiscalLink,
    Record,
    Ticket,
    TicketFiscal,
)
from src.modules.common.municipality_handler import MunicipalityHandler
from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.common.ticket_opening_handler import TicketOpeningHandler

_ATTACHMENT_COLUMNS = (
    "NO_ARQUIVO",
    "DE_TIPO_CONTEUDO",
    "QT_TAMANHO_BYTES",
    "TX_REFERENCIA_ARQUIVO",
    "DH_CRIACAO",
)


class RecordHandler(ResponsibleHandler):
    """Lê e grava um registro com a entidade, as frequências, os fiscais e os anexos.

    Tudo é gravado na mesma conexão e transação: uma falha não deixa nada
    gravado. Cada módulo define uma subclasse com as classes das suas tabelas.

    Attributes:
        record (type[Record]): Classe do registro.
        fiscal (type[FiscalLink]): Vínculo com os fiscais.
        attachment (type[Attachment]): Anexo.
        child_tables (tuple[str, ...]): Tabelas filhas próprias do módulo,
            substituídas na edição como as frequências e os fiscais.
        list_columns (tuple[str, ...]): Colunas lidas em `list_records`, além da
            chave, da entidade e do DH_CRIACAO.
        list_order (str): Coluna de data que ordena `list_records`.
    """

    record: ClassVar[type[Record]]
    fiscal: ClassVar[type[FiscalLink]]
    attachment: ClassVar[type[Attachment]]
    child_tables: ClassVar[tuple[str, ...]] = ()
    list_columns: ClassVar[tuple[str, ...]] = ()
    list_order: ClassVar[str] = "DH_CRIACAO"

    # --- Leitura ---

    def list_application_types(self) -> list[DbRow]:
        """Lista os tipos de aplicação das emissões de RF.

        Args:
            None.

        Returns:
            list[DbRow]: `ID_TIPO_APLICACAO`, `DE_TIPO_APLICACAO` e a faixa
                (`VR_FREQ_INICIAL_MHZ` e `VR_FREQ_FINAL_MHZ`), em ordem de
                descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_TIPO_APLICACAO",
            columns=(
                "ID_TIPO_APLICACAO",
                "DE_TIPO_APLICACAO",
                "VR_FREQ_INICIAL_MHZ",
                "VR_FREQ_FINAL_MHZ",
            ),
            order_by=(("DE_TIPO_APLICACAO", "ASC"),),
        )

    def list_records(self, event_id: int) -> list[DbRow]:
        """Lista os registros de um evento, do mais recente ao mais antigo.

        Args:
            event_id (int): ID_EVENTO.

        Returns:
            list[DbRow]: Chave, `ID_ENTIDADE`, `DH_CRIACAO`, `list_columns` e
                `NO_ENTIDADE`, None no registro sem entidade.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        key = self.record.ID_COLUMN
        with self._unit_of_work():
            records = self._select_batch(
                self.record.TABLE,
                {"ID_EVENTO": event_id},
                columns=(key, "ID_ENTIDADE", "DH_CRIACAO", *self.list_columns),
                order_by=((self.list_order, "DESC"), (key, "DESC")),
            )
            return self._add_entity_names(records)

    def _add_entity_names(self, records: list[DbRow]) -> list[DbRow]:
        """Acrescenta a cada registro o nome da entidade dele.

        Args:
            records (list[DbRow]): Linhas com `ID_ENTIDADE`.

        Returns:
            list[DbRow]: As mesmas linhas com `NO_ENTIDADE`, None no registro sem
                entidade.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        # Duas leituras em vez de JOIN: o JOIN do DbHandler é INNER e deixaria de
        # fora os registros sem entidade.
        entities = self._select_batch(
            Entity.TABLE,
            {"ID_ENTIDADE__in": list({r["ID_ENTIDADE"] for r in records} - {None})},
            columns=("ID_ENTIDADE", "NO_ENTIDADE"),
        )
        names = {row["ID_ENTIDADE"]: row["NO_ENTIDADE"] for row in entities}
        return [
            {**row, "NO_ENTIDADE": names.get(row["ID_ENTIDADE"])} for row in records
        ]

    def get_record(self, record_id: int) -> DbRow | None:
        """Lê um registro com as tabelas anexas.

        A entidade e os responsáveis são lidos com o formulário.

        Args:
            record_id (int): Identificador do registro.

        Returns:
            DbRow | None: Colunas do registro e as chaves de `_read_children`;
                None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            row = self._select_row(
                self.record.TABLE, {self.record.ID_COLUMN: record_id}
            )
            return None if row is None else {**row, **self._read_children(row)}

    def _read_children(self, row: DbRow) -> DbRow:
        """Lê as tabelas anexas de um registro.

        Args:
            row (DbRow): Colunas da tabela do registro.

        Returns:
            DbRow: `FREQUENCIAS` (`VR_FREQUENCIA_MHZ`, `VR_BW_KHZ` e
                `ID_TIPO_APLICACAO`), `FISCAIS` (IDs) e `ANEXOS`
                (list_attachments).
        """
        record_id = cast(int, row[self.record.ID_COLUMN])
        where = {self.record.ID_COLUMN: record_id}
        fiscais = self._select_batch(
            self.fiscal.TABLE,
            where,
            columns=("ID_FISCAL",),
            order_by=(("ID_FISCAL", "ASC"),),
        )
        return {
            "FREQUENCIAS": self._select_batch(
                EmittedFrequency.TABLE,
                where,
                columns=("VR_FREQUENCIA_MHZ", "VR_BW_KHZ", "ID_TIPO_APLICACAO"),
                order_by=(("VR_FREQUENCIA_MHZ", "ASC"),),
            ),
            "FISCAIS": [row["ID_FISCAL"] for row in fiscais],
            "ANEXOS": self.list_attachments(record_id),
        }

    def list_attachments(self, record_id: int) -> list[DbRow]:
        """Lista os anexos de um registro na ordem de inclusão.

        Args:
            record_id (int): Identificador do registro.

        Returns:
            list[DbRow]: Chave do anexo, `NO_ARQUIVO`, `DE_TIPO_CONTEUDO`,
                `QT_TAMANHO_BYTES`, `TX_REFERENCIA_ARQUIVO` e `DH_CRIACAO`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        key = self.attachment.ID_COLUMN
        return self._select_batch(
            self.attachment.TABLE,
            {self.record.ID_COLUMN: record_id},
            columns=(key, *_ATTACHMENT_COLUMNS),
            order_by=(("DH_CRIACAO", "ASC"), (key, "ASC")),
        )

    def get_attachment(self, record_id: int, attachment_id: int) -> DbRow | None:
        """Lê um anexo com o evento do registro, para conferir o acesso.

        Args:
            record_id (int): Identificador do registro, do endereço.
            attachment_id (int): Identificador do anexo.

        Returns:
            DbRow | None: Colunas do anexo e `ID_EVENTO`; None se o anexo não
                existir ou for de outro registro.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        table, key = self.attachment.TABLE, self.record.ID_COLUMN
        columns = {name: (table, name) for name in _ATTACHMENT_COLUMNS}
        rows = self._select_batch(
            table,
            {self.attachment.ID_COLUMN: attachment_id, key: record_id},
            columns={**columns, "ID_EVENTO": (self.record.TABLE, "ID_EVENTO")},
            join=(self.record.TABLE, key, key),
            limit=1,
        )
        return rows[0] if rows else None

    # --- Gravação ---

    def insert_record(self, record: Record, author_id: int) -> tuple[int, int | None]:
        """Grava um registro com as tabelas filhas.

        Args:
            record (Record): Registro validado.
            author_id (int): Fiscal que cadastra, autor do ticket nos módulos
                que abrem um.

        Returns:
            tuple[int, int | None]: Identificador gravado e ID_ENTIDADE usada,
                que pode ter sido criada agora; None sem entidade.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se um insert não devolver o identificador.
        """
        with self._unit_of_work():
            entity_id = self._save_entity_and_responsibles(record)
            columns = {**record.columns(entity_id), "ID_EVENTO": record.event_id}
            if record.created_at is not None:
                columns["DH_CRIACAO"] = record.created_at
            record_id = self._insert_returning(record.TABLE, columns, record.ID_COLUMN)
            self._insert_children(record_id, record)
        return record_id, entity_id

    def update_record(
        self, record: Record, removed_attachment_ids: tuple[int, ...] = ()
    ) -> bool:
        """Atualiza um registro e substitui o conteúdo das tabelas filhas.

        O evento e o DH_CRIACAO originais são mantidos. Responsáveis novos são
        vinculados; os vínculos existentes ficam, porque valem para os outros
        registros da entidade no evento. Os anexos gravados ficam, menos os
        marcados; os novos se somam.

        Args:
            record (Record): Novos dados validados, com o `id`.
            removed_attachment_ids (tuple[int, ...]): Anexos gravados a apagar.

        Returns:
            bool: False se o registro não existir mais.

        Raises:
            ValueError: Se o registro não trouxer `id`.
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
        """
        if record.id is None:
            raise ValueError("A edição precisa do ID do registro.")
        where = {record.ID_COLUMN: record.id}
        with self._unit_of_work():
            columns = record.columns(self._save_entity_and_responsibles(record))
            if not self._update_row(record.TABLE, columns, where):
                return False
            self._delete_children(where)
            if removed_attachment_ids:
                key = f"{self.attachment.ID_COLUMN}__in"
                self._delete_batch(
                    self.attachment.TABLE, {**where, key: list(removed_attachment_ids)}
                )
            self._insert_children(record.id, record)
        return True

    def _save_entity_and_responsibles(self, record: Record) -> int | None:
        """Grava a entidade do registro, se houver, e vincula os responsáveis.

        Args:
            record (Record): Registro validado.

        Returns:
            int | None: ID_ENTIDADE usada; None no registro sem entidade.
        """
        if record.entity is None:
            return None
        entity_id = self.save_entity(record.entity)
        self.link_responsibles(record.event_id, entity_id, record.responsibles)
        return entity_id

    def _insert_children(self, record_id: int, record: Record) -> None:
        """Grava as frequências, os fiscais e os anexos novos do registro.

        Args:
            record_id (int): Identificador do registro.
            record (Record): Registro validado.

        Returns:
            None.
        """
        self._insert_batch(
            EmittedFrequency.TABLE,
            [
                item.columns(record.event_id, record.ID_COLUMN, record_id)
                for item in record.frequencies
            ],
        )
        for table, items in (
            (self.fiscal.TABLE, record.fiscais),
            (self.attachment.TABLE, record.attachments),
        ):
            self._insert_batch(table, [item.columns(record_id) for item in items])

    def _delete_children(self, where: DbRow) -> None:
        """Apaga as tabelas filhas de um registro, menos os anexos.

        Args:
            where (DbRow): Filtro do registro pai.

        Returns:
            None.
        """
        for table in (EmittedFrequency.TABLE, self.fiscal.TABLE, *self.child_tables):
            self._delete_batch(table, where)


class TicketedRecordHandler(RecordHandler, MunicipalityHandler, TicketOpeningHandler):
    """Registro que abre um ticket ao ser gravado: emissão suspeita ou incidente.

    Attributes:
        Os mesmos de RecordHandler.
    """

    def list_statuses(self) -> list[DbRow]:
        """Lista as situações possíveis do registro.

        Args:
            None.

        Returns:
            list[DbRow]: `CO_SITUACAO` e `DE_SITUACAO` em ordem de descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._list_domain("TB_SITUACAO", "SITUACAO")

    def insert_record(self, record: Record, author_id: int) -> tuple[int, int | None]:
        """Grava o registro e abre o ticket que o trata, na mesma transação.

        Os fiscais do registro são os designados no ticket.

        Args:
            record (Record): Registro validado.
            author_id (int): Fiscal que cadastra, autor da abertura do ticket.

        Returns:
            tuple[int, int | None]: O mesmo de RecordHandler.insert_record.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se um insert não devolver o identificador.
        """
        with self._unit_of_work():
            record_id, entity_id = super().insert_record(record, author_id)
            fiscais = tuple(TicketFiscal(item.fiscal_id) for item in record.fiscais)
            ticket = self._build_ticket(record_id, record.event_id, fiscais)
            self.open_ticket(ticket, author_id, automatic=True)
        return record_id, entity_id

    @abstractmethod
    def _build_ticket(
        self, record_id: int, event_id: int, fiscais: tuple[TicketFiscal, ...]
    ) -> Ticket:
        """Monta o ticket ligado ao registro.

        Args:
            record_id (int): Identificador do registro recém-gravado.
            event_id (int): ID_EVENTO.
            fiscais (tuple[TicketFiscal, ...]): Fiscais designados.

        Returns:
            Ticket: Ticket com o vínculo do registro.
        """
