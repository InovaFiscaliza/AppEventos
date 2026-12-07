"""Base de acesso ao PostgreSQL para os handlers de domínio do AppEventos.

Concentra em uma única classe a posse da conexão, o controle de transações, a
composição segura de SQL e o CRUD parametrizado. Os handlers concretos informam
tabelas e operações do domínio; nenhuma outra camada monta SQL.
"""

import logging
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from typing import LiteralString, cast

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus
from psycopg.rows import RowMaker, dict_row

logger = logging.getLogger(__name__)

DbRow = dict[str, object]
DEFAULT_BATCH_SIZE = 1000
_AGGREGATE_FUNCTIONS: dict[str, LiteralString] = {
    "count": "COUNT",
    "sum": "SUM",
    "min": "MIN",
    "max": "MAX",
}


class DbHandler:
    """Dá aos handlers de domínio acesso parametrizado ao PostgreSQL.

    A base cuida da sessão, das fronteiras de transação e do CRUD com valores
    vinculados. As subclasses expõem métodos com nomes de operações do domínio e
    informam os filtros que identificam cada registro. Chaves e restrições ficam no
    esquema SQL; regras de negócio ficam nos handlers concretos.

    Cada instância tem uma única sessão sequencial em um processo. A conexão é
    aberta sob demanda e pode ser mantida entre operações. Comandos avulsos usam
    autocommit; gravações relacionadas usam uma transação do chamador. Lotes
    executam todas as partes em uma transação, inclusive o UPSERT de uma linha. SQL
    que falhou e commits incertos nunca são repetidos.

    Os métodos públicos controlam a sessão e as transações; o CRUD protegido serve
    às subclasses; montagem de SQL e cursores são detalhes internos. As falhas vão
    para o logger do módulo, sem SQL, valores ou dados de conexão.

    Attributes:
        schema (str): Esquema explícito, com maiúsculas exatas, das tabelas.
        reuse_connection (bool): Mantém a sessão ociosa entre operações.
        db_connection (psycopg.Connection[DbRow] | None): Sessão própria, None até a
            primeira conexão. Não a substitua nem controle suas transações por fora.
        _conninfo (str): Parâmetros de conexão; nunca registrados no log.
        _transaction_active (bool): Indica que a transação pertence ao chamador;
            continua True após uma falha até a limpeza explícita.
    """

    # --- Sessão e transações ---

    def __init__(
        self,
        schema: str,
        *,
        conninfo: str,
        reuse_connection: bool = True,
    ) -> None:
        """Configura o handler para um esquema, sem conectar ao PostgreSQL.

        O banco vem do conninfo e o esquema qualifica as tabelas. Os parâmetros são
        validados aqui; a conexão e as permissões só são conferidas em connect ou na
        primeira operação.

        Args:
            schema (str): Nome do esquema, com maiúsculas exatas.
            conninfo (str): Parâmetros libpq com dbname explícito. Nunca são
                registrados no log nem gravados em arquivo.
            reuse_connection (bool): Mantém a sessão ociosa entre operações.

        Returns:
            None.

        Raises:
            TypeError: Se schema ou conninfo não forem textos.
            ValueError: Se o esquema ou os parâmetros forem inválidos ou faltar o
                dbname. A mensagem não expõe os parâmetros.
        """
        if not isinstance(schema, str) or not isinstance(conninfo, str):
            raise TypeError("O esquema e o conninfo devem ser textos.")
        if not schema:
            raise ValueError("Informe o nome do esquema.")
        try:
            settings = conninfo_to_dict(conninfo)
        except psycopg.Error:
            raise ValueError("Parâmetros de conexão ao PostgreSQL inválidos.") from None
        if not settings.get("dbname"):
            raise ValueError("Informe o dbname do PostgreSQL.")
        self.schema = schema
        self.reuse_connection = reuse_connection
        self._conninfo = conninfo
        self.db_connection: psycopg.Connection[DbRow] | None = None
        self._transaction_active = False

    @property
    def in_transaction(self) -> bool:
        """Indica se a conclusão da transação cabe ao chamador.

        Reflete a posse pelo handler, não o estado no servidor: vale True antes do
        primeiro comando e continua True após uma falha, até que o chamador a resolva.

        Args:
            None.

        Returns:
            bool: True de begin_transaction até commit, rollback ou close, inclusive
                em transações que falharam e ainda precisam de limpeza.
        """
        return self._transaction_active

    def connect(self) -> psycopg.Connection[DbRow]:
        """Abre a sessão própria ou reaproveita a existente.

        Pode ser chamado na inicialização; as operações também conectam sob demanda.
        Sessões novas devolvem linhas como dicionários e usam autocommit até
        begin_transaction. O reaproveitamento confere só os indicadores locais
        (closed/broken), sem consulta ao banco. Uma sessão perdida exige close
        explícito, pois reconectar aqui descartaria bloqueios ou a transação.

        Args:
            None.

        Returns:
            psycopg.Connection[DbRow]: Sessão nova ou aberta, ainda do handler. Não a
                feche, não execute SQL nela nem mude sua transação diretamente.

        Raises:
            psycopg.Error: Se a conexão falhar ou a sessão tiver sido perdida.
        """
        if self.db_connection is not None:
            if self.db_connection.closed or self.db_connection.broken:
                raise psycopg.OperationalError(
                    "Sessão com o banco perdida; é preciso chamar close."
                )
            return self.db_connection
        try:
            connection = psycopg.Connection[DbRow].connect(
                self._conninfo,
                autocommit=True,
                row_factory=dict_row,
            )
        except psycopg.Error as error:
            self._log_error("connect", error)
            raise
        self.db_connection = connection
        return connection

    def close(self) -> None:
        """Libera a sessão e descarta o que não foi confirmado.

        Fechar uma transação aberta abandona suas gravações pendentes. O estado local é
        limpo mesmo se o fechamento falhar. Chamar antes de conectar, ou mais de uma
        vez, não tem efeito.

        Args:
            None.

        Returns:
            None.

        Raises:
            psycopg.Error: Se a liberação da sessão falhar.
        """
        try:
            if self.db_connection is not None:
                self.db_connection.close()
        finally:
            self.db_connection = None
            self._transaction_active = False

    def begin_transaction(self) -> None:
        """Reserva a sessão para um grupo de gravações concluído pelo chamador.

        Desliga o autocommit e mantém a conexão aberta mesmo sem reaproveitamento. O
        driver envia o BEGIN com o primeiro comando. Transações aninhadas ou abertas
        por fora são recusadas.

        Args:
            None.

        Returns:
            None.

        Raises:
            RuntimeError: Se já houver transação própria ou a sessão estiver ocupada.
            psycopg.Error: Se abrir ou configurar a conexão falhar.
        """
        if self.in_transaction:
            raise RuntimeError("Transações explícitas aninhadas não são suportadas.")
        connection = self.connect()
        if connection.info.transaction_status != TransactionStatus.IDLE:
            raise RuntimeError(
                "A sessão já tem uma transação aberta por fora do handler."
            )
        connection.autocommit = False
        self._transaction_active = True

    def commit(self) -> None:
        """Confirma a transação do chamador e devolve a sessão ao uso avulso.

        Uma transação abortada é recusada, em vez de ter o rollback tratado como
        commit. Após o sucesso, religa o autocommit e fecha a sessão quando não há
        reaproveitamento. Na falha, o estado é mantido e o erro propagado: uma resposta
        perdida não indica se o PostgreSQL confirmou.

        Args:
            None.

        Returns:
            None.

        Raises:
            RuntimeError: Se não houver transação própria ou ela estiver abortada,
                caso em que é preciso fazer rollback.
            psycopg.Error: Se a sessão tiver sido perdida ou o commit falhar. O
                chamador resolve o commit incerto antes de repetir gravações.
        """
        if not self.in_transaction:
            raise RuntimeError("Não há transação explícita para confirmar.")
        connection = self.connect()
        if connection.info.transaction_status == TransactionStatus.INERROR:
            raise RuntimeError("Uma transação abortada exige rollback.")
        try:
            connection.commit()
        except psycopg.Error as error:
            self._log_error("commit", error)
            raise
        connection.autocommit = True
        self._transaction_active = False
        if not self.reuse_connection:
            self.close()

    def rollback(self) -> None:
        """Descarta as gravações pendentes do chamador.

        Use após uma falha ou quando toda a unidade de trabalho deve ser abandonada. O
        sucesso religa o autocommit e aplica a regra de reaproveitamento. Não reabre
        uma conexão perdida nem esclarece um commit anterior incerto.

        Args:
            None.

        Returns:
            None.

        Raises:
            RuntimeError: Se não houver transação própria.
            psycopg.Error: Se o rollback falhar ou a sessão tiver sido perdida.
        """
        if not self.in_transaction:
            raise RuntimeError("Não há transação explícita para desfazer.")
        connection = self.connect()
        connection.rollback()
        connection.autocommit = True
        self._transaction_active = False
        if not self.reuse_connection:
            self.close()

    @contextmanager
    def _unit_of_work(self) -> Generator[None]:
        """Torna atômicas as gravações compostas sem concluir a transação do chamador.

        Abre uma transação só quando não há outra; nesse caso, confirma ao final ou
        desfaz se o bloco falhar. Dentro de uma transação do chamador, apenas participa
        dela. Falhas no commit são propagadas, sem repetição nem rollback automático.

        Args:
            None.

        Returns:
            Generator[None]: Contexto do bloco atômico.

        Raises:
            Exception: A falha original do bloco ou da conclusão.
        """
        owns_transaction = not self.in_transaction
        if owns_transaction:
            self.begin_transaction()
        try:
            yield
        except Exception:
            if owns_transaction:
                try:
                    self.rollback()
                except psycopg.Error as error:
                    self._log_error("rollback", error)
            raise
        else:
            if owns_transaction:
                self.commit()

    @contextmanager
    def _savepoint(self) -> Generator[None]:
        """Isola gravações opcionais para que sua falha não invalide a transação.

        Dentro de uma transação do chamador, o bloco roda sob um savepoint e participa
        do commit dele. Sem transação, _unit_of_work abre uma curta. A falha desfaz só
        o bloco e é propagada.

        Args:
            None.

        Returns:
            Generator[None]: Contexto do bloco isolado.

        Raises:
            Exception: Qualquer falha levantada dentro do bloco.
        """
        with self._unit_of_work():
            with self._cursor("savepoint") as cursor:
                if cursor.connection.info.transaction_status == TransactionStatus.IDLE:
                    # Inicia a transação no servidor para que transaction() crie
                    # um savepoint, em vez de confirmar ao sair.
                    cursor.execute(sql.SQL("SELECT 1"))
            with self.connect().transaction():
                yield

    def _setting_read(self, name: str) -> str:
        """Lê um parâmetro de execução do PostgreSQL na sessão atual.

        Args:
            name (str): Nome do parâmetro, vinculado como valor.

        Returns:
            str: Valor atual, em texto.

        Raises:
            psycopg.Error: Se o parâmetro não existir ou a leitura falhar.
        """
        rows = self._select_raw(sql.SQL("SELECT current_setting(%s) AS value"), (name,))
        return cast(str, rows[0]["value"])

    def _setting_write(self, name: str, value: str, *, local: bool = False) -> None:
        """Altera um parâmetro de execução para a sessão ou a transação.

        Args:
            name (str): Nome do parâmetro, vinculado como valor.
            value (str): Novo valor, em texto.
            local (bool): Limita a mudança à transação atual.

        Returns:
            None.

        Raises:
            psycopg.Error: Se o parâmetro ou o valor for recusado.
        """
        self._select_raw(sql.SQL("SELECT set_config(%s, %s, %s)"), (name, value, local))

    @contextmanager
    def _local_setting(self, name: str, value: str) -> Generator[None]:
        """Aplica um parâmetro local a um bloco e restaura o anterior ao final.

        Um parâmetro local dura até o fim da transação; por isso, quem compartilha a
        transação externa recebe de volta o valor anterior após o bloco. Se o bloco
        falhar, a transação aborta e o rollback já descarta o valor, sem restauração.

        Args:
            name (str): Nome do parâmetro.
            value (str): Valor usado dentro do bloco.

        Returns:
            Generator[None]: Contexto do bloco.

        Raises:
            RuntimeError: Se não houver transação explícita.
            psycopg.Error: Se ler ou alterar o parâmetro falhar.
        """
        if not self.in_transaction:
            raise RuntimeError("Parâmetros locais exigem uma transação explícita.")
        previous = self._setting_read(name)
        self._setting_write(name, value, local=True)
        yield
        self._setting_write(name, previous, local=True)

    @staticmethod
    def _advisory_key(name: str) -> int:
        """Calcula a chave de 64 bits do advisory lock de um nome estável.

        Args:
            name (str): Identidade do bloqueio.

        Returns:
            int: Primeiros oito bytes do SHA-256, como inteiro com sinal big-endian.
        """
        return int.from_bytes(sha256(name.encode()).digest()[:8], "big", signed=True)

    def _advisory_lock_try(self, name: str) -> bool:
        """Tenta obter um advisory lock de sessão sem esperar.

        Args:
            name (str): Identidade compartilhada pelas sessões concorrentes.

        Returns:
            bool: True se esta sessão obteve o bloqueio.

        Raises:
            psycopg.Error: Se a chamada falhar.
        """
        rows = self._select_raw(
            sql.SQL("SELECT pg_try_advisory_lock(%s) AS acquired"),
            (self._advisory_key(name),),
        )
        return bool(rows[0]["acquired"])

    def _advisory_unlock(self, name: str) -> bool:
        """Libera um advisory lock de sessão desta sessão.

        Args:
            name (str): Identidade usada ao obter o bloqueio.

        Returns:
            bool: False se esta sessão não tinha o bloqueio.

        Raises:
            psycopg.Error: Se a chamada falhar.
        """
        rows = self._select_raw(
            sql.SQL("SELECT pg_advisory_unlock(%s) AS released"),
            (self._advisory_key(name),),
        )
        return bool(rows[0]["released"])

    # --- Operações de persistência para os handlers ---

    def _select_row(
        self,
        table: str,
        where: Mapping[str, object],
        *,
        columns: Sequence[str] | None = None,
    ) -> DbRow | None:
        """Lê um registro pelos filtros que o identificam.

        O chamador identifica no máximo um registro (ID, chave composta ou outra
        identidade única). O LIMIT 1 limita a leitura, mas não confere a unicidade.

        Args:
            table (str): Nome da tabela, sem esquema.
            where (Mapping[str, object]): Filtros não vazios, com os operadores de
                _select_batch. A unicidade é responsabilidade do chamador.
            columns (Sequence[str] | None): Colunas, em ordem; None lê todas (SELECT *).

        Returns:
            DbRow | None: Registro com os valores nativos, ou None se não existir.

        Raises:
            ValueError: Se os filtros estiverem vazios ou malformados, ou as colunas
                forem inválidas.
            TypeError: Se um operador receber um valor de tipo inadequado.
            psycopg.Error: Se a consulta ou a sessão falhar.
        """
        if not where:
            raise ValueError("A leitura de um registro exige filtros explícitos.")
        rows = self._select_batch(table, where, columns=columns, limit=1)
        return rows[0] if rows else None

    def _select_batch(
        self,
        table: str,
        where: Mapping[str, object] | None = None,
        *,
        columns: Sequence[str] | Mapping[str, tuple[str, str]] | None = None,
        order_by: Sequence[tuple[str, str]] = (),
        limit: int | None = None,
        for_update: bool = False,
        join: tuple[str, str, str] | None = None,
        joined_where: Mapping[str, object] | None = None,
        distinct: bool = False,
        prefix_tables: bool = False,
    ) -> list[DbRow]:
        """Lê as linhas que atendem aos filtros, com identificadores citados.

        Lê colunas de uma tabela, opcionalmente unida a outra. Sem order_by, a ordem do
        resultado é indefinida. Todo o resultado é carregado em memória.

        Args:
            table (str): Nome da tabela, sem esquema.
            where (Mapping[str, object] | None): Filtros combinados com AND, no formato
                de _build_where_clause; None lê sem filtro.
            columns (Sequence[str] | Mapping[str, tuple[str, str]] | None): Colunas da
                tabela principal, ou nomes de saída ligados a (tabela, coluna). None lê
                todas as colunas da tabela principal (SELECT *).
            order_by (Sequence[tuple[str, str]]): Pares coluna/direção da tabela
                principal; ASC ou DESC, com NULLS FIRST ou NULLS LAST opcionais.
            limit (int | None): Máximo de linhas, não negativo; zero não devolve nada.
            for_update (bool): Bloqueia as linhas lidas até o fim da transação do
                chamador. False faz uma leitura comum.
            join (tuple[str, str, str] | None): INNER JOIN opcional, descrito como
                (outra tabela, coluna da principal, coluna da outra).
            joined_where (Mapping[str, object] | None): Filtros da tabela unida; exige
                join e usa o mesmo formato de where.
            distinct (bool): Remove linhas repetidas; não combina com for_update.
            prefix_tables (bool): Com join e columns=None, devolve as colunas das duas
                tabelas com chaves TABELA__COLUNA.

        Returns:
            list[DbRow]: Linhas com chaves pelo nome da coluna ou de saída e valores
                nativos; vazia quando nada atende aos filtros.

        Raises:
            ValueError: Se nomes, filtros, ordenação, join ou limite forem inválidos.
            TypeError: Se um operador receber um valor de tipo inadequado.
            RuntimeError: Se for_update for pedido sem transação explícita.
            psycopg.Error: Se a consulta ou a sessão falhar.
        """
        if for_update and not self.in_transaction:
            raise RuntimeError("FOR UPDATE exige uma transação explícita.")
        if for_update and distinct:
            raise ValueError("FOR UPDATE não bloqueia linhas DISTINCT.")
        if joined_where and not join:
            raise ValueError("Filtros da tabela unida exigem um join.")
        target = self._table_identifier(table)
        source: sql.Composable = target
        # Apelidos só existem com JOIN; o SQL de uma tabela fica sem qualificação.
        tables: dict[str, str | None] = {table: None}
        if join:
            joined_table, root_column, joined_column = join
            if joined_table == table:
                raise ValueError("A tabela unida deve ser diferente da principal.")
            joined_target = self._table_identifier(joined_table)
            self._validate_columns((root_column,))
            self._validate_columns((joined_column,))
            tables = {table: "base", joined_table: "joined"}
            source = sql.SQL('{} AS "base" JOIN {} AS "joined" ON {} = {}').format(
                target,
                joined_target,
                sql.Identifier("base", root_column),
                sql.Identifier("joined", joined_column),
            )
        if prefix_tables and (not join or columns is not None):
            raise ValueError(
                "A leitura com prefixos exige JOIN e nenhuma coluna informada."
            )
        projection: list[sql.Composable] = []
        if columns is None:
            aliases = tables.values() if prefix_tables else (tables[table],)
            projection = [
                sql.SQL("{}.*").format(sql.Identifier(alias)) if alias else sql.SQL("*")
                for alias in aliases
            ]
        else:
            if not isinstance(columns, Mapping):
                self._validate_columns(columns)
                columns = {name: (table, name) for name in columns}
            if not columns:
                raise ValueError("Informe ao menos uma coluna.")
            for output, (source_table, name) in columns.items():
                if not output or source_table not in tables:
                    raise ValueError("Cada coluna deve indicar uma tabela da consulta.")
                alias = tables[source_table]
                self._validate_columns((name,))
                field = sql.Identifier(alias, name) if alias else sql.Identifier(name)
                projection.append(
                    field
                    if output == name
                    else sql.SQL("{} AS {}").format(field, sql.Identifier(output))
                )
        root_alias = tables[table]
        filters, params = self._build_where_clause(
            {} if where is None else where, alias=root_alias
        )
        if joined_where:
            joined_filters, values = self._build_where_clause(
                joined_where, alias="joined", conjunction=bool(where)
            )
            filters += joined_filters
            params += values
        query = (
            sql.SQL(
                "SELECT DISTINCT {} FROM {}" if distinct else "SELECT {} FROM {}"
            ).format(sql.SQL(", ").join(projection), source)
            + filters
        )
        query += self._build_order_by_clause(order_by, alias=root_alias)
        if limit is not None:
            if limit < 0:
                raise ValueError("O limite deve ser um inteiro não negativo.")
            query += sql.SQL(" LIMIT %s")
            params += (limit,)
        if for_update:
            query += sql.SQL(" FOR UPDATE")
        return self._select_raw(
            query, params, table_prefixes=tuple(tables) if prefix_tables else ()
        )

    def _select_nearest_point(
        self,
        table: str,
        *,
        point_column: str,
        identity_column: str,
        longitude: float,
        latitude: float,
    ) -> tuple[object, float] | None:
        """Lê o ponto PostGIS mais próximo, pela distância esférica em metros.

        Args:
            table (str): Nome da tabela, resolvido pelo esquema do handler.
            point_column (str): Coluna de geometria ponto, não nula, em graus decimais.
            identity_column (str): Coluna única que identifica o ponto e desempata.
            longitude (float): Longitude consultada, em graus decimais.
            latitude (float): Latitude consultada, em graus decimais.

        Returns:
            tuple[object, float] | None: Identidade e distância em metros, ou None se a
                tabela estiver vazia. O ponto consultado usa o SRID do ponto gravado.

        Raises:
            ValueError: Se os nomes de coluna estiverem vazios ou repetidos.
            psycopg.Error: Se o cálculo espacial ou a consulta falhar.
        """
        self._validate_columns((point_column, identity_column))
        query = sql.SQL(
            'SELECT {identity} AS "IDENTITY", '
            "public.ST_DistanceSphere({point}, public.ST_SetSRID("
            'public.ST_MakePoint(%s, %s), public.ST_SRID({point}))) AS "DISTANCE" '
            'FROM {table} ORDER BY "DISTANCE" ASC, {identity} ASC LIMIT %s'
        ).format(
            identity=sql.Identifier(identity_column),
            point=sql.Identifier(point_column),
            table=self._table_identifier(table),
        )
        rows = self._select_raw(query=query, params=(longitude, latitude, 1))
        if not rows:
            return None
        return rows[0]["IDENTITY"], cast(float, rows[0]["DISTANCE"])

    def _select_aggregate(
        self,
        table: str,
        aggregates: Mapping[str, tuple[str, str | None, Mapping[str, object] | None]],
        *,
        group_by: Sequence[str] = (),
        month_buckets: Mapping[str, str] | None = None,
        where: Mapping[str, object] | None = None,
    ) -> list[DbRow]:
        """Agrega colunas com um vocabulário fechado de funções.

        Cada agregação pode ter um filtro próprio, no mesmo formato de where, para que
        uma única leitura devolva várias contagens e somas condicionais. O mês é a
        única chave de agrupamento calculada. Não é uma linguagem de expressões:
        funções e saídas são conferidas antes da execução.

        Args:
            table (str): Nome da tabela, sem esquema.
            aggregates (Mapping[str, tuple[str, str | None, Mapping[str, object] |
                None]]):
                Nome de saída ligado a (função, coluna, filtro). As funções são count,
                sum, min e max; coluna None só vale para count(*). Filtro vazio ou None
                agrega todas as linhas selecionadas.
            group_by (Sequence[str]): Colunas de agrupamento, devolvidas pelo nome.
            month_buckets (Mapping[str, str] | None): Nome de saída ligado a uma coluna
                de data e hora, agrupada pelo primeiro dia do mês.
            where (Mapping[str, object] | None): Filtros aplicados antes do agrupamento.

        Returns:
            list[DbRow]: Uma linha por grupo, ou uma linha sem agrupamento. O SUM de
                colunas inteiras volta do PostgreSQL como Decimal.

        Raises:
            ValueError: Se a função for desconhecida ou as saídas, vazias ou repetidas.
            psycopg.Error: Se a consulta ou a sessão falhar.
        """
        target = self._table_identifier(table)
        buckets = month_buckets or {}
        outputs = [*group_by, *buckets, *aggregates]
        if not aggregates or not all(outputs) or len(set(outputs)) != len(outputs):
            raise ValueError("As saídas da agregação devem ser não vazias e únicas.")
        if group_by:
            self._validate_columns(group_by)
        keys: list[sql.Composable] = [sql.Identifier(name) for name in group_by]
        projection = list(keys)
        for output, column in buckets.items():
            self._validate_columns((column,))
            bucket = sql.SQL("date_trunc('month', {})::date").format(
                sql.Identifier(column)
            )
            keys.append(bucket)
            projection.append(
                sql.SQL("{} AS {}").format(bucket, sql.Identifier(output))
            )
        params: list[object] = []
        for output, (function, column, condition) in aggregates.items():
            name = _AGGREGATE_FUNCTIONS.get(function)
            if name is None or (column is None and function != "count"):
                raise ValueError("Agregação não suportada.")
            if column is not None:
                self._validate_columns((column,))
            operand = sql.SQL("*") if column is None else sql.Identifier(column)
            expression = sql.SQL("{}({})").format(sql.SQL(name), operand)
            if condition:
                # O construtor gera predicados " AND ..."; o TRUE serve de âncora.
                predicate, values = self._build_where_clause(
                    condition, conjunction=True
                )
                expression += sql.SQL(" FILTER (WHERE TRUE{})").format(predicate)
                params.extend(values)
            projection.append(
                sql.SQL("{} AS {}").format(expression, sql.Identifier(output))
            )
        filters, values = self._build_where_clause(where or {})
        params.extend(values)
        query = sql.SQL("SELECT {} FROM {}").format(
            sql.SQL(", ").join(projection), target
        )
        query += filters
        if keys:
            query += sql.SQL(" GROUP BY {}").format(sql.SQL(", ").join(keys))
        return self._select_raw(query, tuple(params))

    def _insert_row(
        self,
        table: str,
        data: Mapping[str, object],
        *,
        skip_duplicates: bool = False,
        returning: Sequence[str] = (),
    ) -> DbRow | None:
        """Grava um registro e, se pedido, devolve campos gravados.

        Os valores são vinculados à parte dos nomes de coluna, e o PostgreSQL aplica os
        valores padrão dos campos omitidos. Use returning para obter IDs gerados no
        mesmo comando. skip_duplicates ignora só conflitos de unicidade. Uma transação
        do chamador continua aberta até ele confirmar ou desfazer.

        Args:
            table (str): Nome da tabela, sem esquema.
            data (Mapping[str, object]): Colunas e valores, não vazio.
            skip_duplicates (bool): Usa ON CONFLICT DO NOTHING em conflitos de
                unicidade; outras violações continuam levantando erro.
            returning (Sequence[str]): Campos do RETURNING, em ordem; vazio não lê nada.

        Returns:
            DbRow | None: Campos pedidos do registro inserido, ou None sem RETURNING
                ou quando um conflito pulou a inserção.

        Raises:
            ValueError: Se os dados estiverem vazios ou houver colunas vazias ou
                repetidas.
            psycopg.Error: Se a inserção ou a sessão falhar.
        """
        target = self._table_identifier(table)
        columns = tuple(data)
        self._validate_columns(columns)
        query = self._build_insert_query(target, columns)
        if skip_duplicates:
            query += sql.SQL(" ON CONFLICT DO NOTHING")
        if returning:
            self._validate_columns(returning)
            query += sql.SQL(" RETURNING ") + sql.SQL(", ").join(
                sql.Identifier(name) for name in returning
            )
        with self._cursor("insert") as cursor:
            cursor.execute(query, tuple(data[name] for name in columns))
            return cursor.fetchone() if returning else None

    def _insert_batch(
        self,
        table: str,
        data: Sequence[Mapping[str, object]],
        *,
        skip_duplicates: bool = False,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> int:
        """Grava registros com as mesmas colunas em uma operação atômica.

        Os valores são alinhados ao primeiro registro antes de qualquer gravação.
        batch_size limita cada executemany, sem commits intermediários. Sem transação
        do chamador, o executor abre uma para todas as partes.

        Args:
            table (str): Nome da tabela, sem esquema.
            data (Sequence[Mapping[str, object]]): Registros com o mesmo conjunto de
                colunas, em qualquer ordem.
            skip_duplicates (bool): Ignora conflitos de unicidade (ON CONFLICT DO
                NOTHING).
            batch_size (int): Quantidade positiva de registros por executemany.

        Returns:
            int: Registros inseridos, sem os conflitos ignorados; zero sem dados.

        Raises:
            ValueError: Se houver colunas vazias ou repetidas, registros diferentes
                ou tamanho de lote inválido.
            psycopg.Error: Se o SQL, a sessão ou o commit próprio falhar.
        """
        if not data:
            return 0
        target = self._table_identifier(table)
        columns = tuple(data[0])
        self._validate_columns(columns)
        query = self._build_insert_query(target, columns)
        if skip_duplicates:
            query += sql.SQL(" ON CONFLICT DO NOTHING")
        return self._execute_batch(
            query,
            self._prepare_batch_values(data),
            batch_size=batch_size,
        )

    def _update_row(
        self,
        table: str,
        data: Mapping[str, object],
        where: Mapping[str, object],
        *,
        touch_field: str | None = None,
        increments: Mapping[str, int | float] | None = None,
        maximums: Mapping[str, object] | None = None,
    ) -> int:
        """Atualiza o registro identificado pelos filtros explícitos.

        O chamador identifica no máximo um registro e pode acrescentar condições, como
        a situação esperada. A base não limita as linhas afetadas; usa o mesmo caminho
        de _update_batch, sem concluir a transação do chamador.

        Args:
            table (str): Nome da tabela, sem esquema.
            data (Mapping[str, object]): Campos e novos valores; pode ser vazio quando
                outro argumento traz uma atribuição.
            where (Mapping[str, object]): Filtros não vazios que identificam o registro.
            touch_field (str | None): Campo de data e hora que recebe CURRENT_TIMESTAMP.
            increments (Mapping[str, int | float] | None): Incrementos numéricos, como
                em _update_batch.
            maximums (Mapping[str, object] | None): Limites mínimos monotônicos, como
                em _update_batch.

        Returns:
            int: Linhas afetadas; normalmente 1, ou 0 se o registro não existir ou uma
                condição adicional não for atendida.

        Raises:
            ValueError: Se os filtros faltarem ou estiverem malformados, ou se as
                atribuições forem inválidas.
            TypeError: Se um operador receber um valor de tipo inadequado.
            psycopg.Error: Se a atualização ou a sessão falhar.
        """
        return self._update_batch(
            table,
            data,
            where,
            touch_field=touch_field,
            increments=increments,
            maximums=maximums,
        )

    def _update_batch(
        self,
        table: str,
        data: Mapping[str, object],
        where: Mapping[str, object],
        *,
        touch_field: str | None = None,
        increments: Mapping[str, int | float] | None = None,
        maximums: Mapping[str, object] | None = None,
    ) -> int:
        """Aplica as mesmas atribuições a todas as linhas que atendem aos filtros.

        É um UPDATE sobre um conjunto, não uma lista de atualizações diferentes. Cada
        coluna recebe no máximo um tipo de atribuição, e todos os valores são
        vinculados. Os filtros são obrigatórios, mas a seletividade é do chamador.

        Args:
            table (str): Nome da tabela, sem esquema.
            data (Mapping[str, object]): Colunas e novos valores; pode ser vazio quando
                outro argumento traz uma atribuição.
            where (Mapping[str, object]): Filtros obrigatórios combinados com AND.
            touch_field (str | None): Coluna que recebe CURRENT_TIMESTAMP.
            increments (Mapping[str, int | float] | None): Valores somados de forma
                atômica a campos numéricos. Valores nulos no banco continuam nulos.
            maximums (Mapping[str, object] | None): Valores aplicados com GREATEST, de
                modo que o valor gravado só avança. O GREATEST ignora NULL: uma coluna
                nula recebe o valor, e um valor nulo mantém a coluna.

        Returns:
            int: Linhas encontradas pelo PostgreSQL, inclusive as que não mudaram.

        Raises:
            ValueError: Se faltarem filtros ou atribuições, houver coluna vazia ou uma
                coluna receber mais de uma atribuição.
            TypeError: Se um operador receber um valor de tipo inadequado.
            psycopg.Error: Se a atualização ou a sessão falhar.
        """
        target = self._table_identifier(table)
        increments = increments or {}
        maximums = maximums or {}
        touched = () if touch_field is None else (touch_field,)
        assigned = (*increments, *maximums, *data, *touched)
        if not where or not assigned:
            raise ValueError("A atualização exige filtros e ao menos uma atribuição.")
        self._validate_columns(assigned)
        templates: tuple[
            tuple[Mapping[str, object] | Sequence[str], LiteralString], ...
        ] = (
            (increments, "{0} = {0} + %s"),
            (maximums, "{0} = GREATEST({0}, %s)"),
            (data, "{0} = %s"),
            (touched, "{0} = CURRENT_TIMESTAMP"),
        )
        assignments = [
            sql.SQL(template).format(sql.Identifier(name))
            for names, template in templates
            for name in names
        ]
        filters, params = self._build_where_clause(where)
        query = (
            sql.SQL("UPDATE {} SET {}").format(target, sql.SQL(", ").join(assignments))
            + filters
        )
        values = (*increments.values(), *maximums.values(), *data.values())
        return self._execute(query, (*values, *params))

    def _delete_row(
        self,
        table: str,
        where: Mapping[str, object],
    ) -> int:
        """Apaga o registro identificado pelos filtros explícitos.

        O chamador identifica no máximo um registro, com condições adicionais
        opcionais. A base não limita as linhas afetadas e usa _delete_batch.

        Args:
            table (str): Nome da tabela, sem esquema.
            where (Mapping[str, object]): Filtros não vazios que identificam o registro.

        Returns:
            int: Linhas apagadas; normalmente 1, ou 0 se o registro não existir ou uma
                condição adicional não for atendida.

        Raises:
            ValueError: Se os filtros faltarem ou estiverem malformados.
            TypeError: Se um operador receber um valor de tipo inadequado.
            psycopg.Error: Se a exclusão ou a sessão falhar.
        """
        return self._delete_batch(table, where)

    def _delete_batch(
        self,
        table: str,
        where: Mapping[str, object],
    ) -> int:
        """Apaga todas as linhas que atendem a filtros explícitos.

        Filtros vazios são recusados, mas filtros não vazios ainda podem atender a
        todas as linhas: a seleção é do chamador. Executa um único DELETE, sem commits
        por linha nem conclusão da transação externa.

        Args:
            table (str): Nome da tabela, sem esquema.
            where (Mapping[str, object]): Filtros obrigatórios combinados com AND.

        Returns:
            int: Linhas apagadas; zero se nenhuma atender.

        Raises:
            ValueError: Se faltarem filtros ou eles estiverem malformados.
            TypeError: Se um operador receber um valor de tipo inadequado.
            psycopg.Error: Se a exclusão ou a sessão falhar.
        """
        if not where:
            raise ValueError("A exclusão exige filtros explícitos.")
        target = self._table_identifier(table)
        filters, params = self._build_where_clause(where)
        return self._execute(sql.SQL("DELETE FROM {}").format(target) + filters, params)

    def _delete_all(self, table: str) -> int:
        """Apaga todas as linhas de uma tabela, como etapa explícita de recarga.

        Fica separado de _delete_batch para que um filtro vazio nunca vire uma exclusão
        total por engano. Usa DELETE, e não TRUNCATE, para não bloquear leitores
        concorrentes e permitir o rollback da transação do chamador.

        Args:
            table (str): Nome da tabela, sem esquema.

        Returns:
            int: Linhas apagadas.

        Raises:
            psycopg.Error: Se a exclusão ou a sessão falhar.
        """
        target = self._table_identifier(table)
        return self._execute(sql.SQL("DELETE FROM {}").format(target))

    def _upsert_row(
        self,
        table: str,
        data: Mapping[str, object],
        *,
        conflict_columns: Sequence[str],
        touch_field: str | None = None,
    ) -> int:
        """Insere um registro ou atualiza o que tem as mesmas colunas de conflito.

        Use quando o registro pode já existir e sua identidade única é conhecida. Em
        conflito, os campos informados fora da chave são substituídos e os omitidos
        ficam como estão. Delega a _upsert_batch, com as mesmas regras de conflito e de
        transação. Um conflito só com a chave não atualiza nada, salvo com touch_field.

        Args:
            table (str): Nome da tabela, sem esquema.
            data (Mapping[str, object]): Colunas e valores inseridos, não vazio.
            conflict_columns (Sequence[str]): Colunas inseridas cobertas por uma
                restrição ou um índice único.
            touch_field (str | None): Coluna de data e hora, fora da chave, atualizada
                no conflito.

        Returns:
            int: 1 quando o registro foi inserido ou atualizado, ou 0 quando um
                registro só com a chave foi ignorado pelo DO NOTHING.

        Raises:
            ValueError: Se os dados ou as colunas de conflito forem inválidos.
            psycopg.Error: Se o alvo do conflito, uma restrição, o SQL ou a sessão
                falhar.
        """
        return self._upsert_batch(
            table=table,
            data=[data],
            conflict_columns=conflict_columns,
            touch_field=touch_field,
        )

    def _upsert_batch(
        self,
        table: str,
        data: Sequence[Mapping[str, object]],
        *,
        conflict_columns: Sequence[str],
        touch_field: str | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> int:
        """Insere registros e resolve os conflitos de unicidade em uma operação.

        O ON CONFLICT usa conflict_columns, que precisam ser colunas inseridas cobertas
        por uma chave ou um índice único. Em conflito, substitui os campos informados
        fora da chave e, se pedido, atualiza touch_field; sem atribuições, usa DO
        NOTHING. Identidades repetidas são processadas na ordem recebida. Todas as
        partes compartilham uma transação, sem contagem parcial em caso de falha.

        Args:
            table (str): Nome da tabela, sem esquema.
            data (Sequence[Mapping[str, object]]): Registros com o mesmo conjunto de
                colunas, alinhados pela ordem do primeiro.
            conflict_columns (Sequence[str]): Colunas, em ordem, cobertas por uma
                restrição ou um índice único; todas precisam estar nos dados.
            touch_field (str | None): Coluna de data e hora, fora da chave, atualizada
                no conflito.
            batch_size (int): Quantidade positiva de registros por executemany.

        Returns:
            int: Linhas afetadas, sem os conflitos ignorados pelo DO NOTHING; zero sem
                dados.

        Raises:
            ValueError: Se os dados, as colunas de conflito ou o tamanho do lote
                forem inválidos.
            psycopg.Error: Se o SQL, a sessão ou o commit próprio falhar.
        """
        if not data:
            return 0
        target = self._table_identifier(table)
        columns = tuple(data[0])
        self._validate_columns(columns)
        query = self._build_insert_query(target, columns)
        self._validate_columns(conflict_columns)
        if not set(conflict_columns).issubset(columns):
            raise ValueError("As colunas de conflito devem estar entre as inseridas.")
        updates = [
            sql.SQL("{} = EXCLUDED.{}").format(
                sql.Identifier(name), sql.Identifier(name)
            )
            for name in columns
            if name not in conflict_columns and name != touch_field
        ]
        if touch_field is not None:
            self._validate_columns((touch_field,))
            if touch_field in conflict_columns:
                raise ValueError("Uma coluna de conflito não pode ser o touch_field.")
            updates.append(
                sql.SQL("{} = CURRENT_TIMESTAMP").format(sql.Identifier(touch_field))
            )
        query += sql.SQL(" ON CONFLICT ({})").format(
            sql.SQL(", ").join(sql.Identifier(name) for name in conflict_columns)
        )
        if updates:
            query += sql.SQL(" DO UPDATE SET ") + sql.SQL(", ").join(updates)
        else:
            query += sql.SQL(" DO NOTHING")
        values = self._prepare_batch_values(data)
        return self._execute_batch(query, values, batch_size=batch_size)

    def _upsert_lower(
        self,
        table: str,
        data: Mapping[str, object],
        *,
        conflict_column: str,
        returning: Sequence[str],
        touch_field: str | None = None,
    ) -> DbRow:
        """Sincroniza um registro identificado por texto, sem distinguir maiúsculas.

        Insere o registro ou substitui todos os campos informados da linha cujo
        LOWER(conflict_column) coincide. Uma linha já igual aos dados não é regravada
        nem tocada. Os campos pedidos são devolvidos nos três casos. Participa da
        transação do chamador ou abre uma para toda a operação.

        Args:
            table (str): Nome da tabela, sem esquema.
            data (Mapping[str, object]): Colunas e valores, não vazio, com um texto em
                conflict_column.
            conflict_column (str): Coluna de texto coberta por um índice único em
                LOWER(coluna).
            returning (Sequence[str]): Campos devolvidos, em ordem, não vazio.
            touch_field (str | None): Coluna de data e hora, ausente dos dados, que
                recebe o horário da transação quando uma linha existente muda.

        Returns:
            DbRow: Campos pedidos da linha inserida, atualizada ou inalterada.

        Raises:
            ValueError: Se as colunas forem inválidas.
            TypeError: Se o valor de conflict_column faltar ou não for texto.
            RuntimeError: Se a linha inalterada não estiver visível na transação.
            psycopg.Error: Se o alvo do conflito, uma restrição, o SQL ou a sessão
                falhar.
        """
        target = self._table_identifier(table)
        columns = tuple(data)
        self._validate_columns(columns)
        self._validate_columns(returning)
        key = data.get(conflict_column)
        if not isinstance(key, str):
            raise TypeError("A coluna de conflito exige um valor de texto.")
        updates = [
            sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(name))
            for name in columns
        ]
        if touch_field is not None:
            self._validate_columns((touch_field,))
            if touch_field in data:
                raise ValueError("O touch_field não pode estar entre os dados.")
            updates.append(
                sql.SQL("{} = CURRENT_TIMESTAMP").format(sql.Identifier(touch_field))
            )
        current_columns = sql.SQL(", ").join(
            sql.Identifier("current", name) for name in columns
        )
        returned = sql.SQL(", ").join(
            sql.Identifier("current", name) for name in returning
        )
        # Linhas existentes são atualizadas no lugar: um INSERT, mesmo que termine
        # em ON CONFLICT, consome a sequência da identidade e deixa um buraco.
        update_query = sql.SQL(
            "UPDATE {} AS current SET {} WHERE lower({}) = lower(%s)"
            " AND ({}) IS DISTINCT FROM ({}) RETURNING {}"
        ).format(
            target,
            sql.SQL(", ").join(
                [sql.SQL("{} = %s").format(sql.Identifier(name)) for name in columns]
                + updates[len(columns) :]
            ),
            sql.Identifier(conflict_column),
            current_columns,
            sql.SQL(", ").join(sql.Placeholder() * len(columns)),
            returned,
        )
        insert_query = self._build_insert_query(target, columns, alias="current")
        insert_query += sql.SQL(
            " ON CONFLICT (lower({})) DO UPDATE SET {} WHERE ({}) IS DISTINCT FROM ({})"
            " RETURNING {}"
        ).format(
            sql.Identifier(conflict_column),
            sql.SQL(", ").join(updates),
            current_columns,
            sql.SQL(", ").join(
                sql.SQL("EXCLUDED.{}").format(sql.Identifier(name)) for name in columns
            ),
            returned,
        )
        values = tuple(data.values())
        with self._unit_of_work():
            with self._cursor("upsert") as cursor:
                cursor.execute(update_query, (*values, key, *values))
                row = cursor.fetchone()
            if row is None:
                row = self._select_row(
                    table, {f"{conflict_column}__lower_eq": key}, columns=returning
                )
            if row is None:
                # Só uma chave nova chega ao INSERT. O ON CONFLICT ainda cobre a
                # inserção concorrente da mesma chave entre a leitura e este ponto.
                with self._cursor("upsert") as cursor:
                    cursor.execute(insert_query, values)
                    row = cursor.fetchone()
            if row is None:
                # O conflito bloqueou a linha inalterada, que não pode sumir aqui.
                row = self._select_row(
                    table, {f"{conflict_column}__lower_eq": key}, columns=returning
                )
            if row is None:
                raise RuntimeError("A linha sincronizada não está visível.")
            return row

    def _select_raw(
        self,
        query: sql.SQL | sql.Composed,
        params: Sequence[object] = (),
        *,
        table_prefixes: Sequence[str] = (),
    ) -> list[DbRow]:
        """Executa uma consulta escrita pelo handler, para o que o CRUD não cobre.

        Use nos handlers de domínio para JOINs, agregações ou CTEs. O handler compõe os
        identificadores e escolhe os apelidos; valores externos vão sempre em params.
        Lê todas as linhas e fecha o cursor sem mudar a posse da transação.

        Args:
            query (sql.SQL | sql.Composed): SELECT composto com psycopg.sql. Nunca o
                monte a partir de textos não confiáveis.
            params (Sequence[object]): Valores dos marcadores, em ordem.
            table_prefixes (Sequence[str]): Prefixos opcionais para os grupos de
                colunas de cada tabela, na ordem do resultado.

        Returns:
            list[DbRow]: Linhas com chaves pelo nome exato da coluna ou do apelido;
                vazia quando nada atende.

        Raises:
            ValueError: Se os grupos prefixados não corresponderem ao resultado.
            psycopg.Error: Se a execução ou a sessão falhar.
        """
        with self._cursor("select") as cursor:
            if table_prefixes:

                def prefixed_row(cursor: psycopg.Cursor[DbRow]) -> RowMaker[DbRow]:
                    """Nomeia as colunas de cada tabela pelos metadados do resultado.

                    Args:
                        cursor (psycopg.Cursor[DbRow]): Cursor do SELECT executado.

                    Returns:
                        RowMaker[DbRow]: Valores nativos com chaves TABELA__COLUNA.

                    Raises:
                        ValueError: Se o resultado não corresponder aos grupos pedidos.
                    """
                    if cursor.pgresult is None or cursor.description is None:
                        raise ValueError(
                            "A leitura com prefixos exige os metadados das colunas."
                        )
                    origins = [
                        cursor.pgresult.ftable(i)
                        for i in range(len(cursor.description))
                    ]
                    sources = dict.fromkeys(origins)
                    prefixes = dict(zip(sources, table_prefixes, strict=True))
                    names = [
                        f"{prefixes[origin]}__{column.name}"
                        for origin, column in zip(
                            origins, cursor.description, strict=True
                        )
                    ]
                    return lambda values: dict(zip(names, values, strict=True))

                cursor.row_factory = prefixed_row
            cursor.execute(query, params)
            return cursor.fetchall()

    def _execute(
        self,
        query: sql.SQL | sql.Composed,
        params: Sequence[object] = (),
    ) -> int:
        """Executa um comando e devolve a contagem de linhas do PostgreSQL.

        É o caminho de execução das gravações estruturadas e do SQL específico dos
        handlers. Os valores vão em params. Fora de uma transação explícita, o comando
        usa o autocommit; dentro dela, sucesso e falha deixam a conclusão ao chamador.

        Args:
            query (sql.SQL | sql.Composed): Comando composto. Não envie BEGIN, COMMIT
                ou ROLLBACK nem altere a transação da sessão por aqui.
            params (Sequence[object]): Valores dos marcadores, em ordem.

        Returns:
            int: Contagem do driver, ou -1 se o comando não tiver contagem.

        Raises:
            psycopg.Error: Se a execução ou a sessão falhar.
        """
        with self._cursor("execute") as cursor:
            cursor.execute(query, params)
            return cursor.rowcount

    def _execute_batch(
        self,
        query: sql.SQL | sql.Composed,
        values: Sequence[Sequence[object]],
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> int:
        """Executa conjuntos de parâmetros em partes, dentro de uma transação.

        Sem transação do chamador, abre uma para todas as partes, de modo que uma falha
        desfaz as anteriores. Com transação do chamador, usa-a diretamente, e a falha é
        propagada para ele resolver. batch_size controla o envio, não a durabilidade.
        Sem valores, nada é executado.

        Args:
            query (sql.SQL | sql.Composed): Comando confiável com marcadores em ordem.
            values (Sequence[Sequence[object]]): Uma sequência de parâmetros por linha.
            batch_size (int): Quantidade positiva de linhas por executemany.

        Returns:
            int: Soma das linhas afetadas; zero sem valores.

        Raises:
            ValueError: Se o tamanho do lote for inválido.
            psycopg.Error: Se a execução, a sessão ou o commit próprio falhar.
        """
        if batch_size < 1:
            raise ValueError("O tamanho do lote deve ser um inteiro positivo.")
        if not values:
            return 0
        with self._cursor("executemany") as cursor:
            transaction = (
                nullcontext()
                if self.in_transaction
                else cursor.connection.transaction()
            )
            with transaction:
                affected = 0
                for start in range(0, len(values), batch_size):
                    cursor.executemany(query, values[start : start + batch_size])
                    affected += cursor.rowcount
                return affected

    # --- Montagem e validação do SQL ---

    def _prepare_batch_values(
        self,
        rows: Sequence[Mapping[str, object]],
    ) -> list[tuple[object, ...]]:
        """Alinha cada registro à ordem de colunas do primeiro.

        Confere o conjunto de colunas de todos os registros antes da execução, para que
        uma ordem diferente de chaves nunca associe um valor à coluna errada. Os
        valores não são convertidos.

        Args:
            rows (Sequence[Mapping[str, object]]): Registros, não vazios, com o mesmo
                conjunto de colunas.

        Returns:
            list[tuple[object, ...]]: Parâmetros alinhados ao primeiro registro.

        Raises:
            ValueError: Se algum registro tiver outro conjunto de colunas.
        """
        columns = tuple(rows[0])
        column_set = set(columns)
        if any(set(row) != column_set for row in rows):
            raise ValueError("Os registros do lote devem ter as mesmas colunas.")
        return [tuple(row[name] for name in columns) for row in rows]

    def _table_identifier(self, table: str) -> sql.Identifier:
        """Qualifica o nome da tabela com o esquema.

        Args:
            table (str): Nome da tabela, sem esquema. Um atributo SCHEMA_<TABELA> no
                handler substitui o esquema padrão, para leituras em outro esquema.

        Returns:
            sql.Identifier: Esquema e tabela citados; o PostgreSQL confere a existência.
        """
        return sql.Identifier(getattr(self, f"SCHEMA_{table}", self.schema), table)

    @staticmethod
    def _validate_columns(columns: Sequence[str]) -> None:
        """Exige colunas não vazias e sem repetição.

        Args:
            columns (Sequence[str]): Nomes das colunas, na ordem do SQL.

        Returns:
            None.

        Raises:
            ValueError: Se a sequência ou algum nome estiver vazio, ou houver repetição.
        """
        if not columns or not all(columns) or len(set(columns)) != len(columns):
            raise ValueError("As colunas devem ser não vazias e únicas.")

    def _build_where_clause(
        self,
        where: Mapping[str, object],
        *,
        alias: str | None = None,
        conjunction: bool = False,
    ) -> tuple[sql.Composed, tuple[object, ...]]:
        """Converte filtros em um trecho WHERE com valores vinculados.

        Dá a mesma interpretação de filtros ao SELECT, ao UPDATE e ao DELETE. Nomes sem
        sufixo significam igualdade, os predicados são combinados com AND e os valores
        nunca entram no texto do SQL. Só monta o trecho, sem executar nada.

        Args:
            where (Mapping[str, object]): Chaves `coluna` ou `coluna__operador`. Os
                operadores são eq, ne, lt, gt, lte, gte, like, ilike, lower_eq, trim_ne,
                between, in e not_in. lower_eq aplica LOWER dos dois lados e aproveita
                um índice em LOWER(coluna); trim_ne compara TRIM(coluna) a um texto;
                ilike é o LIKE sem distinção de maiúsculas. None só vale com eq e ne;
                between recebe dois valores não nulos; in e not_in recebem lista ou
                tupla, e vazias resultam em falso e verdadeiro. Valores nunca são
                expressões SQL, e todo nome é citado literalmente.
            alias (str | None): Apelido da tabela para qualificar as colunas.
            conjunction (bool): Começa com AND, em vez de WHERE.

        Returns:
            tuple[sql.Composed, tuple[object, ...]]: Trecho WHERE (vazio sem filtros) e
                os valores na ordem dos marcadores.

        Raises:
            ValueError: Se uma coluna, um operador ou um operando for inválido.
            TypeError: Se o operador receber um valor de tipo inadequado.
        """
        parts: list[sql.Composable] = []
        params: list[object] = []
        for key, value in where.items():
            name, separator, operator = key.partition("__")
            if not separator:
                operator = "eq"
            self._validate_columns((name,))
            if isinstance(value, sql.Composable):
                raise TypeError("Trechos de SQL não são valores de filtro.")
            field = sql.Identifier(alias, name) if alias else sql.Identifier(name)
            match operator:
                case "eq" | "ne" if value is None:
                    test = (
                        sql.SQL("IS NULL")
                        if operator == "eq"
                        else sql.SQL("IS NOT NULL")
                    )
                    parts.append(sql.SQL("{} {}").format(field, test))
                case "lower_eq":
                    if not isinstance(value, str):
                        raise TypeError("A comparação com LOWER exige um texto.")
                    parts.append(sql.SQL("lower({}) = lower(%s)").format(field))
                    params.append(value)
                case "trim_ne":
                    if not isinstance(value, str):
                        raise TypeError("A comparação com TRIM exige um texto.")
                    parts.append(sql.SQL("TRIM({}) <> %s").format(field))
                    params.append(value)
                case "eq" | "ne" | "lt" | "gt" | "lte" | "gte" | "like" | "ilike":
                    if value is None:
                        raise ValueError("None só é aceito com eq ou ne.")
                    symbols: dict[str, LiteralString] = {
                        "eq": "=",
                        "ne": "<>",
                        "lt": "<",
                        "gt": ">",
                        "lte": "<=",
                        "gte": ">=",
                        "like": "LIKE",
                        "ilike": "ILIKE",
                    }
                    symbol = symbols[operator]
                    parts.append(sql.SQL("{} {} %s").format(field, sql.SQL(symbol)))
                    params.append(value)
                case "between":
                    if not isinstance(value, (list, tuple)) or len(value) != 2:
                        raise TypeError("BETWEEN exige dois valores.")
                    if any(item is None for item in value):
                        raise ValueError("Os limites do BETWEEN não podem ser None.")
                    parts.append(sql.SQL("{} BETWEEN %s AND %s").format(field))
                    params.extend(value)
                case "in" | "not_in":
                    if not isinstance(value, (list, tuple)):
                        raise TypeError("IN exige uma lista ou tupla.")
                    if not value:
                        parts.append(sql.SQL("FALSE" if operator == "in" else "TRUE"))
                        continue
                    placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in value)
                    test = sql.SQL("IN" if operator == "in" else "NOT IN")
                    parts.append(
                        sql.SQL("{} {} ({})").format(field, test, placeholders)
                    )
                    params.extend(value)
                case _:
                    raise ValueError("Operador de filtro não suportado.")
        fragment = (
            sql.SQL(" AND " if conjunction else " WHERE ")
            + sql.SQL(" AND ").join(parts)
            if parts
            else sql.Composed([])
        )
        return fragment, tuple(params)

    def _build_order_by_clause(
        self,
        order_by: Sequence[tuple[str, str]],
        *,
        alias: str | None = None,
    ) -> sql.Composed:
        """Monta o ORDER BY a partir de pares coluna/direção.

        A ordem dos pares define a prioridade. As direções vêm de um vocabulário
        fixo, e os nomes de coluna são citados. Uma sequência vazia deixa a ordem a
        cargo do PostgreSQL.

        Args:
            order_by (Sequence[tuple[str, str]]): Pares coluna/direção, por prioridade.
                Direção ASC ou DESC, seguida opcionalmente de NULLS FIRST ou NULLS
                LAST, sem distinção de maiúsculas. Vazia não gera ORDER BY.
            alias (str | None): Apelido da tabela para qualificar as colunas.

        Returns:
            sql.Composed: Trecho ORDER BY, ou um trecho vazio.

        Raises:
            ValueError: Se a ordenação estiver malformada ou a coluna ou a direção for
                inválida.
        """
        parts: list[sql.Composable] = []
        for name, direction in order_by:
            if direction.upper() not in (
                "ASC",
                "DESC",
                "ASC NULLS FIRST",
                "ASC NULLS LAST",
                "DESC NULLS FIRST",
                "DESC NULLS LAST",
            ):
                raise ValueError("Direção de ordenação ou posição de NULL inválida.")
            self._validate_columns((name,))
            parts.append(
                sql.SQL("{} {}").format(
                    sql.Identifier(alias, name) if alias else sql.Identifier(name),
                    sql.SQL(cast(LiteralString, direction.upper())),
                )
            )
        return (
            sql.SQL(" ORDER BY ") + sql.SQL(", ").join(parts)
            if parts
            else sql.Composed([])
        )

    @staticmethod
    def _build_insert_query(
        table: sql.Identifier,
        columns: Sequence[str],
        *,
        alias: str | None = None,
    ) -> sql.Composed:
        """Monta o INSERT usado pelas gravações avulsas, em lote e UPSERT.

        Cita cada coluna e cria um marcador por campo, na ordem recebida. A tabela já
        vem qualificada e as colunas, validadas; quem chama alinha os valores a essa
        ordem e acrescenta RETURNING ou o tratamento de conflito.

        Args:
            table (sql.Identifier): Tabela já qualificada com o esquema.
            columns (Sequence[str]): Colunas distintas, não vazias, na ordem dos
                marcadores e dos valores.
            alias (str | None): Apelido opcional do alvo, para as cláusulas de conflito.

        Returns:
            sql.Composed: INSERT com identificadores citados e marcadores, sem valores
                nem cláusulas de conflito ou RETURNING.
        """
        target = (
            sql.SQL("{} AS {}").format(table, sql.Identifier(alias)) if alias else table
        )
        return sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            target,
            sql.SQL(", ").join(sql.Identifier(name) for name in columns),
            sql.SQL(", ").join(sql.Placeholder() for _ in columns),
        )

    # --- Execução e registro de falhas ---

    @contextmanager
    def _cursor(self, operation: str) -> Generator[psycopg.Cursor[DbRow]]:
        """Abre um cursor sem assumir a transação do chamador.

        Use como `with self._cursor(operation) as cursor` dentro das operações. Abre ou
        reaproveita a sessão, fecha o cursor em qualquer saída e registra as falhas do
        driver no log antes de propagá-las. Fecha a sessão ociosa só quando não há
        reaproveitamento, e a mantém enquanto houver transação do chamador.

        Args:
            operation (str): Nome da operação, registrado no log em caso de falha.

        Returns:
            Generator[psycopg.Cursor[DbRow]]: Contexto com um cursor de linhas como
                dicionários.

        Raises:
            psycopg.Error: Falhas da sessão e do SQL, depois de registradas.
        """
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                yield cursor
        except psycopg.Error as error:
            self._log_error(operation, error)
            raise
        finally:
            if not self.reuse_connection and not self.in_transaction:
                self.close()

    def _log_error(self, operation: str, error: psycopg.Error) -> None:
        """Registra a falha do banco sem expor a consulta.

        Registra a operação, a classe do handler, a classe da exceção e o SQLSTATE.
        Não registra o SQL, os valores, os parâmetros de conexão nem a mensagem da
        exceção, que podem conter dados sensíveis.

        Args:
            operation (str): Operação tentada, como "select" ou "commit".
            error (psycopg.Error): Exceção do driver; só o tipo e o SQLSTATE são usados.

        Returns:
            None.
        """
        logger.error(
            "Falha no banco: operation=%s handler=%s error=%s sqlstate=%s",
            operation,
            type(self).__name__,
            type(error).__name__,
            error.sqlstate,
        )
