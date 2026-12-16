"""Filtros do diretório de fiscais: leitura dos campos e aplicação."""

import unicodedata
from dataclasses import dataclass

from src.modules.events.models import DEFAULT_ROLE, GLOBAL_ROLES
from src.modules.fiscais.models import Fiscal


@dataclass(frozen=True)
class FiscalFilters:
    """Filtros da lista de fiscais.

    Args:
        search (str | None): Trecho do nome ou do e-mail, sem diferença de
            maiúsculas nem de acentos.
        department (str | None): Lotação exata.
        role (str | None): Uma chave de GLOBAL_ROLES, ou DEFAULT_ROLE para
            quem não tem perfil elevado.

    Returns:
        FiscalFilters: Filtros; os campos None não restringem a lista.
    """

    search: str | None = None
    department: str | None = None
    role: str | None = None

    @classmethod
    def parse(cls, *, search: str, department: str, role: str) -> "FiscalFilters":
        """Converte os campos recebidos do formulário de pesquisa.

        Args:
            search (str): Trecho do nome ou do e-mail, ou texto vazio.
            department (str): Lotação, ou texto vazio.
            role (str): Perfil; um valor desconhecido não filtra.

        Returns:
            FiscalFilters: Filtros válidos.
        """
        return cls(
            search=search.strip() or None,
            department=department.strip() or None,
            role=role if role in {DEFAULT_ROLE, *GLOBAL_ROLES} else None,
        )

    @property
    def is_applied(self) -> bool:
        """Indica se algum filtro foi informado.

        Args:
            None.

        Returns:
            bool: True quando há ao menos um filtro.
        """
        return any((self.search, self.department, self.role))

    def as_query(self) -> dict[str, str]:
        """Devolve os filtros informados, nos nomes dos parâmetros da URL.

        Args:
            None.

        Returns:
            dict[str, str]: `search`, `department` e `role`, só os preenchidos.
        """
        values = {
            "search": self.search,
            "department": self.department,
            "role": self.role,
        }
        return {key: value for key, value in values.items() if value}

    def apply(self, fiscais: list[Fiscal]) -> list[Fiscal]:
        """Mantém só os fiscais que atendem a todos os filtros.

        Args:
            fiscais (list[Fiscal]): Fiscais do diretório.

        Returns:
            list[Fiscal]: Fiscais que atendem aos filtros, na mesma ordem.
        """
        return [fiscal for fiscal in fiscais if self._is_match(fiscal)]

    @staticmethod
    def list_departments(fiscais: list[Fiscal]) -> list[str]:
        """Lista as lotações dos fiscais, para as opções do filtro.

        Args:
            fiscais (list[Fiscal]): Fiscais do diretório.

        Returns:
            list[str]: Lotações sem repetição, em ordem alfabética.
        """
        return sorted({fiscal.department for fiscal in fiscais if fiscal.department})

    def _is_match(self, fiscal: Fiscal) -> bool:
        """Indica se um fiscal atende aos filtros.

        Args:
            fiscal (Fiscal): Fiscal do diretório.

        Returns:
            bool: True quando o fiscal atende a todos os filtros.
        """
        if self.search:
            text = _comparable(f"{fiscal.name} {fiscal.email or ''}")
            if _comparable(self.search) not in text:
                return False
        if self.department and fiscal.department != self.department:
            return False
        if self.role == DEFAULT_ROLE:
            return not fiscal.roles
        return not self.role or self.role in fiscal.roles


def _comparable(text: str) -> str:
    """Prepara um texto para comparação sem maiúsculas nem acentos.

    Args:
        text (str): Texto digitado ou gravado, como "João".

    Returns:
        str: Texto comparável, como "joao".
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(
        char for char in decomposed if not unicodedata.combining(char)
    ).casefold()
