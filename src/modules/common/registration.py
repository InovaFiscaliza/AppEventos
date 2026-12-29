"""Base das operações de cadastro: conferência dos campos de texto e de lista."""

from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from psycopg import Error
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from src.infra.db_handler import DbRow
from src.modules.common.models import RegistrationError
from src.modules.common.municipality_handler import MunicipalityHandler

# Abertura do formulário aceita como DH_CRIACAO; fora disso vale o momento da gravação.
_MAX_FORM_AGE = timedelta(hours=12)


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
    # Mensagens das falhas do banco: valor repetido, vínculo inexistente e as demais.
    conflict_message = (
        "Um documento acabou de ser gravado em outro cadastro. "
        "Confira os dados e tente novamente."
    )
    stale_message = (
        "Um dos valores escolhidos não existe mais. "
        "Recarregue a página e tente novamente."
    )
    failure_message = "Não foi possível gravar no banco de dados."

    @contextmanager
    def _translate_db_error(self) -> Iterator[None]:
        """Traduz as falhas de gravação no erro do módulo, para o formulário.

        Args:
            None.

        Returns:
            Iterator[None]: Contexto da operação.

        Raises:
            RegistrationError: Se o banco rejeitar a gravação.
        """
        try:
            yield
        except UniqueViolation as error:
            raise self.error(self.conflict_message) from error
        except ForeignKeyViolation as error:
            raise self.error(self.stale_message) from error
        except Error as error:
            raise self.error(self.failure_message, unavailable=True) from error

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

    # --- Regras comuns aos registros do evento ---

    def _validate_ute(self, value: str, utes: list[DbRow]) -> int | None:
        """Aceita só uma UTE que vale no evento; não informar é permitido.

        Args:
            value (str): Campo `ute_id`.
            utes (list[DbRow]): UTEs do evento e do grupo (UteHandler.list_utes).

        Returns:
            int | None: ID_UTE, ou None se vazio.

        Raises:
            RegistrationError: Se a UTE não valer no evento.
        """
        if not value.strip():
            return None
        return int(
            self._choice(
                value.strip(),
                self._values(utes, "ID_UTE"),
                "A UTE escolhida não vale neste evento. Escolha outra.",
            )
        )

    def _validate_fiscais(
        self, values: list[str], team: Collection[int]
    ) -> tuple[int, ...]:
        """Exige ao menos um fiscal, todos da equipe do evento.

        Args:
            values (list[str]): IDs recebidos.
            team (Collection[int]): IDs da equipe do evento.

        Returns:
            tuple[int, ...]: IDs únicos em ordem crescente.

        Raises:
            RegistrationError: Se não houver fiscal ou algum não for da equipe.
        """
        try:
            ids = {int(value) for value in values}
        except ValueError as error:
            raise self.error("Um dos fiscais informados é inválido.") from error
        if not ids:
            raise self.error("Informe ao menos um fiscal envolvido.")
        if not ids <= set(team):
            raise self.error("Só fiscais da equipe do evento podem participar.")
        return tuple(sorted(ids))

    def _validate_municipality(
        self,
        value: str,
        municipalities: list[DbRow],
        handler: MunicipalityHandler,
        message: str,
    ) -> int:
        """Exige um município da UF do evento ou o identificado pelo ponto.

        A lista do formulário traz a UF do evento; o ponto marcado perto da
        divisa pode acrescentar um município de outra UF, que só precisa estar
        cadastrado.

        Args:
            value (str): CO_MUNICIPIO_IBGE recebido.
            municipalities (list[DbRow]): Municípios da UF do evento.
            handler (MunicipalityHandler): Handler para ler um município de
                outra UF.
            message (str): Mensagem para valor ausente ou não cadastrado.

        Returns:
            int: CO_MUNICIPIO_IBGE.

        Raises:
            RegistrationError: Se faltar ou não estiver cadastrado.
        """
        if not value.isdigit() or len(value) > 7:
            raise self.error(message)
        code = int(value)
        listed = {row["CO_MUNICIPIO_IBGE"] for row in municipalities}
        if code not in listed and handler.get_municipality(code) is None:
            raise self.error(message)
        return code

    @staticmethod
    def _parse_opened_at(value: str) -> datetime | None:
        """Usa o momento de abertura do formulário como DH_CRIACAO, se plausível.

        Args:
            value (str): Data e hora ISO 8601 com fuso, enviada pela página.

        Returns:
            datetime | None: O momento recebido, ou None (padrão do banco) se
                ausente, sem fuso, no futuro ou antigo demais.
        """
        try:
            opened = datetime.fromisoformat(value)
        except ValueError:
            return None
        if opened.tzinfo is None:
            return None
        now = datetime.now(opened.tzinfo)
        if not now - _MAX_FORM_AGE <= opened <= now + timedelta(minutes=1):
            return None
        return opened

    def _parse_coordinate(self, value: str, limit: int) -> Decimal:
        """Converte uma coordenada para a precisão das colunas NUMERIC(9, 6).

        Args:
            value (str): Coordenada em graus decimais.
            limit (int): Maior valor absoluto: 90 na latitude, 180 na longitude.

        Returns:
            Decimal: Coordenada com seis casas decimais.

        Raises:
            RegistrationError: Se o valor não for numérico ou exceder o limite.
        """
        try:
            coordinate = Decimal(value.strip())
        except InvalidOperation as error:
            raise self.error("Informe coordenadas válidas.") from error
        if not coordinate.is_finite() or abs(coordinate) > limit:
            raise self.error("Informe coordenadas válidas.")
        return coordinate.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
