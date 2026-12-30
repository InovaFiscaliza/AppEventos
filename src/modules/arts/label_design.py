"""Etiqueta feita a partir de um modelo da aplicação (TX_DESENHO)."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

# Cores no formato exigido pelo banco nas outras colunas de cor.
Color = Annotated[str, StringConstraints(to_upper=True, pattern=r"^#[0-9A-Fa-f]{6}$")]


@dataclass(frozen=True)
class LabelLayout:
    """Tamanho de um modelo e lugar do número nele.

    Args:
        width (int): Largura do desenho.
        height (int): Altura do desenho.
        x (int): Centro do número, em % da largura.
        y (int): Centro do número, em % da altura.
        size (int): Tamanho da letra, em % da altura.
        color (str): Cor do número.

    Returns:
        LabelLayout: Medidas do modelo.
    """

    width: int
    height: int
    x: int
    y: int
    size: int
    color: str


# As medidas seguem a proporção de 2,5 × 1,8 cm e, no modelo largo, 5,0 × 1,8 cm. O
# resto do desenho está em web/events/templates/partials/label_svg.html.
LAYOUTS = {
    "side": LabelLayout(122, 70, 35, 18, 19, "#FFFFFF"),
    "top": LabelLayout(122, 70, 50, 66, 30, "#1F2933"),
    "wide": LabelLayout(264, 70, 19, 18, 19, "#FFFFFF"),
}


class LabelDesign(BaseModel):
    """Modelo escolhido, com a cor e o texto, gravado em JSON em TX_DESENHO.

    Args:
        model (str): `side` (cor à esquerda e texto na vertical), `top` (tarja em
            cima) ou `wide` (larga, toda colorida).
        color (str): Cor (`#RRGGBB`).
        text (str): Texto impresso; vazio usa o prefixo de cada faixa.

    Returns:
        LabelDesign: Escolha validada.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: Literal["side", "top", "wide"]
    color: Color
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=30)] = ""

    @property
    def layout(self) -> LabelLayout:
        """Medidas do modelo escolhido.

        Args:
            None.

        Returns:
            LabelLayout: Tamanho da etiqueta e lugar do número.
        """
        return LAYOUTS[self.model]
