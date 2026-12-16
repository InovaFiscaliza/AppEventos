"""Tipos da aparência das etiquetas: a arte gravada e o erro do módulo."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import ClassVar

from psycopg.types.json import Jsonb

from src.infra.db_handler import DbRow
from src.modules.arts.label_design import LabelDesign


class ArtError(ValueError):
    """Indica por que a arte da etiqueta foi recusada.

    Args:
        message (str): Motivo, exibido ao usuário.

    Returns:
        ArtError: Erro para reapresentar no formulário.
    """


@dataclass(frozen=True)
class LabelArt:
    """Arte de uma etiqueta e o lugar do número nela (TB_ETIQUETA_ARTE).

    A imagem não vem junto: é lida só por quem a entrega ao navegador.

    Args:
        width (int): NU_LARGURA, em pixels.
        height (int): NU_ALTURA, em pixels.
        x (Decimal): VR_NUMERO_X, centro do número em % da largura.
        y (Decimal): VR_NUMERO_Y, centro do número em % da altura.
        size (Decimal): VR_NUMERO_ALTURA, tamanho da letra em % da altura.
        color (str): CO_COR_NUMERO.
        id (int | None): ID_ARTE_ETIQUETA; None antes de gravar.
        design (LabelDesign | None): Modelo, cor e texto; None na arte enviada em
            arquivo.
        content (bytes | None): Imagem PNG da arte nova enviada em arquivo.
            Fica None na leitura.

    Returns:
        LabelArt: Arte tipada. Sem argumentos, o número fica no centro.
    """

    TABLE: ClassVar[str] = "TB_ETIQUETA_ARTE"
    COLUMNS: ClassVar[tuple[str, ...]] = (
        "ID_ARTE_ETIQUETA",
        "NU_LARGURA",
        "NU_ALTURA",
        "VR_NUMERO_X",
        "VR_NUMERO_Y",
        "VR_NUMERO_ALTURA",
        "CO_COR_NUMERO",
        "TX_DESENHO",
    )

    width: int = 0
    height: int = 0
    x: Decimal = Decimal(50)
    y: Decimal = Decimal(50)
    size: Decimal = Decimal(25)
    color: str = "#000000"
    id: int | None = None
    design: LabelDesign | None = None
    content: bytes | None = field(default=None, repr=False)

    @classmethod
    def from_row(cls, row: DbRow) -> "LabelArt":
        """Converte uma linha de TB_ETIQUETA_ARTE.

        Args:
            row (DbRow): Colunas de COLUMNS.

        Returns:
            LabelArt: Arte tipada.
        """
        design = row["TX_DESENHO"]
        return cls(
            width=row["NU_LARGURA"],
            height=row["NU_ALTURA"],
            x=row["VR_NUMERO_X"],
            y=row["VR_NUMERO_Y"],
            size=row["VR_NUMERO_ALTURA"],
            color=row["CO_COR_NUMERO"],
            id=row["ID_ARTE_ETIQUETA"],
            design=None if design is None else LabelDesign.model_validate(design),
        )

    def columns(self) -> dict[str, object]:
        """Monta as colunas de uma arte nova.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores, com a imagem ou o modelo.
        """
        return {
            "BI_ARTE": self.content,
            "TX_DESENHO": None
            if self.design is None
            else Jsonb(self.design.model_dump(mode="json")),
            "NU_LARGURA": self.width,
            "NU_ALTURA": self.height,
            **self.position_columns(),
        }

    def position_columns(self) -> dict[str, object]:
        """Monta as colunas do número, que mudam sem trocar a imagem.

        Args:
            None.

        Returns:
            dict[str, object]: Colunas e valores.
        """
        return {
            "VR_NUMERO_X": self.x,
            "VR_NUMERO_Y": self.y,
            "VR_NUMERO_ALTURA": self.size,
            "CO_COR_NUMERO": self.color,
        }
