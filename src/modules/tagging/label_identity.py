"""Aparência das etiquetas escolhida nos formulários: genérica, modelo ou arquivo."""

from dataclasses import replace
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.modules.tagging.label_art_adapter import LabelArtAdapter
from src.modules.tagging.label_design import Color, LabelDesign
from src.modules.tagging.models import LabelArt, TaggingError

_Percent = Annotated[float, Field(ge=0, le=100)]


class LabelNumber(BaseModel):
    """Lugar do número na arte enviada, em porcentagens dela.

    Args:
        x (float): Centro do número, em % da largura.
        y (float): Centro do número, em % da altura.
        size (float): Tamanho da letra, em % da altura.
        color (str): Cor (`#RRGGBB`).

    Returns:
        LabelNumber: Posição validada. Sem argumentos, o centro.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    x: _Percent = 50
    y: _Percent = 50
    size: Annotated[float, Field(ge=5, le=100)] = 25
    color: Color = "#000000"


class LabelIdentity(BaseModel):
    """Escolha feita no formulário, recebida em JSON num campo oculto.

    Args:
        source (str): `generic` (desenho neutro da aplicação), `design` (modelo
            com cor e texto) ou `image` (arquivo enviado).
        number (LabelNumber): Lugar do número; só vale com `image`.
        design (LabelDesign | None): Modelo escolhido; só vale com `design`.

    Returns:
        LabelIdentity: Escolha validada.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: Literal["generic", "image", "design"] = "generic"
    number: LabelNumber = LabelNumber()
    design: LabelDesign | None = None

    @classmethod
    def parse(cls, text: str) -> "LabelIdentity":
        """Lê o campo do formulário.

        Args:
            text (str): JSON montado pela tela, ou vazio para a genérica.

        Returns:
            LabelIdentity: Escolha validada.

        Raises:
            TaggingError: Se o JSON tiver um valor fora dos limites.
        """
        if not text.strip():
            return cls()
        try:
            return cls.model_validate_json(text)
        except ValidationError as error:
            raise TaggingError(
                "A aparência da etiqueta tem um valor inválido. Confira os campos."
            ) from error

    @classmethod
    def from_art(cls, art: LabelArt | None) -> "LabelIdentity":
        """Monta a escolha que corresponde a uma arte gravada, para editá-la.

        Args:
            art (LabelArt | None): Arte do lote, ou None na genérica.

        Returns:
            LabelIdentity: Escolha equivalente.
        """
        if art is None:
            return cls()
        if art.design is not None:
            return cls(source="design", design=art.design)
        return cls(
            source="image",
            number=LabelNumber(
                x=float(art.x), y=float(art.y), size=float(art.size), color=art.color
            ),
        )

    def build_art(
        self, content: bytes, current: LabelArt | None = None
    ) -> LabelArt | None:
        """Monta a arte a gravar.

        Args:
            content (bytes): Arquivo enviado, ou vazio. Só vale com `image`.
            current (LabelArt | None): Arte em uso. Sem arquivo novo, a imagem
                dela é mantida e só o número muda de lugar.

        Returns:
            LabelArt | None: Arte nova (sem `id`) ou a atual com outra posição;
                None na genérica.

        Raises:
            TaggingError: Se faltar o arquivo ou o modelo, ou o arquivo for
                recusado.
        """
        if self.source == "generic":
            return None
        if self.source == "design":
            if self.design is None:
                raise TaggingError("Escolha o modelo da etiqueta.")
            layout = self.design.layout
            return LabelArt(
                width=layout.width,
                height=layout.height,
                x=Decimal(layout.x),
                y=Decimal(layout.y),
                size=Decimal(layout.size),
                color=layout.color,
                design=self.design,
            )
        x, y, size = (
            Decimal(str(value)).quantize(Decimal("0.01"))
            for value in (self.number.x, self.number.y, self.number.size)
        )
        position = LabelArt(x=x, y=y, size=size, color=self.number.color)
        if not content and current is not None and current.design is None:
            return replace(
                position, width=current.width, height=current.height, id=current.id
            )
        adapted = LabelArtAdapter().adapt(content)
        return replace(
            position,
            width=adapted.width,
            height=adapted.height,
            content=adapted.content,
        )
