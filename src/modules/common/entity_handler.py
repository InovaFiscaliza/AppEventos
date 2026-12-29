"""Lê e grava entidades (TB_ENTIDADE) e os perfis que as classificam."""

import re
from collections.abc import Mapping
from typing import cast

from src.infra.db_handler import DbRow
from src.infra.events_db import EventsDb
from src.modules.common.models import Entity

ENTITY_COLUMNS = ("ID_ENTIDADE", "CO_PERFIL", "NO_ENTIDADE", "CO_DOCUMENTO")
MAX_ENTITY_RESULTS = 10


class EntityHandler(EventsDb):
    """Lê e grava entidades no SC_EVENTOS.

    Os handlers dos módulos que gravam uma entidade junto com o próprio
    registro herdam esta classe, para que tudo ocorra na mesma conexão e
    transação.

    Args:
        None.

    Returns:
        EntityHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Listas do formulário ---

    def list_profiles(self) -> list[DbRow]:
        """Lista os perfis de entidade (pessoa física, jurídica, estrangeira...).

        Args:
            None.

        Returns:
            list[DbRow]: `CO_PERFIL` e `DE_PERFIL` em ordem de descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_PERFIL_ENTIDADE",
            columns=("CO_PERFIL", "DE_PERFIL"),
            order_by=(("DE_PERFIL", "ASC"),),
        )

    # --- Entidades ---

    def find_entities(self, term: str) -> list[DbRow]:
        """Procura entidades pelo nome ou pelo começo do documento.

        Args:
            term (str): Texto digitado. Com algum dígito, procura também pelo
                começo do documento, ignorando pontos, traços, barras e espaços.

        Returns:
            list[DbRow]: Até MAX_ENTITY_RESULTS entidades em ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._find_by_name_or_document(
            Entity.TABLE,
            ("ID_ENTIDADE", "NO_ENTIDADE"),
            ENTITY_COLUMNS,
            term,
            MAX_ENTITY_RESULTS,
        )

    def get_entity(self, entity_id: int) -> DbRow | None:
        """Lê uma entidade.

        Args:
            entity_id (int): Identificador da entidade.

        Returns:
            DbRow | None: Perfil, nome e documento da entidade, ou None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            Entity.TABLE, {"ID_ENTIDADE": entity_id}, columns=ENTITY_COLUMNS
        )

    def get_entity_by_document(self, profile: str, document: str) -> DbRow | None:
        """Localiza a entidade do mesmo perfil que já usa um documento.

        Args:
            profile (str): CO_PERFIL da entidade nova.
            document (str): Documento normalizado.

        Returns:
            DbRow | None: A entidade encontrada, ou None.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            Entity.TABLE,
            {"CO_PERFIL": profile, "CO_DOCUMENTO": document},
            columns=ENTITY_COLUMNS,
        )

    def save_entity(self, entity: Entity) -> int:
        """Devolve o ID da entidade já cadastrada ou grava a nova.

        Args:
            entity (Entity): Entidade escolhida (com `id`) ou nova (sem `id`).

        Returns:
            int: ID_ENTIDADE.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se o insert não devolver o identificador.
        """
        if entity.id is not None:
            return entity.id
        row = self._insert_row(
            Entity.TABLE, entity.columns(), returning=("ID_ENTIDADE",)
        )
        if row is None:
            raise RuntimeError("A inserção da entidade não retornou seu identificador.")
        return cast(int, row["ID_ENTIDADE"])

    # --- Auxiliares de busca ---

    def _find_by_name_or_document(
        self,
        table: str,
        keys: tuple[str, str],
        columns: tuple[str, ...],
        term: str,
        limit: int,
        where: Mapping[str, object] | None = None,
    ) -> list[DbRow]:
        """Procura pelo nome ou pelo começo de CO_DOCUMENTO.

        Primeiro os nomes que contêm o texto; depois, se ele tiver algum
        dígito, os documentos que começam por ele, ignorando pontos, traços,
        barras e espaços. Serve também ao ResponsibleHandler.

        Args:
            table (str): TB_ENTIDADE ou TB_RESPONSAVEL.
            keys (tuple[str, str]): Colunas do ID e do nome.
            columns (tuple[str, ...]): Colunas lidas.
            term (str): Texto digitado.
            limit (int): Máximo de linhas devolvidas.
            where (Mapping[str, object] | None): Filtros somados aos da busca.

        Returns:
            list[DbRow]: Linhas em ordem de nome, sem repetição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        id_column, name_column = keys
        options = {
            "columns": columns,
            "order_by": ((name_column, "ASC"), (id_column, "ASC")),
            "limit": limit,
        }
        pattern = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._unit_of_work():
            found = self._select_batch(
                table,
                {f"{name_column}__ilike": f"%{pattern}%", **(where or {})},
                **options,
            )
            document = re.sub(r"[.\-/\s]", "", pattern)
            if re.search(r"\d", document):
                by_document = self._select_batch(
                    table,
                    {"CO_DOCUMENTO__ilike": f"{document}%", **(where or {})},
                    **options,
                )
                known = {row[id_column] for row in found}
                found += [row for row in by_document if row[id_column] not in known]
        return found[:limit]
