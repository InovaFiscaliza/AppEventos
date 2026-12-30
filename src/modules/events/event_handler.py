"""Consulta e persiste eventos e os vínculos da equipe de fiscalização."""

from collections.abc import Collection, Sequence
from dataclasses import replace
from typing import cast

from src.infra.db_handler import DbRow
from src.modules.events.models import Event, EventGroup
from src.modules.tagging.label_batch_writer import LabelBatchWriter
from src.modules.tagging.models import LabelBatch, LabelBatchChanges, TaggingError

_EVENT_ORDER = (("NO_EVENTO", "ASC"), ("ID_EVENTO", "ASC"))
# Evento excluído fica gravado com IC_ATIVO = 0 e só aparece na consulta, para leitura.
_ACTIVE = {"IC_ATIVO": 1}
_GROUP_COLUMNS = ("ID_GRUPO_EVENTO", "NO_GRUPO_EVENTO", "IC_TESTE_ETIQUETAGEM")


class EventHandler(LabelBatchWriter):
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
            list[DbRow]: ID, nome, datas, IC_ATIVO e ID_GRUPO_EVENTO, com
                `MUNICIPIO` para exibição,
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
                    "ID_GRUPO_EVENTO",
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
            columns=_GROUP_COLUMNS,
            order_by=(("NO_GRUPO_EVENTO", "ASC"),),
        )
        return [EventGroup.from_row(row) for row in rows]

    def find_event_group(self, name: str) -> EventGroup | None:
        """Procura um grupo pelo nome, sem diferenciar maiúsculas de minúsculas.

        Args:
            name (str): Nome completo do grupo.

        Returns:
            EventGroup | None: Grupo com esse nome, ou None se não houver.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        rows = self._select_batch(
            "TB_GRUPO_EVENTO",
            {"NO_GRUPO_EVENTO__lower_eq": name},
            columns=_GROUP_COLUMNS,
            limit=1,
        )
        return EventGroup.from_row(rows[0]) if rows else None

    def get_event_group(self, group_id: int) -> EventGroup | None:
        """Lê um grupo de eventos.

        Args:
            group_id (int): ID_GRUPO_EVENTO.

        Returns:
            EventGroup | None: Grupo, ou None se ele não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        row = self._select_row(
            "TB_GRUPO_EVENTO", {"ID_GRUPO_EVENTO": group_id}, columns=_GROUP_COLUMNS
        )
        return None if row is None else EventGroup.from_row(row)

    def list_group_event_ids(self, group_id: int) -> set[int]:
        """Lê os eventos ativos de um grupo, que podem receber lotes de sede.

        Args:
            group_id (int): ID_GRUPO_EVENTO.

        Returns:
            set[int]: ID_EVENTO dos eventos ativos do grupo.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        rows = self._select_batch(
            "TB_EVENTO",
            {**_ACTIVE, "ID_GRUPO_EVENTO": group_id},
            columns=("ID_EVENTO",),
        )
        return {row["ID_EVENTO"] for row in rows}

    def list_tested_events(self, group_id: int) -> list[str]:
        """Lê os eventos ativos do grupo que têm teste de etiquetagem.

        Args:
            group_id (int): ID_GRUPO_EVENTO.

        Returns:
            list[str]: Nomes em ordem alfabética. Vazia se nenhum tiver.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        rows = self._select_batch(
            "TB_EVENTO",
            {**_ACTIVE, "ID_GRUPO_EVENTO": group_id, "IC_TESTE_ETIQUETAGEM": 1},
            columns=("NO_EVENTO",),
            order_by=(("NO_EVENTO", "ASC"),),
        )
        return [row["NO_EVENTO"] for row in rows]

    def update_event_group(
        self, group: EventGroup, changes: LabelBatchChanges | None = None
    ) -> bool:
        """Grava o nome, o indicador de teste e os lotes do grupo, tudo ou nada.

        Desligar o teste não apaga os lotes: como no evento, só esconde as
        etiquetas dos cadastros.

        Args:
            group (EventGroup): Grupo com os valores novos, já validados.
            changes (LabelBatchChanges | None): Lotes alterados, excluídos e
                novos; None não mexe nos lotes.

        Returns:
            bool: False se o grupo ou um lote alterado não existir mais; nada
                é gravado.

        Raises:
            psycopg.errors.UniqueViolation: Se outro grupo já tiver o nome.
            TaggingError: Se uma mudança deixar de fora etiquetas usadas.
            BatchOverlapError: Se uma faixa se sobrepuser à de outro lote.
            psycopg.Error: Se a gravação falhar.
        """
        with self._unit_of_work():
            locked = self._select_batch(
                "TB_GRUPO_EVENTO",
                {"ID_GRUPO_EVENTO": group.id},
                columns=("ID_GRUPO_EVENTO",),
                for_update=True,
            )
            if not locked:
                return False
            if changes is not None and not self._apply_batch_changes(group.id, changes):
                return False
            changed = self._update_row(
                EventGroup.TABLE, group.columns(), {"ID_GRUPO_EVENTO": group.id}
            )
        return changed > 0

    def insert_event_group(
        self, group: EventGroup, batches: Sequence[LabelBatch] = ()
    ) -> EventGroup:
        """Grava um grupo de eventos e seus lotes de etiquetas, tudo ou nada.

        Args:
            group (EventGroup): Grupo validado, ainda sem `id`.
            batches (Sequence[LabelBatch]): Lotes gerais, ainda sem o grupo.

        Returns:
            EventGroup: Grupo com o identificador gerado.

        Raises:
            psycopg.errors.UniqueViolation: Se já houver um grupo com o nome.
            psycopg.Error: Se a gravação falhar.
            RuntimeError: Se o insert não devolver o grupo.
        """
        with self._unit_of_work():
            row = self._insert_row(
                EventGroup.TABLE, group.columns(), returning=_GROUP_COLUMNS
            )
            if row is None:
                raise RuntimeError(
                    "A inserção do grupo não retornou seu identificador."
                )
            group = EventGroup.from_row(row)
            self._add_label_batches(
                [replace(batch, event_group_id=group.id) for batch in batches]
            )
        return group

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

    def list_team(self, event_id: int) -> list[DbRow]:
        """Lista os fiscais da equipe do evento, que podem participar dos registros.

        Args:
            event_id (int): Identificador do evento de trabalho.

        Returns:
            list[DbRow]: `ID_FISCAL` e `NO_FISCAL` em ordem alfabética. Vazia
                se o evento não tiver equipe.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            ids = self._list_team_ids(event_id)
            return self._select_batch(
                "TB_FISCAL",
                {"ID_FISCAL__in": ids},
                columns=("ID_FISCAL", "NO_FISCAL"),
                order_by=(("NO_FISCAL", "ASC"), ("ID_FISCAL", "ASC")),
            )

    def get_event_overview(self, event_id: int) -> DbRow | None:
        """Lê um evento com a equipe e o grupo dele, para a página inicial.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            DbRow | None: O de get_event com `FISCAIS` (list_team), `REGISTROS`
                (count_records), `GRUPO` (EventGroup ou None) e `EVENTOS_GRUPO`,
                as linhas de list_summaries dos outros eventos ativos do grupo.
                None se o evento não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            event = self.get_event(event_id)
            if event is None:
                return None
            group_id = event["ID_GRUPO_EVENTO"]
            siblings = [] if group_id is None else self.list_summaries()
            return {
                **event,
                "FISCAIS": self.list_team(event_id),
                "REGISTROS": self.count_records(event_id, group_id),
                "GRUPO": None if group_id is None else self.get_event_group(group_id),
                "EVENTOS_GRUPO": [
                    row
                    for row in siblings
                    if row["ID_GRUPO_EVENTO"] == group_id
                    and row["IC_ATIVO"] == 1
                    and row["ID_EVENTO"] != event_id
                ],
            }

    def count_records(
        self, event_id: int, group_id: int | None
    ) -> dict[str, dict[str, int]]:
        """Conta os registros, os tickets e as UTEs que valem num evento.

        Args:
            event_id (int): Identificador do evento.
            group_id (int | None): Grupo do evento, ou None.

        Returns:
            dict[str, dict[str, int]]: Quantidade por CO_SITUACAO em `emissions`,
                `issues` e `tickets`, sem as situações vazias; em `tagging`,
                `tests`, `devices` (soma de QT_EQUIPAMENTO) e `approved_devices`
                (só os homologados); em `utes`, os atos do evento (`event`) e, se
                houver grupo, os dele (`group`), e as faixas autorizadas por
                todos (`bands`, uma por frequência de cada estação).

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        where = {"ID_EVENTO": event_id}
        quantity = {"QUANTIDADE": ("count", None, None)}
        tables = {
            "emissions": "TB_EMISSAO_SUSPEITA",
            "issues": "TB_INCIDENTE",
            "tickets": "TB_TICKET",
        }
        with self._unit_of_work():
            tagging = self._select_aggregate(
                "TB_TESTE_ETIQUETAGEM",
                {
                    "tests": ("count", None, None),
                    "devices": ("sum", "QT_EQUIPAMENTO", None),
                    "approved_devices": (
                        "sum",
                        "QT_EQUIPAMENTO",
                        {"IC_EQUIPAMENTO_HOMOLOGADO": 1},
                    ),
                },
                where=where,
            )[0]
            owners = {"event": where}
            if group_id is not None:
                owners["group"] = {"ID_GRUPO_EVENTO": group_id}
            ute_ids = {
                owner: [
                    row["ID_UTE"]
                    for row in self._select_batch(
                        "TB_UTE", filters, columns=("ID_UTE",)
                    )
                ]
                for owner, filters in owners.items()
            }
            stations = self._select_batch(
                "TB_UTE_ESTACAO",
                {"ID_UTE__in": [ute_id for ids in ute_ids.values() for ute_id in ids]},
                columns=("ID_UTE_ESTACAO",),
            )
            bands = self._select_aggregate(
                "TB_UTE_FREQUENCIA",
                quantity,
                where={
                    "ID_UTE_ESTACAO__in": [row["ID_UTE_ESTACAO"] for row in stations]
                },
            )
            counts = {
                name: {
                    str(row["CO_SITUACAO"]): cast(int, row["QUANTIDADE"])
                    for row in self._select_aggregate(
                        table, quantity, group_by=("CO_SITUACAO",), where=where
                    )
                }
                for name, table in tables.items()
            }
        return {
            # A soma volta como Decimal, ou None sem nenhum teste.
            "tagging": {
                name: int(cast(int, value or 0)) for name, value in tagging.items()
            },
            "utes": {
                **{owner: len(ids) for owner, ids in ute_ids.items()},
                "bands": cast(int, bands[0]["QUANTIDADE"]),
            },
            **counts,
        }

    def has_labels(self, event_id: int) -> bool:
        """Indica se o evento já tem lote de etiquetas ou etiquetas afixadas.

        Args:
            event_id (int): Identificador do evento.

        Returns:
            bool: True se houver lote ligado ao evento ou etiqueta nos testes dele.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            if self._select_row(
                "TB_ETIQUETA_LOTE", {"ID_EVENTO": event_id}, columns=("ID_EVENTO",)
            ):
                return True
            labels = self._select_batch(
                "TB_ETIQUETA",
                columns={"CO_ETIQUETA": ("TB_ETIQUETA", "CO_ETIQUETA")},
                join=(
                    "TB_TESTE_ETIQUETAGEM",
                    "ID_TESTE_ETIQUETAGEM",
                    "ID_TESTE_ETIQUETAGEM",
                ),
                joined_where={"ID_EVENTO": event_id},
                limit=1,
            )
        return bool(labels)

    def insert_event(
        self,
        event: Event,
        team: Collection[int],
        batches: Sequence[LabelBatch] = (),
        linked_batch_ids: Sequence[int] = (),
    ) -> int:
        """Insere um evento, sua equipe e seus lotes de etiquetas, tudo ou nada.

        Args:
            event (Event): Evento validado, com o responsável já gravado.
            team (Collection[int]): IDs únicos dos fiscais, incluindo o
                responsável quando informado. Pode ser vazia.
            batches (Sequence[LabelBatch]): Lotes do evento, ainda sem ele.
            linked_batch_ids (Sequence[int]): Lotes do grupo que aguardavam um
                evento e passam a ser deste, sem repetição.

        Returns:
            int: Identificador do evento inserido.

        Raises:
            TaggingError: Se um lote do grupo não aguardar mais um evento.
            BatchOverlapError: Se uma faixa já for de outro lote do grupo.
            psycopg.Error: Se o PostgreSQL rejeitar a gravação ou a transação falhar.
            RuntimeError: Se o insert não devolver o identificador do evento.
        """
        with self._unit_of_work():
            event_id = self._insert_returning(Event.TABLE, event.columns(), "ID_EVENTO")
            self._insert_team(event_id, team, event.responsible_fiscal_id)
            self._save_event_labels(event_id, event, batches, linked_batch_ids, ())
        return event_id

    def update_event(
        self,
        event: Event,
        team: Collection[int],
        batches: Sequence[LabelBatch] = (),
        linked_batch_ids: Sequence[int] = (),
        unlinked_batch_ids: Sequence[int] = (),
    ) -> bool:
        """Atualiza um evento, sua equipe e seus lotes de etiquetas, tudo ou nada.

        Os vínculos que permanecem conservam seus papéis. Muda apenas a
        coordenação de quem deixa de ser ou passa a ser o responsável.

        Args:
            event (Event): Evento validado, com o `id`.
            team (Collection[int]): IDs únicos dos fiscais, incluindo o
                responsável quando informado. Pode ser vazia.
            batches (Sequence[LabelBatch]): Lotes novos do evento.
            linked_batch_ids (Sequence[int]): Lotes do grupo que aguardavam um
                evento e passam a ser deste, sem repetição.
            unlinked_batch_ids (Sequence[int]): Lotes do evento que voltam a
                aguardar no grupo, sem repetição.

        Returns:
            bool: False se o evento não existir ou tiver sido excluído.

        Raises:
            ValueError: Se o evento não trouxer `id`.
            TaggingError: Se um lote não puder ser ligado ou desligado.
            BatchOverlapError: Se uma faixa já for de outro lote.
            psycopg.Error: Se o PostgreSQL rejeitar a gravação ou a transação falhar.
        """
        if event.id is None:
            raise ValueError("A edição precisa do ID do evento.")
        event_id, responsible = event.id, event.responsible_fiscal_id
        with self._unit_of_work():
            if event.event_group_id is not None and (
                batches or linked_batch_ids or unlinked_batch_ids
            ):
                # Antes do evento, como na edição do grupo: na ordem inversa, as
                # duas gravações poderiam esperar uma pela outra.
                self._lock_group(event.event_group_id)
            # O bloqueio impede que duas edições alterem a equipe ao mesmo tempo.
            locked = self._select_batch(
                Event.TABLE,
                {**_ACTIVE, "ID_EVENTO": event_id},
                columns=("ID_FISCAL_RESPONSAVEL",),
                for_update=True,
            )
            if not locked:
                return False
            previous = locked[0]["ID_FISCAL_RESPONSAVEL"]
            current = set(self._list_team_ids(event_id))

            self._update_row(Event.TABLE, event.columns(), {"ID_EVENTO": event_id})
            if removed := sorted(current - set(team)):
                self._delete_batch(
                    "TB_EVENTO_FISCAL",
                    {"ID_EVENTO": event_id, "ID_FISCAL__in": removed},
                )
            if previous != responsible:
                self._set_coordination(event_id, previous, 0)
                self._set_coordination(event_id, responsible, 1)
            self._insert_team(event_id, set(team) - current, responsible)
            self._save_event_labels(
                event_id, event, batches, linked_batch_ids, unlinked_batch_ids
            )
        return True

    def _save_event_labels(
        self,
        event_id: int,
        event: Event,
        batches: Sequence[LabelBatch],
        linked_batch_ids: Sequence[int],
        unlinked_batch_ids: Sequence[int],
    ) -> None:
        """Desliga, liga e cadastra os lotes do evento, na transação de quem chama.

        Args:
            event_id (int): Evento já gravado.
            event (Event): Os dados dele, com o grupo.
            batches (Sequence[LabelBatch]): Lotes novos do evento.
            linked_batch_ids (Sequence[int]): Lotes do grupo que passam a ser dele.
            unlinked_batch_ids (Sequence[int]): Lotes dele que voltam ao grupo.

        Returns:
            None.

        Raises:
            TaggingError: Se um lote não puder ser ligado ou desligado.
            BatchOverlapError: Se uma faixa já for de outro lote.
            psycopg.Error: Se a gravação falhar.
        """
        # Os lotes só se ligam e desligam num grupo, já validado.
        group_id = cast(int, event.event_group_id)
        if unlinked_batch_ids and not self._unlink_batches(
            unlinked_batch_ids, group_id, event_id
        ):
            raise TaggingError(
                "Uma das etiquetas desmarcadas não é mais deste evento. Confira a "
                "lista."
            )
        if linked_batch_ids and not self._link_batches(
            linked_batch_ids, group_id, event_id
        ):
            raise TaggingError(
                "Uma das etiquetas do grupo escolhidas já é de outro evento ou "
                "não existe mais. Confira a lista."
            )
        self._add_label_batches(
            [replace(batch, event_id=event_id) for batch in batches]
        )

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

    def fetch_access(self, fiscal_id: int) -> tuple[set[str], list[DbRow], list[DbRow]]:
        """Lê os papéis e os eventos do fiscal em uma única conexão.

        Args:
            fiscal_id (int): Identificador do fiscal autenticado.

        Returns:
            tuple[set[str], list[DbRow], list[DbRow]]: Papéis ativos, eventos
                em que o fiscal integra a equipe e todos os eventos ativos,
                que qualquer um consulta.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        # Sem a transação, cada leitura abriria e fecharia sua própria conexão.
        with self._unit_of_work():
            roles = self._list_active_roles(fiscal_id)
            linked = self._list_fiscal_events(fiscal_id)
            events = self._list_events()
        return roles, linked, events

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
