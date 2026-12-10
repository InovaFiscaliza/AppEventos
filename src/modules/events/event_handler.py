"""Consulta e persiste eventos e os vínculos da equipe de fiscalização."""

from collections.abc import Collection, Mapping
from typing import cast

from src.infra.db_handler import DbRow
from src.infra.events_db import EventsDb
from src.modules.events.models import EventGroup

_EVENT_ORDER = (("NO_EVENTO", "ASC"), ("ID_EVENTO", "ASC"))
# Evento excluído fica gravado com IC_ATIVO = 0 e só aparece na consulta, para leitura.
_ACTIVE = {"IC_ATIVO": 1}


class EventHandler(EventsDb):
    """Consulta e grava eventos e suas equipes no esquema SC_EVENTOS.

    As leituras consideram só os eventos ativos (IC_ATIVO = 1), exceto
    list_summaries e get_event, que alimentam a consulta.

    Args:
        None.

    Returns:
        EventHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Evento ---

    def list_summaries(self) -> list[DbRow]:
        """Lê nome, datas, município e coordenador de todos os eventos.

        Traz também os excluídos (IC_ATIVO = 0): a lista de consulta os mostra
        numa seção à parte.

        Args:
            None.

        Returns:
            list[DbRow]: ID, nome, datas e IC_ATIVO, com `MUNICIPIO` para exibição,
                `SG_UF` e `COORDENADOR` (nome do fiscal responsável), que podem
                ser None, por ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            events = self._select_batch(
                "TB_EVENTO",
                columns=(
                    "ID_EVENTO",
                    "NO_EVENTO",
                    "DT_INICIO",
                    "DT_FIM",
                    "CO_MUNICIPIO_IBGE",
                    "ID_FISCAL_RESPONSAVEL",
                    "IC_ATIVO",
                ),
                order_by=_EVENT_ORDER,
            )
            codes = {event["CO_MUNICIPIO_IBGE"] for event in events} - {None}
            municipalities = self._select_batch(
                "TB_MUNICIPIO",
                {"CO_MUNICIPIO_IBGE__in": list(codes)},
                columns=("CO_MUNICIPIO_IBGE", "NO_MUNICIPIO", "SG_UF"),
            )
            # O responsável é o fiscal marcado como coordenador na equipe.
            responsible = {event["ID_FISCAL_RESPONSAVEL"] for event in events} - {None}
            fiscais = self._select_batch(
                "TB_FISCAL",
                {"ID_FISCAL__in": list(responsible)},
                columns=("ID_FISCAL", "NO_FISCAL"),
            )
        by_code = {
            municipality["CO_MUNICIPIO_IBGE"]: municipality
            for municipality in municipalities
        }
        names = {fiscal["ID_FISCAL"]: fiscal["NO_FISCAL"] for fiscal in fiscais}
        summaries = []
        for event in events:
            municipality = by_code.get(event["CO_MUNICIPIO_IBGE"])
            summaries.append(
                {
                    **event,
                    "MUNICIPIO": (
                        f"{municipality['NO_MUNICIPIO']} ({municipality['SG_UF']})"
                        if municipality
                        else None
                    ),
                    "SG_UF": municipality["SG_UF"] if municipality else None,
                    "COORDENADOR": names.get(event["ID_FISCAL_RESPONSAVEL"]),
                }
            )
        return summaries

    def list_event_groups(self) -> list[EventGroup]:
        """Lista os grupos de eventos que um evento pode integrar.

        Args:
            None.

        Returns:
            list[EventGroup]: Grupos em ordem de nome. Pode ser vazia.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        rows = self._select_batch(
            "TB_GRUPO_EVENTO",
            columns=("ID_GRUPO_EVENTO", "NO_GRUPO_EVENTO"),
            order_by=(("NO_GRUPO_EVENTO", "ASC"),),
        )
        return [EventGroup.from_row(row) for row in rows]

    def get_event(self, event_id: int) -> DbRow | None:
        """Lê um evento com o nome do município e os IDs da equipe.

        Lê também os excluídos (IC_ATIVO = 0), que a consulta mostra só para
        leitura; quem grava confere IC_ATIVO antes.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            DbRow | None: Colunas de TB_EVENTO, `MUNICIPIO` para exibição (ou
                None) e `EQUIPE` com os IDs. None se o evento não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            event = self._select_row("TB_EVENTO", {"ID_EVENTO": event_id})
            if event is None:
                return None
            municipality = None
            if event["CO_MUNICIPIO_IBGE"] is not None:
                municipality = self._select_row(
                    "TB_MUNICIPIO",
                    {"CO_MUNICIPIO_IBGE": event["CO_MUNICIPIO_IBGE"]},
                    columns=("NO_MUNICIPIO", "SG_UF"),
                )
            return {
                **event,
                "MUNICIPIO": (
                    f"{municipality['NO_MUNICIPIO']} ({municipality['SG_UF']})"
                    if municipality
                    else None
                ),
                "EQUIPE": self._list_team_ids(event_id),
            }

    def get_event_by_action(self, code: int) -> DbRow | None:
        """Localiza o evento ativo que já usa uma ação de inspeção.

        Um evento excluído libera a ação para um novo cadastro.

        Args:
            code (int): Código numérico da ação de inspeção.

        Returns:
            DbRow | None: `ID_EVENTO` e `NO_EVENTO`, ou None se a ação estiver livre.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_row(
            "TB_EVENTO",
            {**_ACTIVE, "CO_ACAO_INSPECAO": code},
            columns=("ID_EVENTO", "NO_EVENTO"),
        )

    def insert_event(self, data: Mapping[str, object], team: Collection[int]) -> int:
        """Insere um evento e sua equipe na mesma transação.

        Args:
            data (Mapping[str, object]): Colunas e valores validados de TB_EVENTO.
            team (Collection[int]): IDs únicos dos fiscais, incluindo o
                responsável quando informado. Pode ser vazia.

        Returns:
            int: Identificador do evento inserido.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação ou a transação falhar.
            RuntimeError: Se o insert não devolver o identificador do evento.
        """
        with self._unit_of_work():
            event = self._insert_row("TB_EVENTO", data, returning=("ID_EVENTO",))
            if event is None:
                raise RuntimeError(
                    "A inserção do evento não retornou seu identificador."
                )
            event_id = cast(int, event["ID_EVENTO"])
            self._insert_team(event_id, team, data.get("ID_FISCAL_RESPONSAVEL"))
        return event_id

    def update_event(
        self, event_id: int, data: Mapping[str, object], team: Collection[int]
    ) -> bool:
        """Atualiza um evento e sua equipe na mesma transação.

        Os vínculos que permanecem conservam seus papéis. Muda apenas a
        coordenação de quem deixa de ser ou passa a ser o responsável.

        Args:
            event_id (int): Identificador do evento.
            data (Mapping[str, object]): Colunas e valores validados de TB_EVENTO.
            team (Collection[int]): IDs únicos dos fiscais, incluindo o
                responsável quando informado. Pode ser vazia.

        Returns:
            bool: False se o evento não existir ou tiver sido excluído.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação ou a transação falhar.
        """
        responsible = data.get("ID_FISCAL_RESPONSAVEL")
        with self._unit_of_work():
            # O bloqueio impede que duas edições alterem a equipe ao mesmo tempo.
            event = self._select_batch(
                "TB_EVENTO",
                {**_ACTIVE, "ID_EVENTO": event_id},
                columns=("ID_FISCAL_RESPONSAVEL",),
                for_update=True,
            )
            if not event:
                return False
            previous = event[0]["ID_FISCAL_RESPONSAVEL"]
            current = set(self._list_team_ids(event_id))

            self._update_row("TB_EVENTO", data, {"ID_EVENTO": event_id})
            if removed := sorted(current - set(team)):
                self._delete_batch(
                    "TB_EVENTO_FISCAL",
                    {"ID_EVENTO": event_id, "ID_FISCAL__in": removed},
                )
            if previous != responsible:
                self._set_coordination(event_id, previous, 0)
                self._set_coordination(event_id, responsible, 1)
            self._insert_team(event_id, set(team) - current, responsible)
        return True

    def deactivate_event(self, event_id: int) -> bool:
        """Exclui um evento gravando IC_ATIVO = 0.

        Nada é apagado: a equipe e os registros vinculados (incidentes,
        emissões e testes) continuam no banco, mas o evento deixa de ser lido.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            bool: True se o evento foi excluído e False se ele não existia ou
                já estava excluído.

        Raises:
            psycopg.Error: Se a gravação falhar.
        """
        return (
            self._update_row(
                "TB_EVENTO", {"IC_ATIVO": 0}, {**_ACTIVE, "ID_EVENTO": event_id}
            )
            > 0
        )

    def reactivate_event(self, event_id: int) -> bool:
        """Reativa um evento desativado gravando IC_ATIVO = 1.

        A condição IC_ATIVO = 0 evita reativar duas vezes. O índice único parcial
        de CO_ACAO_INSPECAO recusa a gravação se outro evento ativo já usar a
        mesma ação de inspeção.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            bool: True se o evento foi reativado e False se ele não existia ou
                já estava ativo.

        Raises:
            psycopg.Error: Se a gravação falhar, inclusive por conflito de ação.
        """
        return (
            self._update_row(
                "TB_EVENTO", {"IC_ATIVO": 1}, {"IC_ATIVO": 0, "ID_EVENTO": event_id}
            )
            > 0
        )

    # --- Município ---

    def find_municipality(self, codes: Collection[int]) -> dict[str, int | str] | None:
        """Procura uma única correspondência no cadastro de municípios.

        Args:
            codes (Collection[int]): Códigos IBGE retornados pelo serviço geográfico.

        Returns:
            dict[str, int | str] | None: `code`, `name` e `state` (UF) do
                município, ou None quando nenhum ou mais de um código está cadastrado.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        # Duas linhas bastam para detectar uma correspondência ambígua.
        municipalities = self._select_batch(
            "TB_MUNICIPIO",
            where={"CO_MUNICIPIO_IBGE__in": list(codes)},
            columns={
                "code": ("TB_MUNICIPIO", "CO_MUNICIPIO_IBGE"),
                "name": ("TB_MUNICIPIO", "NO_MUNICIPIO"),
                "state": ("TB_MUNICIPIO", "SG_UF"),
            },
            limit=2,
        )
        if len(municipalities) != 1:
            return None
        return cast(dict[str, int | str], municipalities[0])

    # --- Acesso ---

    def fetch_access(
        self, fiscal_id: int, global_role: str | None
    ) -> tuple[set[str], list[DbRow], list[DbRow]]:
        """Lê os papéis e os eventos do fiscal em uma única conexão.

        Args:
            fiscal_id (int): Identificador do fiscal autenticado.
            global_role (str | None): Papel que dá acesso a todos os eventos,
                ou None quando o perfil solicitado não é global.

        Returns:
            tuple[set[str], list[DbRow], list[DbRow]]: Papéis ativos, eventos
                em que o fiscal integra a equipe e eventos acessíveis. Os
                acessíveis são todos quando o papel global está ativo e os da
                equipe nos demais casos.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        # Sem a transação, cada leitura abriria e fecharia sua própria conexão.
        with self._unit_of_work():
            roles = self._list_active_roles(fiscal_id)
            linked = self._list_fiscal_events(fiscal_id)
            accessible = self._list_events() if global_role in roles else linked
        return roles, linked, accessible

    # --- Auxiliares ---

    def _list_team_ids(self, event_id: int) -> list[int]:
        """Lista os fiscais vinculados ao evento.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            list[int]: IDs em ordem crescente. Pode ser vazia.
        """
        rows = self._select_batch(
            "TB_EVENTO_FISCAL",
            {"ID_EVENTO": event_id},
            columns=("ID_FISCAL",),
            order_by=(("ID_FISCAL", "ASC"),),
        )
        return [cast(int, row["ID_FISCAL"]) for row in rows]

    def _insert_team(
        self, event_id: int, team: Collection[int], responsible: object
    ) -> None:
        """Vincula os fiscais ao evento e marca a coordenação do responsável.

        Uma chave estrangeira diferida confere essa marcação no commit.

        Args:
            event_id (int): Identificador do evento inserido.
            team (Collection[int]): IDs únicos dos fiscais. Pode ser vazia.
            responsible (object): ID do responsável ou None.

        Returns:
            None.
        """
        links = [
            {
                "ID_EVENTO": event_id,
                "ID_FISCAL": fiscal_id,
                "IC_COORDENACAO": int(fiscal_id == responsible),
            }
            for fiscal_id in sorted(team)
        ]
        self._insert_batch("TB_EVENTO_FISCAL", links)

    def _set_coordination(self, event_id: int, fiscal_id: object, value: int) -> None:
        """Marca ou desmarca a coordenação de um fiscal já vinculado.

        Args:
            event_id (int): Identificador do evento.
            fiscal_id (object): ID do fiscal, ou None quando não há o que alterar.
            value (int): 1 para marcar e 0 para desmarcar.

        Returns:
            None.
        """
        if fiscal_id is not None:
            self._update_row(
                "TB_EVENTO_FISCAL",
                {"IC_COORDENACAO": value},
                {"ID_EVENTO": event_id, "ID_FISCAL": fiscal_id},
            )

    def _list_active_roles(self, fiscal_id: int) -> set[str]:
        """Lista os papéis globais ativos do fiscal.

        Args:
            fiscal_id (int): Identificador do fiscal.

        Returns:
            set[str]: Nomes dos papéis. Pode ser vazio.
        """
        rows = self._select_batch(
            "TB_ROLES",
            columns=("NA_ROLE",),
            join=("TB_FISCAL_ROLE", "ID_ROLE", "FK_ROLE"),
            joined_where={"ID_FISCAL": fiscal_id, "IS_ACTIVE": True},
        )
        return {cast(str, row["NA_ROLE"]) for row in rows}

    def _list_fiscal_events(self, fiscal_id: int) -> list[DbRow]:
        """Lista os eventos ativos em que o fiscal integra a equipe.

        Args:
            fiscal_id (int): Identificador do fiscal.

        Returns:
            list[DbRow]: ID, nome e indicador de coordenação, por ordem de nome.
        """
        return self._select_batch(
            "TB_EVENTO",
            _ACTIVE,
            columns={
                "ID_EVENTO": ("TB_EVENTO", "ID_EVENTO"),
                "NO_EVENTO": ("TB_EVENTO", "NO_EVENTO"),
                "IC_COORDENACAO": ("TB_EVENTO_FISCAL", "IC_COORDENACAO"),
            },
            join=("TB_EVENTO_FISCAL", "ID_EVENTO", "ID_EVENTO"),
            joined_where={"ID_FISCAL": fiscal_id},
            order_by=_EVENT_ORDER,
        )

    def _list_events(self) -> list[DbRow]:
        """Lista todos os eventos ativos.

        Args:
            None.

        Returns:
            list[DbRow]: ID e nome, por ordem de nome.
        """
        return self._select_batch(
            "TB_EVENTO",
            _ACTIVE,
            columns=("ID_EVENTO", "NO_EVENTO"),
            order_by=_EVENT_ORDER,
        )
