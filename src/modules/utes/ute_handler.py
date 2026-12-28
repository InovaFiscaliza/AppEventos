"""Lê, grava e exclui UTEs com as estações e as frequências autorizadas."""

from collections.abc import Collection
from typing import cast

from src.infra.db_handler import DbRow
from src.modules.common.entity_handler import EntityHandler
from src.modules.common.municipality_handler import MunicipalityHandler
from src.modules.utes.models import Ute, UteFrequency, UteStation


class UteHandler(EntityHandler, MunicipalityHandler):
    """Lê as UTEs que valem num evento e grava as novas.

    Herda os handlers da entidade e do município: a entidade nova e a UTE são
    gravadas na mesma transação.

    Args:
        None.

    Returns:
        UteHandler: Handler configurado para abrir a sessão sob demanda.
    """

    # --- Leitura ---

    def list_utes(self, event_id: int) -> list[DbRow]:
        """Lista as UTEs do evento e as do grupo a que ele pertence.

        Args:
            event_id (int): Evento de trabalho.

        Returns:
            list[DbRow]: Colunas de TB_UTE, `NO_ENTIDADE`, `CO_DOCUMENTO` (da
                entidade) e `ESTACOES`: colunas de TB_UTE_ESTACAO, `MUNICIPIO`
                (como "Niterói/RJ", ou None) e `FREQUENCIAS`
                (`VR_FREQUENCIA_MHZ` e `VR_BW_KHZ`). Em ordem de início.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        order = (("DT_INICIO", "ASC"), ("ID_UTE", "ASC"))
        with self._unit_of_work():
            event = self._select_row(
                "TB_EVENTO", {"ID_EVENTO": event_id}, columns=("ID_GRUPO_EVENTO",)
            )
            if event is None:
                return []
            utes = self._select_batch(
                Ute.TABLE, {"ID_EVENTO": event_id}, order_by=order
            )
            if event["ID_GRUPO_EVENTO"] is not None:
                utes += self._select_batch(
                    Ute.TABLE,
                    {"ID_GRUPO_EVENTO": event["ID_GRUPO_EVENTO"]},
                    order_by=order,
                )
            stations = self._list_stations([row["ID_UTE"] for row in utes])
            entities = {
                row["ID_ENTIDADE"]: row
                for row in self._select_batch(
                    "TB_ENTIDADE",
                    {"ID_ENTIDADE__in": list({row["ID_ENTIDADE"] for row in utes})},
                    columns=("ID_ENTIDADE", "NO_ENTIDADE", "CO_DOCUMENTO"),
                )
            }
        rows = [
            {
                **row,
                "NO_ENTIDADE": entities[row["ID_ENTIDADE"]]["NO_ENTIDADE"],
                "CO_DOCUMENTO": entities[row["ID_ENTIDADE"]]["CO_DOCUMENTO"],
                "ESTACOES": stations.get(row["ID_UTE"], []),
            }
            for row in utes
        ]
        return sorted(rows, key=lambda row: (row["DT_INICIO"], row["ID_UTE"]))

    def _list_stations(self, ute_ids: list[object]) -> dict[object, list[DbRow]]:
        """Lê as estações de várias UTEs, com o município e as frequências.

        Args:
            ute_ids (list[object]): IDs das UTEs.

        Returns:
            dict[object, list[DbRow]]: Estações por ID_UTE, em ordem de número.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        stations = self._select_batch(
            UteStation.TABLE,
            {"ID_UTE__in": ute_ids},
            order_by=(("NU_ESTACAO", "ASC"),),
        )
        frequencies: dict[object, list[DbRow]] = {}
        for row in self._select_batch(
            UteFrequency.TABLE,
            {"ID_UTE_ESTACAO__in": [row["ID_UTE_ESTACAO"] for row in stations]},
            order_by=(("VR_FREQUENCIA_MHZ", "ASC"), ("VR_BW_KHZ", "ASC")),
        ):
            frequencies.setdefault(row["ID_UTE_ESTACAO"], []).append(row)
        codes = {row["CO_MUNICIPIO_IBGE"] for row in stations} - {None}
        municipalities = {
            row["CO_MUNICIPIO_IBGE"]: f"{row['NO_MUNICIPIO']}/{row['SG_UF']}"
            for row in self._select_batch(
                "TB_MUNICIPIO", {"CO_MUNICIPIO_IBGE__in": list(codes)}
            )
        }
        grouped: dict[object, list[DbRow]] = {}
        for row in stations:
            grouped.setdefault(row["ID_UTE"], []).append(
                {
                    **row,
                    "MUNICIPIO": municipalities.get(row["CO_MUNICIPIO_IBGE"]),
                    "FREQUENCIAS": frequencies.get(row["ID_UTE_ESTACAO"], []),
                }
            )
        return grouped

    def list_ute_records(self, ute_id: int) -> tuple[list[DbRow], list[DbRow]]:
        """Lista os registros que indicam uma UTE, de qualquer evento.

        Args:
            ute_id (int): ID_UTE.

        Returns:
            tuple[list[DbRow], list[DbRow]]: Testes (`ID_TESTE_ETIQUETAGEM`) e
                emissões suspeitas (`ID_EMISSAO_SUSPEITA`), com `ID_EVENTO`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            tests, emissions = (
                self._select_batch(
                    table,
                    {"ID_UTE": ute_id},
                    columns=(key, "ID_EVENTO"),
                    order_by=((key, "ASC"),),
                )
                for table, key in (
                    ("TB_TESTE_ETIQUETAGEM", "ID_TESTE_ETIQUETAGEM"),
                    ("TB_EMISSAO_SUSPEITA", "ID_EMISSAO_SUSPEITA"),
                )
            )
        return tests, emissions

    def list_state_municipalities(self, states: Collection[str]) -> list[DbRow]:
        """Lista os municípios de algumas UFs, para reconhecer os do ato.

        Args:
            states (Collection[str]): Siglas das UFs.

        Returns:
            list[DbRow]: `CO_MUNICIPIO_IBGE`, `NO_MUNICIPIO` e `SG_UF`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return self._select_batch(
            "TB_MUNICIPIO",
            {"SG_UF__in": sorted(states)},
            columns=("CO_MUNICIPIO_IBGE", "NO_MUNICIPIO", "SG_UF"),
        )

    # --- Gravação ---

    def insert_ute(self, ute: Ute, author_id: int) -> int:
        """Grava a UTE com a entidade nova, as estações e as frequências.

        Tudo ocorre em uma única transação: uma falha não deixa nada gravado.

        Args:
            ute (Ute): UTE validada.
            author_id (int): Fiscal que conferiu e aprovou os dados.

        Returns:
            int: ID_UTE gravado.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se um insert não devolver o identificador.
        """
        with self._unit_of_work():
            entity_id = self.save_entity(ute.entity)
            ute_id = self._insert_returning(
                Ute.TABLE,
                {**ute.columns(entity_id), "ID_FISCAL": author_id},
                "ID_UTE",
            )
            self._insert_stations(ute_id, ute)
        return ute_id

    def update_ute(self, ute_id: int, ute: Ute) -> bool:
        """Atualiza a UTE e substitui as estações e as frequências dela.

        O fiscal que a cadastrou e o DH_CRIACAO originais são mantidos.

        Args:
            ute_id (int): ID_UTE.
            ute (Ute): Novos dados validados.

        Returns:
            bool: False se a UTE não existir mais.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se um insert não devolver o identificador.
        """
        with self._unit_of_work():
            columns = ute.columns(self.save_entity(ute.entity))
            if not self._update_row(Ute.TABLE, columns, {"ID_UTE": ute_id}):
                return False
            self._delete_stations(ute_id)
            self._insert_stations(ute_id, ute)
        return True

    def delete_ute(self, ute_id: int) -> bool:
        """Exclui uma UTE com as estações e as frequências dela.

        A entidade permanece: pode estar em outros registros.

        Args:
            ute_id (int): ID_UTE.

        Returns:
            bool: False se a UTE não existir mais.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a exclusão, como na UTE
                indicada num teste ou numa emissão suspeita.
        """
        with self._unit_of_work():
            self._delete_stations(ute_id)
            return self._delete_batch(Ute.TABLE, {"ID_UTE": ute_id}) > 0

    # --- Auxiliares de gravação ---

    def _insert_stations(self, ute_id: int, ute: Ute) -> None:
        """Grava as estações e as frequências de uma UTE, na transação de quem chama.

        Args:
            ute_id (int): ID_UTE.
            ute (Ute): UTE validada.

        Returns:
            None.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se um insert não devolver o identificador.
        """
        frequencies: list[dict[str, object]] = []
        for station in ute.stations:
            station_id = self._insert_returning(
                UteStation.TABLE, station.columns(ute_id), "ID_UTE_ESTACAO"
            )
            frequencies += [item.columns(station_id) for item in station.frequencies]
        self._insert_batch(UteFrequency.TABLE, frequencies)

    def _delete_stations(self, ute_id: int) -> None:
        """Apaga as estações e as frequências de uma UTE, na transação de quem chama.

        Args:
            ute_id (int): ID_UTE.

        Returns:
            None.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a exclusão.
        """
        where = {"ID_UTE": ute_id}
        stations = self._select_batch(
            UteStation.TABLE, where, columns=("ID_UTE_ESTACAO",)
        )
        self._delete_batch(
            UteFrequency.TABLE,
            {"ID_UTE_ESTACAO__in": [row["ID_UTE_ESTACAO"] for row in stations]},
        )
        self._delete_batch(UteStation.TABLE, where)

    def _insert_returning(
        self, table: str, columns: dict[str, object], key: str
    ) -> int:
        """Insere uma linha e devolve a chave gerada.

        Args:
            table (str): Tabela.
            columns (dict[str, object]): Colunas e valores.
            key (str): Coluna da chave.

        Returns:
            int: Chave da linha.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação.
            RuntimeError: Se o insert não devolver a chave.
        """
        row = self._insert_row(table, columns, returning=(key,))
        if row is None:
            raise RuntimeError(f"A inserção em {table} não retornou {key}.")
        return cast(int, row[key])
