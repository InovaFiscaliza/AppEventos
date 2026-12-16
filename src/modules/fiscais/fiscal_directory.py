"""Diretório de fiscais: leitura e troca dos perfis Administrador e Desenvolvedor."""

import logging
from collections import defaultdict
from contextlib import closing
from typing import cast

from psycopg import Error

from src.modules.events.models import GLOBAL_ROLES
from src.modules.fiscais.fiscal_handler import FiscalHandler
from src.modules.fiscais.models import Fiscal, FiscalRolesError

logger = logging.getLogger(__name__)


class FiscalDirectory:
    """Lista os fiscais e altera os papéis globais de cada um.

    Quem pode abrir o diretório é conferido pela rota; aqui ficam as regras
    da troca de perfis.

    Args:
        None.

    Returns:
        FiscalDirectory: Operações do diretório, sem estado próprio.
    """

    # --- Leitura ---

    def list_fiscais(self) -> list[Fiscal]:
        """Lista todos os fiscais com os papéis globais ativos.

        Args:
            None.

        Returns:
            list[Fiscal]: Fiscais em ordem alfabética.

        Raises:
            psycopg.Error: Se a consulta falhar.
        """
        with closing(FiscalHandler()) as handler:
            rows, role_rows = handler.list_directory()
        roles: dict[int, set[str]] = defaultdict(set)
        for row in role_rows:
            roles[cast(int, row["ID_FISCAL"])].add(cast(str, row["NA_ROLE"]))
        return [
            Fiscal.from_row(row, roles[cast(int, row["ID_FISCAL"])]) for row in rows
        ]

    # --- Perfis ---

    def update_roles(self, editor_id: int, fiscal_id: int, roles: list[str]) -> str:
        """Deixa ativos só os perfis elevados escolhidos para o fiscal.

        Ninguém altera os próprios perfis: assim um administrador não perde o
        acesso por engano, e o último administrador não some do sistema.

        Args:
            editor_id (int): Fiscal da sessão, que pede a troca.
            fiscal_id (int): Fiscal cujos perfis mudam.
            roles (list[str]): Chaves de GLOBAL_ROLES marcadas. Vazia deixa o
                fiscal só com o acesso convencional.

        Returns:
            str: Nome do fiscal alterado.

        Raises:
            FiscalRolesError: Se o perfil for desconhecido, o fiscal for o
                próprio editor ou não existir, ou se o banco falhar
                (`unavailable`).
        """
        if unknown := set(roles) - GLOBAL_ROLES.keys():
            raise FiscalRolesError(
                f"Perfil desconhecido: {', '.join(sorted(unknown))}."
            )
        if editor_id == fiscal_id:
            raise FiscalRolesError(
                "Seus próprios perfis só podem ser alterados por outro "
                "administrador ou desenvolvedor."
            )
        try:
            with closing(FiscalHandler()) as handler:
                name = handler.update_roles(fiscal_id, set(roles))
        except Error as error:
            logger.exception("Falha ao gravar os perfis do fiscal.")
            raise FiscalRolesError(
                "Não foi possível gravar os perfis.", unavailable=True
            ) from error
        if name is None:
            raise FiscalRolesError("O fiscal não foi encontrado.")
        return name
