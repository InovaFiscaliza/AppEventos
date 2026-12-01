"""Consulta e persiste eventos e os vínculos da equipe de fiscalização."""

from collections.abc import Collection, Mapping
from typing import cast

from src.infra.db_handler import DbHandler, DbRow
from src.infra.logging_utils import log
from src.infra.postgres import conninfo


_ORDEM_EVENTOS = (("NO_EVENTO", "ASC"), ("ID_EVENTO", "ASC"))


class EventoHandler(DbHandler):
    """Consulta e grava eventos e suas equipes no esquema SC_EVENTOS.

    Args:
        None.

    Returns:
        EventoHandler: Handler configurado para abrir a sessão sob demanda.
    """

    def __init__(self) -> None:
        super().__init__(
            "SC_EVENTOS",
            log("appeventos_db", verbose={"error": True}, target_screen=True),
            conninfo=conninfo(),
            reuse_connection=False,
        )

    def gravar_evento(
        self, dados: Mapping[str, object], equipe: Collection[int]
    ) -> None:
        """Insere um evento e vincula os fiscais da equipe.

        A chave estrangeira diferida exige que o responsável, quando informado,
        apareça na equipe com o papel de coordenação antes do commit.

        Args:
            dados (Mapping[str, object]): Colunas e valores validados de TB_EVENTO.
            equipe (Collection[int]): IDs únicos dos fiscais, incluindo o
                responsável quando informado. Pode ser vazia.

        Returns:
            None.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação ou a transação falhar.
            RuntimeError: Se o insert não devolver o identificador do evento.
        """
        with self._unit_of_work():
            evento = self._insert_row("TB_EVENTO", dados, returning=("ID_EVENTO",))
            if evento is None:
                raise RuntimeError("A inserção do evento não retornou seu identificador.")

            if equipe:
                responsavel = dados.get("ID_FISCAL_RESPONSAVEL")
                self._insert_batch(
                    "TB_EVENTO_FISCAL",
                    [
                        {
                            "ID_EVENTO": evento["ID_EVENTO"],
                            "ID_FISCAL": membro,
                            "IC_COORDENACAO": int(membro == responsavel),
                        }
                        for membro in sorted(equipe)
                    ],
                )

    def consultar_acesso(
        self, id_fiscal: int, papel_global: str | None
    ) -> tuple[set[str], list[DbRow], list[DbRow] | None]:
        """Lê os papéis e os eventos do fiscal em uma única conexão.

        A lista completa só é consultada quando o papel global está ativo.

        Args:
            id_fiscal (int): Identificador do fiscal autenticado.
            papel_global (str | None): Papel que dá acesso a todos os eventos,
                ou None quando o perfil solicitado não é global.

        Returns:
            tuple[set[str], list[DbRow], list[DbRow] | None]: Papéis ativos,
                eventos em que o fiscal integra a equipe e a lista completa.
                O último item é None quando o papel global não está ativo.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        # Sem a transação, cada leitura abriria e fecharia sua própria conexão.
        with self._unit_of_work():
            papeis = self._listar_papeis_ativos(id_fiscal)
            vinculados = self._listar_eventos_do_fiscal(id_fiscal)
            todos = self._listar_eventos() if papel_global in papeis else None
        return papeis, vinculados, todos

    def _listar_papeis_ativos(self, id_fiscal: int) -> set[str]:
        linhas = self._select_batch(
            "TB_ROLES",
            columns=("NA_ROLE",),
            join=("TB_FISCAL_ROLE", "ID_ROLE", "FK_ROLE"),
            joined_where={"ID_FISCAL": id_fiscal, "IS_ACTIVE": True},
        )
        return {cast(str, linha["NA_ROLE"]) for linha in linhas}

    def _listar_eventos_do_fiscal(self, id_fiscal: int) -> list[DbRow]:
        return self._select_batch(
            "TB_EVENTO",
            columns={
                "ID_EVENTO": ("TB_EVENTO", "ID_EVENTO"),
                "NO_EVENTO": ("TB_EVENTO", "NO_EVENTO"),
                "IC_COORDENACAO": ("TB_EVENTO_FISCAL", "IC_COORDENACAO"),
            },
            join=("TB_EVENTO_FISCAL", "ID_EVENTO", "ID_EVENTO"),
            joined_where={"ID_FISCAL": id_fiscal},
            order_by=_ORDEM_EVENTOS,
        )

    def _listar_eventos(self) -> list[DbRow]:
        return self._select_batch(
            "TB_EVENTO", columns=("ID_EVENTO", "NO_EVENTO"), order_by=_ORDEM_EVENTOS
        )
