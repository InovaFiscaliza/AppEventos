"""Lê e grava quem representa cada entidade no evento (TB_RESPONSAVEL)."""

from collections.abc import Iterable
from typing import cast

from src.infra.db_handler import DbRow
from src.modules.common.entity_handler import ENTITY_COLUMNS, EntityHandler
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
MAX_EVENT_ENTITIES = 12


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

    def list_event_entities(self, event_id: int) -> list[DbRow]:
        """Lista as entidades já registradas no evento, para reaproveitá-las.

        Toda entidade gravada num registro do evento tem ao menos um
        responsável vinculado nele; é por esse vínculo que ela é achada.

        Args:
            event_id (int): Evento.

        Returns:
            list[DbRow]: Colunas da entidade e `QT_RESPONSAVEIS` (vinculados no
                evento), até MAX_EVENT_ENTITIES, da vinculada por último à mais
                antiga.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            links = self._select_aggregate(
                Responsible.LINK_TABLE,
                {
                    "QT_RESPONSAVEIS": ("count", None, None),
                    "ID_ULTIMO": ("max", "ID_RESPONSAVEL_VINCULO", None),
                },
                group_by=("ID_ENTIDADE",),
                where={"ID_EVENTO": event_id},
            )
            links.sort(key=lambda row: cast(int, row["ID_ULTIMO"]), reverse=True)
            recent = links[:MAX_EVENT_ENTITIES]
            if not recent:
                return []
            rows = self._select_batch(
                Entity.TABLE,
                {"ID_ENTIDADE__in": [row["ID_ENTIDADE"] for row in recent]},
                columns=ENTITY_COLUMNS,
            )
        entities = {row["ID_ENTIDADE"]: row for row in rows}
        return [
            {
                **entities[link["ID_ENTIDADE"]],
                "QT_RESPONSAVEIS": link["QT_RESPONSAVEIS"],
            }
            for link in recent
        ]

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
