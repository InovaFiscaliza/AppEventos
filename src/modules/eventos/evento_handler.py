"""Consulta e persiste eventos e os vínculos da equipe de fiscalização."""

from collections.abc import Collection, Mapping
from typing import cast

from src.infra.db_eventos import DbEventos
from src.infra.db_handler import DbRow

_ORDEM_EVENTOS = (("NO_EVENTO", "ASC"), ("ID_EVENTO", "ASC"))


class EventoHandler(DbEventos):
    """Consulta e grava eventos e suas equipes no esquema SC_EVENTOS.

    Args:
        None.

    Returns:
        EventoHandler: Handler configurado para abrir a sessão sob demanda.
    """

    def gravar_evento(self, dados: Mapping[str, object], equipe: Collection[int]) -> None:
        """Insere um evento e sua equipe na mesma transação.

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
            self._gravar_equipe(
                cast(int, evento["ID_EVENTO"]), equipe, dados.get("ID_FISCAL_RESPONSAVEL")
            )

    def buscar_evento(self, id_evento: int) -> DbRow | None:
        """Lê um evento com o nome do município e os IDs da equipe.

        Args:
            id_evento (int): Identificador do evento.

        Returns:
            DbRow | None: Colunas de TB_EVENTO, `MUNICIPIO` para exibição (ou
                None) e `EQUIPE` com os IDs. None se o evento não existir.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            evento = self._select_row("TB_EVENTO", {"ID_EVENTO": id_evento})
            if evento is None:
                return None
            municipio = None
            if evento["CO_MUNICIPIO_IBGE"] is not None:
                municipio = self._select_row(
                    "TB_MUNICIPIO",
                    {"CO_MUNICIPIO_IBGE": evento["CO_MUNICIPIO_IBGE"]},
                    columns=("NO_MUNICIPIO", "SG_UF"),
                )
            return {
                **evento,
                "MUNICIPIO": f"{municipio['NO_MUNICIPIO']} ({municipio['SG_UF']})" if municipio else None,
                "EQUIPE": self._listar_ids_equipe(id_evento),
            }

    def listar_resumos(self, ids: Collection[int]) -> list[DbRow]:
        """Lê nome, datas e município dos eventos informados.

        Args:
            ids (Collection[int]): Identificadores dos eventos.

        Returns:
            list[DbRow]: ID, nome, datas e `MUNICIPIO` para exibição (ou None),
                por ordem de nome.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        with self._unit_of_work():
            eventos = self._select_batch(
                "TB_EVENTO",
                {"ID_EVENTO__in": list(ids)},
                columns=("ID_EVENTO", "NO_EVENTO", "DT_INICIO", "DT_FIM", "CO_MUNICIPIO_IBGE"),
                order_by=_ORDEM_EVENTOS,
            )
            codigos = {evento["CO_MUNICIPIO_IBGE"] for evento in eventos} - {None}
            municipios = self._select_batch(
                "TB_MUNICIPIO",
                {"CO_MUNICIPIO_IBGE__in": list(codigos)},
                columns=("CO_MUNICIPIO_IBGE", "NO_MUNICIPIO", "SG_UF"),
            )
        nomes = {
            municipio["CO_MUNICIPIO_IBGE"]: f"{municipio['NO_MUNICIPIO']} ({municipio['SG_UF']})"
            for municipio in municipios
        }
        return [{**evento, "MUNICIPIO": nomes.get(evento["CO_MUNICIPIO_IBGE"])} for evento in eventos]

    def atualizar_evento(
        self, id_evento: int, dados: Mapping[str, object], equipe: Collection[int]
    ) -> bool:
        """Atualiza um evento e sua equipe na mesma transação.

        Os vínculos que permanecem conservam seus papéis. Muda apenas a
        coordenação de quem deixa de ser ou passa a ser o responsável.

        Args:
            id_evento (int): Identificador do evento.
            dados (Mapping[str, object]): Colunas e valores validados de TB_EVENTO.
            equipe (Collection[int]): IDs únicos dos fiscais, incluindo o
                responsável quando informado. Pode ser vazia.

        Returns:
            bool: False se o evento não existir.

        Raises:
            psycopg.Error: Se o PostgreSQL rejeitar a gravação ou a transação falhar.
        """
        responsavel = dados.get("ID_FISCAL_RESPONSAVEL")
        with self._unit_of_work():
            # O bloqueio impede que duas edições alterem a equipe ao mesmo tempo.
            evento = self._select_batch(
                "TB_EVENTO",
                {"ID_EVENTO": id_evento},
                columns=("ID_FISCAL_RESPONSAVEL",),
                for_update=True,
            )
            if not evento:
                return False
            anterior = evento[0]["ID_FISCAL_RESPONSAVEL"]
            atuais = set(self._listar_ids_equipe(id_evento))

            self._update_row("TB_EVENTO", dados, {"ID_EVENTO": id_evento})
            if removidos := sorted(atuais - set(equipe)):
                self._delete_batch(
                    "TB_EVENTO_FISCAL", {"ID_EVENTO": id_evento, "ID_FISCAL__in": removidos}
                )
            if anterior != responsavel:
                self._definir_coordenacao(id_evento, anterior, 0)
                self._definir_coordenacao(id_evento, responsavel, 1)
            self._gravar_equipe(id_evento, set(equipe) - atuais, responsavel)
        return True

    def consultar_acesso(
        self, id_fiscal: int, papel_global: str | None
    ) -> tuple[set[str], list[DbRow], list[DbRow]]:
        """Lê os papéis e os eventos do fiscal em uma única conexão.

        Args:
            id_fiscal (int): Identificador do fiscal autenticado.
            papel_global (str | None): Papel que dá acesso a todos os eventos,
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
            papeis = self._listar_papeis_ativos(id_fiscal)
            vinculados = self._listar_eventos_do_fiscal(id_fiscal)
            acessiveis = self._listar_eventos() if papel_global in papeis else vinculados
        return papeis, vinculados, acessiveis

    def _definir_coordenacao(self, id_evento: int, id_fiscal: object, valor: int) -> None:
        """Marca ou desmarca a coordenação de um fiscal já vinculado.

        Args:
            id_evento (int): Identificador do evento.
            id_fiscal (object): ID do fiscal, ou None quando não há o que alterar.
            valor (int): 1 para marcar e 0 para desmarcar.

        Returns:
            None.
        """
        if id_fiscal is not None:
            self._update_row(
                "TB_EVENTO_FISCAL",
                {"IC_COORDENACAO": valor},
                {"ID_EVENTO": id_evento, "ID_FISCAL": id_fiscal},
            )

    def _listar_ids_equipe(self, id_evento: int) -> list[int]:
        """Lista os fiscais vinculados ao evento.

        Args:
            id_evento (int): Identificador do evento.

        Returns:
            list[int]: IDs em ordem crescente. Pode ser vazia.
        """
        linhas = self._select_batch(
            "TB_EVENTO_FISCAL",
            {"ID_EVENTO": id_evento},
            columns=("ID_FISCAL",),
            order_by=(("ID_FISCAL", "ASC"),),
        )
        return [cast(int, linha["ID_FISCAL"]) for linha in linhas]

    def _gravar_equipe(
        self, id_evento: int, equipe: Collection[int], responsavel: object
    ) -> None:
        """Vincula os fiscais ao evento e marca a coordenação do responsável.

        Uma chave estrangeira diferida confere essa marcação no commit.

        Args:
            id_evento (int): Identificador do evento inserido.
            equipe (Collection[int]): IDs únicos dos fiscais. Pode ser vazia.
            responsavel (object): ID do responsável ou None.

        Returns:
            None.
        """
        vinculos = [
            {
                "ID_EVENTO": id_evento,
                "ID_FISCAL": fiscal,
                "IC_COORDENACAO": int(fiscal == responsavel),
            }
            for fiscal in sorted(equipe)
        ]
        self._insert_batch("TB_EVENTO_FISCAL", vinculos)

    def _listar_papeis_ativos(self, id_fiscal: int) -> set[str]:
        """Lista os papéis globais ativos do fiscal.

        Args:
            id_fiscal (int): Identificador do fiscal.

        Returns:
            set[str]: Nomes dos papéis. Pode ser vazio.
        """
        linhas = self._select_batch(
            "TB_ROLES",
            columns=("NA_ROLE",),
            join=("TB_FISCAL_ROLE", "ID_ROLE", "FK_ROLE"),
            joined_where={"ID_FISCAL": id_fiscal, "IS_ACTIVE": True},
        )
        return {cast(str, linha["NA_ROLE"]) for linha in linhas}

    def _listar_eventos_do_fiscal(self, id_fiscal: int) -> list[DbRow]:
        """Lista os eventos em que o fiscal integra a equipe.

        Args:
            id_fiscal (int): Identificador do fiscal.

        Returns:
            list[DbRow]: ID, nome e indicador de coordenação, por ordem de nome.
        """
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
        """Lista todos os eventos cadastrados.

        Args:
            None.

        Returns:
            list[DbRow]: ID e nome, por ordem de nome.
        """
        return self._select_batch(
            "TB_EVENTO", columns=("ID_EVENTO", "NO_EVENTO"), order_by=_ORDEM_EVENTOS
        )
