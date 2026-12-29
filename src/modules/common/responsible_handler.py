"""Lê e grava quem representa cada entidade no evento (TB_RESPONSAVEL)."""

from collections.abc import Iterable
from datetime import datetime
from typing import cast

from psycopg import sql

from src.infra.db_handler import DbRow
from src.modules.common.entity_handler import (
    ENTITY_COLUMNS,
    MAX_ENTITY_RESULTS,
    EntityHandler,
)
from src.modules.common.models import Entity, Responsible

_RESPONSIBLE_COLUMNS = (
    "ID_RESPONSAVEL",
    "NO_RESPONSAVEL",
    "CO_DOCUMENTO",
    "IC_ESTRANGEIRO",
    "CO_TELEFONE",
    "ED_EMAIL",
)
MAX_RESPONSIBLE_RESULTS = 10
MAX_PREVIOUS_RESPONSIBLES = 5


class ResponsibleHandler(EntityHandler):
    """Lê e grava responsáveis e seus vínculos com a entidade no evento.

    O responsável só existe como representante de uma entidade: o handler
    estende o da entidade e aproveita a mesma busca por nome ou documento.

    Args:
        None.

    Returns:
        ResponsibleHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Responsáveis ---

    def list_responsibles(self, event_id: int, entity_id: int) -> list[DbRow]:
        """Lista quem representa a entidade no evento.

        Args:
            event_id (int): Evento.
            entity_id (int): Entidade.

        Returns:
            list[DbRow]: Colunas de TB_RESPONSAVEL em ordem de nome. Vazia se a
                entidade ainda não tiver responsável no evento.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            links = self._select_batch(
                Responsible.LINK_TABLE,
                {"ID_EVENTO": event_id, "ID_ENTIDADE": entity_id},
                columns=("ID_RESPONSAVEL",),
            )
            ids = [cast(int, row["ID_RESPONSAVEL"]) for row in links]
            return self._select_batch(
                Responsible.TABLE,
                {"ID_RESPONSAVEL__in": ids},
                columns=_RESPONSIBLE_COLUMNS,
                order_by=(("NO_RESPONSAVEL", "ASC"), ("ID_RESPONSAVEL", "ASC")),
            )

    def list_previous_responsibles(self, event_id: int, entity_id: int) -> list[DbRow]:
        """Lista quem representou a entidade em outros eventos, para sugerir.

        Quem já a representa no evento fica de fora: vem de list_responsibles.

        Args:
            event_id (int): Evento de trabalho.
            entity_id (int): Entidade.

        Returns:
            list[DbRow]: Colunas de TB_RESPONSAVEL e `NO_EVENTO`, o último em que
                a pessoa foi vinculada à entidade. Até MAX_PREVIOUS_RESPONSIBLES,
                da vinculada por último à mais antiga.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        query = sql.SQL(
            "SELECT * FROM ("
            'SELECT DISTINCT ON (pessoa."ID_RESPONSAVEL") {columns}, '
            'evento."NO_EVENTO", vinculo."DH_CRIACAO" AS "DH_VINCULO" '
            "FROM {links} AS vinculo "
            'JOIN {people} AS pessoa USING ("ID_RESPONSAVEL") '
            'JOIN {events} AS evento USING ("ID_EVENTO") '
            'WHERE vinculo."ID_ENTIDADE" = %s AND evento."IC_ATIVO" = 1 '
            "AND NOT EXISTS (SELECT 1 FROM {links} AS atual "
            'WHERE atual."ID_EVENTO" = %s '
            'AND atual."ID_ENTIDADE" = vinculo."ID_ENTIDADE" '
            'AND atual."ID_RESPONSAVEL" = vinculo."ID_RESPONSAVEL") '
            'ORDER BY pessoa."ID_RESPONSAVEL", vinculo."DH_CRIACAO" DESC'
            ') AS anteriores ORDER BY "DH_VINCULO" DESC, "ID_RESPONSAVEL" LIMIT %s'
        ).format(
            columns=sql.SQL(", ").join(
                sql.Identifier("pessoa", column) for column in _RESPONSIBLE_COLUMNS
            ),
            links=self._table_identifier(Responsible.LINK_TABLE),
            people=self._table_identifier(Responsible.TABLE),
            events=self._table_identifier("TB_EVENTO"),
        )
        return self._select_raw(query, (entity_id, event_id, MAX_PREVIOUS_RESPONSIBLES))

    # --- Entidades do evento ---

    def list_event_entities(self, event_id: int) -> list[DbRow]:
        """Lista as entidades já registradas no evento, para reaproveitá-las.

        São as que têm responsável vinculado no evento e as das UTEs dele ou do
        grupo a que ele pertence, que não têm responsáveis.

        Args:
            event_id (int): Evento.

        Returns:
            list[DbRow]: Colunas da entidade e `QT_RESPONSAVEIS` (vinculados no
                evento), da registrada por último à mais antiga.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            event = self._select_row(
                "TB_EVENTO", {"ID_EVENTO": event_id}, columns=("ID_GRUPO_EVENTO",)
            )
            if event is None:
                return []
            sources = [
                (Responsible.LINK_TABLE, {"ID_EVENTO": event_id}),
                ("TB_UTE", {"ID_EVENTO": event_id}),
            ]
            if event["ID_GRUPO_EVENTO"] is not None:
                sources.append(
                    ("TB_UTE", {"ID_GRUPO_EVENTO": event["ID_GRUPO_EVENTO"]})
                )
            responsibles: dict[int, int] = {}
            latest: dict[int, datetime] = {}
            for table, where in sources:
                for row in self._select_aggregate(
                    table,
                    {
                        "QT_REGISTROS": ("count", None, None),
                        "DH_ULTIMO": ("max", "DH_CRIACAO", None),
                    },
                    group_by=("ID_ENTIDADE",),
                    where=where,
                ):
                    entity_id = cast(int, row["ID_ENTIDADE"])
                    created_at = cast(datetime, row["DH_ULTIMO"])
                    latest[entity_id] = max(
                        created_at, latest.get(entity_id, created_at)
                    )
                    if table == Responsible.LINK_TABLE:
                        responsibles[entity_id] = cast(int, row["QT_REGISTROS"])
            rows = self._select_batch(
                Entity.TABLE,
                {"ID_ENTIDADE__in": list(latest)},
                columns=ENTITY_COLUMNS,
            )
        rows.sort(key=lambda row: latest[cast(int, row["ID_ENTIDADE"])], reverse=True)
        return [
            {
                **row,
                "QT_RESPONSAVEIS": responsibles.get(cast(int, row["ID_ENTIDADE"]), 0),
            }
            for row in rows
        ]

    def find_event_entities(self, term: str, event_id: int) -> list[DbRow]:
        """Procura em todas as entidades, com as do evento em primeiro lugar.

        Args:
            term (str): Texto digitado, com as regras de find_entities.
            event_id (int): Evento de trabalho.

        Returns:
            list[DbRow]: Até MAX_ENTITY_RESULTS entidades, com `IN_EVENTO` (bool),
                `QT_RESPONSAVEIS` (no evento) e `NO_ULTIMO_EVENTO`, o último em que
                a de fora do evento foi registrada, ou None.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            totals = {
                row["ID_ENTIDADE"]: row["QT_RESPONSAVEIS"]
                for row in self.list_event_entities(event_id)
            }
            in_event = self._find_by_name_or_document(
                Entity.TABLE,
                ("ID_ENTIDADE", "NO_ENTIDADE"),
                ENTITY_COLUMNS,
                term,
                MAX_ENTITY_RESULTS,
                {"ID_ENTIDADE__in": list(totals)},
            )
            others = [
                row
                for row in self.find_entities(term)
                if row["ID_ENTIDADE"] not in totals
            ][: MAX_ENTITY_RESULTS - len(in_event)]
            last_events = self._list_last_events(
                [cast(int, row["ID_ENTIDADE"]) for row in others]
            )
        return [
            {
                **row,
                "IN_EVENTO": row["ID_ENTIDADE"] in totals,
                "QT_RESPONSAVEIS": totals.get(row["ID_ENTIDADE"], 0),
                "NO_ULTIMO_EVENTO": last_events.get(cast(int, row["ID_ENTIDADE"])),
            }
            for row in in_event + others
        ]

    def _list_last_events(self, entity_ids: list[int]) -> dict[int, str]:
        """Lê o nome do último evento em que cada entidade foi registrada.

        Args:
            entity_ids (list[int]): Entidades.

        Returns:
            dict[int, str]: Nome do evento pela entidade. Sem as que nunca foram
                registradas num evento ativo; a UTE de um grupo não conta.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        if not entity_ids:
            return {}
        query = sql.SQL(
            'SELECT DISTINCT ON (uso."ID_ENTIDADE") '
            'uso."ID_ENTIDADE", evento."NO_EVENTO" FROM ('
            'SELECT "ID_ENTIDADE", "ID_EVENTO", "DH_CRIACAO" FROM {links} '
            'UNION ALL SELECT "ID_ENTIDADE", "ID_EVENTO", "DH_CRIACAO" FROM {utes}'
            ') AS uso JOIN {events} AS evento USING ("ID_EVENTO") '
            'WHERE uso."ID_ENTIDADE" = ANY(%s) AND evento."IC_ATIVO" = 1 '
            'ORDER BY uso."ID_ENTIDADE", uso."DH_CRIACAO" DESC'
        ).format(
            links=self._table_identifier(Responsible.LINK_TABLE),
            utes=self._table_identifier("TB_UTE"),
            events=self._table_identifier("TB_EVENTO"),
        )
        return {
            cast(int, row["ID_ENTIDADE"]): cast(str, row["NO_EVENTO"])
            for row in self._select_raw(query, (entity_ids,))
        }

    # --- Busca de pessoas ---

    def find_responsibles(self, term: str) -> list[DbRow]:
        """Procura pessoas pelo nome ou pelo começo do documento.

        Args:
            term (str): Texto digitado. Com algum dígito, procura também pelo
                começo do CPF ou passaporte, ignorando pontos, traços e espaços.

        Returns:
            list[DbRow]: Até MAX_RESPONSIBLE_RESULTS pessoas em ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._find_by_name_or_document(
            Responsible.TABLE,
            ("ID_RESPONSAVEL", "NO_RESPONSAVEL"),
            _RESPONSIBLE_COLUMNS,
            term,
            MAX_RESPONSIBLE_RESULTS,
        )

    def get_responsible(self, responsible_id: int) -> DbRow | None:
        """Lê um responsável.

        Args:
            responsible_id (int): Identificador do responsável.

        Returns:
            DbRow | None: Colunas de TB_RESPONSAVEL, ou None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            Responsible.TABLE,
            {"ID_RESPONSAVEL": responsible_id},
            columns=_RESPONSIBLE_COLUMNS,
        )

    def get_responsible_by_document(self, document: str) -> DbRow | None:
        """Localiza a pessoa que já usa um CPF.

        Documento estrangeiro não é procurado: não tem formato garantido.

        Args:
            document (str): CPF só com dígitos.

        Returns:
            DbRow | None: O responsável encontrado, ou None.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            Responsible.TABLE,
            {"CO_DOCUMENTO": document, "IC_ESTRANGEIRO": 0},
            columns=_RESPONSIBLE_COLUMNS,
        )

    def link_responsibles(
        self, event_id: int, entity_id: int, responsibles: Iterable[Responsible]
    ) -> None:
        """Grava os responsáveis e vincula todos à entidade no evento.

        Vínculos que já existem não são repetidos. Chamado dentro da transação
        de quem grava o registro da entidade.

        Args:
            event_id (int): Evento do registro.
            entity_id (int): Entidade do registro.
            responsibles (Iterable[Responsible]): Pessoas a gravar ou atualizar.

        Returns:
            None.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se o insert de um responsável não devolver o identificador.
        """
        ids = [self._save_responsible(person) for person in responsibles]

        where = {"ID_EVENTO": event_id, "ID_ENTIDADE": entity_id}
        linked = {
            row["ID_RESPONSAVEL"]
            for row in self._select_batch(
                Responsible.LINK_TABLE, where, columns=("ID_RESPONSAVEL",)
            )
        }
        new_ids = list(dict.fromkeys(item for item in ids if item not in linked))
        self._insert_batch(
            Responsible.LINK_TABLE,
            [{**where, "ID_RESPONSAVEL": item} for item in new_ids],
        )

    # --- Auxiliares de gravação ---

    def _save_responsible(self, person: Responsible) -> int:
        """Atualiza a pessoa já cadastrada ou grava a nova.

        A pessoa sem `id` cujo CPF já está cadastrado é a mesma pessoa: não é
        duplicada. Em ambos os casos, nome, telefone e e-mail recebidos
        substituem os gravados (campo vazio apaga o valor); o documento não
        muda.

        Args:
            person (Responsible): Responsável validado.

        Returns:
            int: ID_RESPONSAVEL da pessoa.

        Raises:
            RuntimeError: Se o insert não devolver o identificador.
        """
        person_id = person.id
        if person_id is None and person.document_code and not person.is_foreign:
            found = self.get_responsible_by_document(person.document_code)
            person_id = cast(int, found["ID_RESPONSAVEL"]) if found else None
        if person_id is not None:
            self._update_row(
                Responsible.TABLE,
                {
                    "NO_RESPONSAVEL": person.name,
                    "CO_TELEFONE": person.phone_code,
                    "ED_EMAIL": person.email,
                },
                {"ID_RESPONSAVEL": person_id},
            )
            return person_id
        row = self._insert_row(
            Responsible.TABLE, person.columns(), returning=("ID_RESPONSAVEL",)
        )
        if row is None:
            raise RuntimeError(
                "A inserção do responsável não retornou seu identificador."
            )
        return cast(int, row["ID_RESPONSAVEL"])
