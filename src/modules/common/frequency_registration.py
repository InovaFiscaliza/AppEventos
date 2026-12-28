"""Valida as frequências emitidas informadas num formulário de registro."""

from decimal import Decimal, InvalidOperation

from src.infra.db_handler import DbRow
from src.modules.common.models import EmittedFrequency, RegistrationError
from src.modules.common.registration import Registration


class FrequencyRegistration(Registration):
    """Aplica as regras das frequências emitidas (TB_FREQ_EMITIDA).

    Serve a qualquer registro com frequências (teste e etiquetagem, emissão
    suspeita, incidente): levanta o erro do módulo que a criou.

    Args:
        error (type[RegistrationError]): Exceção do módulo, como TaggingError.

    Returns:
        FrequencyRegistration: Regras das frequências, sem estado além do tipo
            de erro.
    """

    def __init__(self, error: type[RegistrationError] = RegistrationError) -> None:
        self.error = error

    def validate(
        self,
        frequencies_mhz: list[str],
        bandwidths_khz: list[str],
        application_type_ids: list[str],
        application_types: list[DbRow],
    ) -> tuple[EmittedFrequency, ...]:
        """Confere as frequências, montadas a partir das três listas paralelas.

        Args:
            frequencies_mhz (list[str]): Frequências em MHz, como digitadas.
            bandwidths_khz (list[str]): Larguras de banda em kHz.
            application_type_ids (list[str]): Tipos de aplicação escolhidos.
            application_types (list[DbRow]): Tipos válidos
                (FrequencyHandler.list_application_types).

        Returns:
            tuple[EmittedFrequency, ...]: Frequências sem repetição de
                frequência e largura.

        Raises:
            RegistrationError: Se as listas não andarem juntas ou um valor for
                inválido, com o tipo de `error`.
        """
        rows = (frequencies_mhz, bandwidths_khz, application_type_ids)
        if len({len(values) for values in rows}) != 1:
            raise self.error(
                "As emissões de RF chegaram incompletas. Adicione-as novamente."
            )
        allowed = self._values(application_types, "ID_TIPO_APLICACAO")
        frequencies: list[EmittedFrequency] = []
        for frequency, bandwidth, application_type_id in zip(*rows):
            emission = EmittedFrequency(
                frequency_mhz=self._parse_measure(
                    frequency, "Informe a frequência em MHz, maior que zero."
                ),
                bandwidth_khz=self._parse_measure(
                    bandwidth, "Informe a largura de banda em kHz, maior que zero."
                ),
                application_type_id=int(
                    self._choice(
                        application_type_id,
                        allowed,
                        "Escolha o tipo de aplicação de cada emissão.",
                    )
                ),
            )
            if any(
                (item.frequency_mhz, item.bandwidth_khz)
                == (emission.frequency_mhz, emission.bandwidth_khz)
                for item in frequencies
            ):
                raise self.error(
                    f"A emissão de {emission.frequency_mhz} MHz foi informada "
                    "duas vezes."
                )
            frequencies.append(emission)
        return tuple(frequencies)

    def _parse_measure(self, value: str, message: str) -> Decimal:
        """Converte uma medida positiva, sem limite de casas decimais.

        Vale para a frequência (MHz) e a largura de banda (kHz), ambas NUMERIC.

        Args:
            value (str): Valor recebido, com ponto ou vírgula decimal.
            message (str): Mensagem para valor inválido.

        Returns:
            Decimal: Valor maior que zero.

        Raises:
            RegistrationError: Se o valor for inválido.
        """
        try:
            number = Decimal(value.strip().replace(",", "."))
        except InvalidOperation as error:
            raise self.error(message) from error
        if not number.is_finite() or number <= 0:
            raise self.error(message)
        return number
