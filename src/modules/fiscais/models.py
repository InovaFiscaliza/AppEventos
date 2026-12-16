"""Tipos do diretório de fiscais: o fiscal listado e o erro da troca de perfis."""

from collections.abc import Collection
from dataclasses import dataclass
from typing import cast

from src.infra.db_handler import DbRow


@dataclass(frozen=True)
class Fiscal:
    """Fiscal do diretório, com os papéis globais ativos.

    Args:
        id (int): ID_FISCAL.
        name (str): NO_FISCAL.
        email (str | None): NA_FISCAL_EMAIL; None no cadastro mínimo, que só
            tem o nome vindo do eFiscaliza.
        job_title (str | None): NA_JOB_TITLE.
        department (str | None): NA_DEPARTMENT, a sigla da lotação.
        location (str | None): NA_LOCATION.
        roles (frozenset[str]): Papéis ativos em TB_FISCAL_ROLE, pelo nome em
            TB_ROLES ("admin", "developer").

    Returns:
        Fiscal: Fiscal pronto para exibir e filtrar.
    """

    id: int
    name: str
    email: str | None
    job_title: str | None
    department: str | None
    location: str | None
    roles: frozenset[str]

    @classmethod
    def from_row(cls, row: DbRow, roles: Collection[str]) -> "Fiscal":
        """Monta o fiscal a partir da linha de TB_FISCAL.

        Args:
            row (DbRow): Linha lida por FiscalHandler.list_directory.
            roles (Collection[str]): Papéis ativos do fiscal.

        Returns:
            Fiscal: Fiscal com os papéis.
        """
        return cls(
            id=cast(int, row["ID_FISCAL"]),
            name=cast(str, row["NO_FISCAL"]),
            email=cast(str | None, row["NA_FISCAL_EMAIL"]),
            job_title=cast(str | None, row["NA_JOB_TITLE"]),
            department=cast(str | None, row["NA_DEPARTMENT"]),
            location=cast(str | None, row["NA_LOCATION"]),
            roles=frozenset(roles),
        )


class FiscalRolesError(ValueError):
    """Indica por que os perfis do fiscal não foram alterados.

    Args:
        message (str): Motivo da falha, exibido ao usuário.
        unavailable (bool): True quando o banco falhou e False quando o pedido
            foi recusado.

    Returns:
        FiscalRolesError: Erro com o motivo.
    """

    def __init__(self, message: str, *, unavailable: bool = False) -> None:
        super().__init__(message)
        self.unavailable = unavailable
