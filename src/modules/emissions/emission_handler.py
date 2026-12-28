"""Consulta e grava emissões suspeitas e suas tabelas anexas."""

from typing import cast

from src.infra.db_handler import DbRow
from src.modules.common.frequency_handler import FrequencyHandler
from src.modules.common.models import (
    EmittedFrequency,
    Ticket,
    TicketEmission,
    TicketFiscal,
)
from src.modules.common.municipality_handler import MunicipalityHandler
from src.modules.common.responsible_handler import ResponsibleHandler
from src.modules.common.ticket_opening_handler import TicketOpeningHandler
from src.modules.emissions.models import Emission, EmissionAttachment, EmissionFiscal

# Tabelas filhas substituídas na edição e apagadas antes da emissão. Os anexos
# ficam fora: a edição apaga só os marcados, não substitui a lista.
_CHILD_TABLES = (EmittedFrequency.TABLE, EmissionFiscal.TABLE)
_ATTACHMENT_COLUMNS = (
    "ID_EMISSAO_SUSPEITA_ANEXO",
    "NO_ARQUIVO",
    "DE_TIPO_CONTEUDO",
    "QT_TAMANHO_BYTES",
    "TX_REFERENCIA_ARQUIVO",
    "DH_CRIACAO",
)
_LIST_COLUMNS = (
    "ID_EMISSAO_SUSPEITA",
    "DH_EMISSAO",
    "CO_MUNICIPIO_IBGE",
    "DE_LOCAL_REGIAO",
    "ID_ENTIDADE",
    "CO_IDENTIFICACAO",
    "IC_INTERFERENTE",
    "CO_SITUACAO",
    "DH_CRIACAO",
)


