"""Compara uma frequência com as autorizadas pelas UTEs do evento.

Só informa o que há de autorizado; quem decide se a emissão é regular é o
fiscal, porque o ato também limita entidade, local e potência.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from src.infra.db_handler import DbRow


@dataclass(frozen=True)
class AuthorizedFrequency:
    """Uma frequência autorizada que se sobrepõe à procurada.

    Args:
        ute (DbRow): UTE lida por UteHandler.list_utes.
        station (DbRow): Estação dona da frequência.
        frequency_mhz (Decimal): Frequência central autorizada.
        bandwidth_khz (Decimal): Largura autorizada.
        is_in_period (bool | None): Se a data procurada está no período; None
            sem data.
        is_same_municipality (bool | None): Se o município é o procurado; None
            quando um dos dois não é conhecido.

    Returns:
        AuthorizedFrequency: Correspondência a mostrar ao fiscal.
    """

    ute: DbRow
    station: DbRow
    frequency_mhz: Decimal
    bandwidth_khz: Decimal
    is_in_period: bool | None = None
    is_same_municipality: bool | None = None


def find_authorized(
    utes: list[DbRow],
    frequency_mhz: Decimal,
    bandwidth_khz: Decimal = Decimal(0),
    on_date: date | None = None,
    municipality_code: int | None = None,
) -> list[AuthorizedFrequency]:
    """Procura as frequências autorizadas cuja faixa encosta na procurada.

    Data e município diferentes não eliminam a correspondência, só a marcam:
    o fiscal precisa ver que a frequência é de alguém, mesmo fora do prazo.

    Args:
        utes (list[DbRow]): UTEs lidas por UteHandler.list_utes.
        frequency_mhz (Decimal): Frequência central procurada.
        bandwidth_khz (Decimal): Largura da emissão; zero procura só o ponto.
        on_date (date | None): Dia da emissão.
        municipality_code (int | None): CO_MUNICIPIO_IBGE da emissão.

    Returns:
        list[AuthorizedFrequency]: As válidas no dia e no município primeiro;
            depois, as mais próximas da frequência procurada.
    """
    found = []
    for ute in utes:
        for station in ute["ESTACOES"]:
            code = station["CO_MUNICIPIO_IBGE"]
            for row in station["FREQUENCIAS"]:
                distance = abs(row["VR_FREQUENCIA_MHZ"] - frequency_mhz) * 1000
                # Metade de cada largura, em kHz: além disso as faixas não se tocam.
                if distance > (row["VR_BW_KHZ"] + bandwidth_khz) / 2:
                    continue
                found.append(
                    AuthorizedFrequency(
                        ute,
                        station,
                        row["VR_FREQUENCIA_MHZ"],
                        row["VR_BW_KHZ"],
                        is_in_period=(
                            ute["DT_INICIO"] <= on_date <= ute["DT_FIM"]
                            if on_date
                            else None
                        ),
                        is_same_municipality=(
                            code == municipality_code
                            if code and municipality_code
                            else None
                        ),
                    )
                )
    return sorted(
        found,
        key=lambda item: (
            item.is_in_period is False,
            item.is_same_municipality is False,
            abs(item.frequency_mhz - frequency_mhz),
            item.ute["ID_UTE"],
            item.station["NU_ESTACAO"],
        ),
    )
