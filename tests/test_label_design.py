"""Testes dos modelos de etiqueta da aplicação."""

import pytest
from pydantic import ValidationError

from src.modules.arts.label_design import LabelDesign

BLUE = "#0150AE"


@pytest.mark.parametrize(
    "change", [{"model": "x"}, {"color": "red"}, {"text": "x" * 31}, {"script": "x"}]
)
def test_invalid_design_is_refused(change: dict) -> None:
    """Modelo, cor, tamanho do texto e campos desconhecidos são conferidos."""
    with pytest.raises(ValidationError):
        LabelDesign.model_validate({"model": "side", "color": BLUE, **change})
