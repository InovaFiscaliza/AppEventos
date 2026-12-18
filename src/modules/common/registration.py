"""Base das operações de cadastro: conferência dos campos de texto e de lista."""

from collections.abc import Collection

from src.infra.db_handler import DbRow
from src.modules.common.models import RegistrationError


class Registration:
    """Confere os campos recebidos e levanta o erro do módulo que chamou.

    As operações de cadastro (`<módulo>_registration.py`) herdam esta classe
    e definem `error` com a própria exceção, como TaggingError.

    Args:
        None.

    Returns:
        Registration: Regras de campo, sem estado além do tipo de erro.
    """

    error: type[RegistrationError] = RegistrationError

    # --- Regras de campo ---

    def _required(self, value: str, message: str, limit: int) -> str:
        """Exige um texto preenchido dentro do limite da coluna.

        Args:
            value (str): Valor recebido.
            message (str): Mensagem para o campo vazio.
            limit (int): Tamanho máximo.

        Returns:
            str: Texto sem espaços nas pontas.

        Raises:
            RegistrationError: Se estiver vazio ou longo demais.
        """
        text = value.strip()
        if not text:
            raise self.error(message)
        if len(text) > limit:
            raise self.error(f"{message.rstrip('.')} com até {limit} caracteres.")
        return text

    def _optional(self, value: str, label: str, limit: int) -> str | None:
        """Aceita um texto opcional dentro do limite da coluna.

        Args:
            value (str): Valor recebido.
            label (str): Nome do campo na mensagem.
            limit (int): Tamanho máximo.

        Returns:
            str | None: Texto sem espaços nas pontas, ou None se vazio.

        Raises:
            RegistrationError: Se for longo demais.
        """
        text = value.strip()
        if len(text) > limit:
            raise self.error(f"{label} deve ter até {limit} caracteres.")
        return text or None

    def _choice(self, value: str, allowed: Collection[str], message: str) -> str:
        """Exige um valor da lista apresentada no formulário.

        Args:
            value (str): Valor recebido.
            allowed (Collection[str]): Valores aceitos.
            message (str): Mensagem para valor ausente ou desconhecido.

        Returns:
            str: O valor recebido.

        Raises:
            RegistrationError: Se o valor não estiver na lista.
        """
        if value not in allowed:
            raise self.error(message)
        return value

    @staticmethod
    def _values(rows: list[DbRow], column: str) -> set[str]:
        """Lista os valores válidos de uma lista do formulário.

        Args:
            rows (list[DbRow]): Linhas lidas pelo handler do módulo.
            column (str): Coluna enviada pelo formulário, como `CO_LICENCA`.

        Returns:
            set[str]: Valores como texto, para comparar com o formulário.
        """
        return {str(row[column]) for row in rows}