class EmissionHandler(
    ResponsibleHandler, FrequencyHandler, MunicipalityHandler, TicketOpeningHandler
):
    """Lê e grava emissões suspeitas e as listas próprias do formulário.

    Herda os handlers da entidade, do responsável, da frequência emitida, do
    município e da abertura de tickets: a emissão, a entidade nova, os
    responsáveis, as frequências e o ticket são gravados na mesma conexão e
    transação.

    Args:
        None.

    Returns:
        EmissionHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Listas do formulário ---

    def list_identifications(self) -> list[DbRow]:
        """Lista as identificações possíveis de uma emissão.

        Args:
            None.

        Returns:
            list[DbRow]: `CO_IDENTIFICACAO` e `DE_IDENTIFICACAO` em ordem de
                descrição.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_EMISSAO_SUSPEITA_IDENTIFICACAO",
            columns=("CO_IDENTIFICACAO", "DE_IDENTIFICACAO"),
            order_by=(("DE_IDENTIFICACAO", "ASC"),),
        )

    def list_statuses(self) -> list[DbRow]:
        """Lista as situações de uma emissão (Pendente, Relatada).

        TB_SITUACAO é a mesma dos incidentes.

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

    # --- CRUD da emissão ---

    def list_emissions(self, event_id: int) -> list[DbRow]:
        """Lista as emissões de um evento, da mais recente à mais antiga.

        Args:
            event_id (int): Evento.

        Returns:
            list[DbRow]: Colunas principais de TB_EMISSAO_SUSPEITA e
                `NO_ENTIDADE`, None na emissão sem entidade.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            emissions = self._select_batch(
                Emission.TABLE,
                {"ID_EVENTO": event_id},
                columns=_LIST_COLUMNS,
                order_by=(("DH_EMISSAO", "DESC"), ("ID_EMISSAO_SUSPEITA", "DESC")),
            )
            # Duas leituras em vez de JOIN: o JOIN do DbHandler é INNER e
            # deixaria de fora as emissões sem entidade.
            entity_ids = {row["ID_ENTIDADE"] for row in emissions} - {None}
            entities = self._select_batch(
                "TB_ENTIDADE",
                {"ID_ENTIDADE__in": list(entity_ids)},
                columns=("ID_ENTIDADE", "NO_ENTIDADE"),
            )
        names = {row["ID_ENTIDADE"]: row["NO_ENTIDADE"] for row in entities}
        return [
            {**row, "NO_ENTIDADE": names.get(row["ID_ENTIDADE"])} for row in emissions
        ]

    def get_emission(self, emission_id: int) -> DbRow | None:
        """Lê uma emissão com a entidade e as tabelas anexas.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.

        Returns:
            DbRow | None: Colunas da emissão, `ENTIDADE` (linha da entidade, ou
                None), `RESPONSAVEIS` (da entidade no evento; vazia sem
                entidade), `FREQUENCIAS` (`VR_FREQUENCIA_MHZ`, `VR_BW_KHZ` e
                `ID_TIPO_APLICACAO`), `FISCAIS` (IDs) e `ANEXOS` (linhas de
                TB_EMISSAO_SUSPEITA_ANEXO). None se não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            emission = self._select_row(
                Emission.TABLE, {"ID_EMISSAO_SUSPEITA": emission_id}
            )
            if emission is None:
                return None
            where = {"ID_EMISSAO_SUSPEITA": emission_id}
            frequencies = self._select_batch(
                EmittedFrequency.TABLE,
                where,
                columns=("VR_FREQUENCIA_MHZ", "VR_BW_KHZ", "ID_TIPO_APLICACAO"),
                order_by=(("VR_FREQUENCIA_MHZ", "ASC"),),
            )
            fiscais = self._select_batch(
                EmissionFiscal.TABLE,
                where,
                columns=("ID_FISCAL",),
                order_by=(("ID_FISCAL", "ASC"),),
            )
            entity_id = cast(int | None, emission["ID_ENTIDADE"])
            entity = None if entity_id is None else self.get_entity(entity_id)
            responsibles = (
                []
                if entity_id is None
                else self.list_responsibles(cast(int, emission["ID_EVENTO"]), entity_id)
            )
            return {
                **emission,
                "ENTIDADE": entity,
                "RESPONSAVEIS": responsibles,
                "FREQUENCIAS": frequencies,
                "FISCAIS": [row["ID_FISCAL"] for row in fiscais],
                "ANEXOS": self.list_attachments(emission_id),
            }

    def list_attachments(self, emission_id: int) -> list[DbRow]:
        """Lista os anexos de uma emissão, do mais antigo ao mais recente.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.

        Returns:
            list[DbRow]: ID, nome, tipo, tamanho, referência e DH_CRIACAO.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            EmissionAttachment.TABLE,
            {"ID_EMISSAO_SUSPEITA": emission_id},
            columns=_ATTACHMENT_COLUMNS,
            order_by=(("DH_CRIACAO", "ASC"), ("ID_EMISSAO_SUSPEITA_ANEXO", "ASC")),
        )

    def get_attachment(self, emission_id: int, attachment_id: int) -> DbRow | None:
        """Lê um anexo com o evento da emissão, para conferir o acesso.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA do endereço.
            attachment_id (int): ID_EMISSAO_SUSPEITA_ANEXO.

        Returns:
            DbRow | None: Colunas do anexo e `ID_EVENTO`; None se o anexo não
                existir ou for de outra emissão.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        table = EmissionAttachment.TABLE
        columns = {name: (table, name) for name in _ATTACHMENT_COLUMNS}
        columns["ID_EVENTO"] = (Emission.TABLE, "ID_EVENTO")
        rows = self._select_batch(
            table,
            {
                "ID_EMISSAO_SUSPEITA_ANEXO": attachment_id,
                "ID_EMISSAO_SUSPEITA": emission_id,
            },
            columns=columns,
            join=(Emission.TABLE, "ID_EMISSAO_SUSPEITA", "ID_EMISSAO_SUSPEITA"),
            limit=1,
        )
        return rows[0] if rows else None

    def insert_emission(
        self, emission: Emission, author_id: int
    ) -> tuple[int, int | None]:
        """Grava a emissão com as tabelas filhas e abre o ticket que a trata.

        Os fiscais da emissão são os designados no ticket. Tudo ocorre em uma
        única transação: uma falha não deixa nada gravado.

        Args:
            emission (Emission): Emissão validada.
            author_id (int): Fiscal que cadastra, autor da abertura do ticket.

        Returns:
            tuple[int, int | None]: ID_EMISSAO_SUSPEITA gravado e ID_ENTIDADE
                usada, que pode ter sido criada agora; None sem entidade.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se um insert não devolver o identificador.
        """
        with self._unit_of_work():
            entity_id = self._save_entity_and_responsibles(emission)
            columns = emission.columns(entity_id)
            columns["ID_EVENTO"] = emission.event_id
            if emission.created_at is not None:
                columns["DH_CRIACAO"] = emission.created_at
            row = self._insert_row(
                Emission.TABLE, columns, returning=("ID_EMISSAO_SUSPEITA",)
            )
            if row is None:
                raise RuntimeError(
                    "A inserção da emissão não retornou seu identificador."
                )
            emission_id = cast(int, row["ID_EMISSAO_SUSPEITA"])
            self._insert_children(emission_id, emission)
            self.open_ticket(
                Ticket(
                    emission.event_id,
                    fiscais=tuple(TicketFiscal(i.fiscal_id) for i in emission.fiscais),
                    emissions=(TicketEmission(emission_id),),
                ),
                author_id,
                automatic=True,
            )
        return emission_id, entity_id

    def update_emission(
        self, emission: Emission, removed_attachment_ids: tuple[int, ...] = ()
    ) -> bool:
        """Atualiza a emissão e substitui o conteúdo das tabelas filhas.

        O evento e o DH_CRIACAO originais são mantidos. Responsáveis novos são
        vinculados; os vínculos existentes ficam, porque valem para os outros
        registros da entidade no evento. Os anexos gravados ficam, menos os
        marcados; os novos se somam.

        Args:
            emission (Emission): Novos dados validados, com o `id` da emissão.
            removed_attachment_ids (tuple[int, ...]): Anexos gravados a apagar.

        Returns:
            bool: False se a emissão não existir mais.

        Raises:
            ValueError: Se a emissão não trouxer `id`.
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
        """
        if emission.id is None:
            raise ValueError("A edição precisa do ID da emissão.")
        where = {"ID_EMISSAO_SUSPEITA": emission.id}
        with self._unit_of_work():
            entity_id = self._save_entity_and_responsibles(emission)
            if not self._update_row(Emission.TABLE, emission.columns(entity_id), where):
                return False
            for table in _CHILD_TABLES:
                self._delete_batch(table, where)
            if removed_attachment_ids:
                self._delete_batch(
                    EmissionAttachment.TABLE,
                    {
                        **where,
                        "ID_EMISSAO_SUSPEITA_ANEXO__in": list(removed_attachment_ids),
                    },
                )
            self._insert_children(emission.id, emission)
        return True

    def delete_emission(self, emission_id: int) -> bool:
        """Exclui a emissão e as tabelas anexas.

        A entidade, os responsáveis e seus vínculos com o evento ficam:
        pertencem à entidade no evento, não à emissão. Os arquivos dos anexos
        são apagados por quem chama, depois da exclusão. O ticket aberto com a
        emissão sai junto enquanto ninguém o tratou; ligada a qualquer outro
        (TB_TICKET_EMISSAO_SUSPEITA), a emissão não é excluída: o banco recusa.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.

        Returns:
            bool: False se a emissão não existir.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a exclusão, como na emissão
                ligada a um ticket.
        """
        where = {"ID_EMISSAO_SUSPEITA": emission_id}
        with self._unit_of_work():
            self.delete_untouched_tickets(emission_id)
            for table in (*_CHILD_TABLES, EmissionAttachment.TABLE):
                self._delete_batch(table, where)
            return bool(self._delete_row(Emission.TABLE, where))

    # --- Auxiliares de gravação ---

    def _save_entity_and_responsibles(self, emission: Emission) -> int | None:
        """Grava a entidade da emissão, se houver, e vincula os responsáveis.

        Args:
            emission (Emission): Emissão validada.

        Returns:
            int | None: ID_ENTIDADE usada; None na emissão sem entidade.
        """
        if emission.entity is None:
            return None
        entity_id = self.save_entity(emission.entity)
        self.link_responsibles(emission.event_id, entity_id, emission.responsibles)
        return entity_id

    def _insert_children(self, emission_id: int, emission: Emission) -> None:
        """Grava frequências, fiscais e anexos novos da emissão.

        Args:
            emission_id (int): ID_EMISSAO_SUSPEITA.
            emission (Emission): Emissão validada.

        Returns:
            None.
        """
        self.insert_frequencies(
            emission.frequencies, emission.event_id, emission_id=emission_id
        )
        self._insert_batch(
            EmissionFiscal.TABLE,
            [item.columns(emission_id) for item in emission.fiscais],
        )
        self._insert_batch(
            EmissionAttachment.TABLE,
            [item.columns(emission_id) for item in emission.attachments],
        )
