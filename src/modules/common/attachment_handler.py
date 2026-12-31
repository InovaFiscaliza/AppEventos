"""Lê os anexos (TB_<TABELA>_ANEXO) dos registros e dos tickets."""

from typing import ClassVar

from src.infra.db_handler import DbRow
from src.infra.events_db import EventsDb
from src.modules.common.models import Attachment

_COLUMNS = (
    "NO_ARQUIVO",
    "DE_TIPO_CONTEUDO",
    "QT_TAMANHO_BYTES",
    "TX_REFERENCIA_ARQUIVO",
    "DH_CRIACAO",
)


class AttachmentHandler(EventsDb):
    """Lista e localiza os anexos do registro que os guarda.

    Attributes:
        attachment (type[Attachment]): Classe da tabela de anexos do módulo.
        attachment_columns (tuple[str, ...]): Colunas próprias da tabela, lidas
            em `list_attachments` além das comuns.
    """

    attachment: ClassVar[type[Attachment]]
    attachment_columns: ClassVar[tuple[str, ...]] = ()

    def list_attachments(self, parent_id: int) -> list[DbRow]:
        """Lista os anexos de um registro na ordem de inclusão.

        Args:
            parent_id (int): Identificador do dono dos anexos.

        Returns:
            list[DbRow]: Chave do anexo, `NO_ARQUIVO`, `DE_TIPO_CONTEUDO`,
                `QT_TAMANHO_BYTES`, `TX_REFERENCIA_ARQUIVO`, `DH_CRIACAO` e
                `attachment_columns`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        key = self.attachment.ID_COLUMN
        return self._select_batch(
            self.attachment.TABLE,
            {self.attachment.PARENT_COLUMN: parent_id},
            columns=(key, *_COLUMNS, *self.attachment_columns),
            order_by=(("DH_CRIACAO", "ASC"), (key, "ASC")),
        )

    def get_attachment(self, parent_id: int, attachment_id: int) -> DbRow | None:
        """Lê um anexo com o evento do dono, para conferir o acesso.

        Args:
            parent_id (int): Identificador do dono do anexo, do endereço.
            attachment_id (int): Identificador do anexo.

        Returns:
            DbRow | None: Colunas do anexo e `ID_EVENTO`; None se o anexo não
                existir ou for de outro dono.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        table, parent = self.attachment.TABLE, self.attachment.PARENT_TABLE
        key = self.attachment.PARENT_COLUMN
        columns = {name: (table, name) for name in _COLUMNS}
        rows = self._select_batch(
            table,
            {self.attachment.ID_COLUMN: attachment_id, key: parent_id},
            columns={**columns, "ID_EVENTO": (parent, "ID_EVENTO")},
            join=(parent, key, key),
            limit=1,
        )
        return rows[0] if rows else None
