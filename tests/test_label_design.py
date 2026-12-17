"""Testes dos modelos de etiqueta da aplicação."""

from xml.etree import ElementTree

import pytest
from pydantic import ValidationError

from src.modules.arts.label_design import LAYOUTS, LabelDesign
from src.modules.arts.label_identity import LabelIdentity
from src.web.layout.rendering import _templates

BLUE = "#0150AE"


def draw(model: str, text: str = "", code: str | None = "SAL") -> str:
    """Desenha o modelo pelo mesmo caminho das telas e confere o XML."""
    design = LabelDesign(model=model, color=BLUE, text=text)
    art = LabelIdentity(source="design", design=design).build_art(b"")
    macro = _templates.env.get_template("events/label_svg.html").module.label_svg
    drawing = str(macro(code, None, "10600", False, art)).strip()
    ElementTree.fromstring(drawing)
    return drawing


@pytest.mark.parametrize("model", list(LAYOUTS))
def test_model_is_drawn_with_color_text_and_number(model: str) -> None:
    """Sem texto, o modelo mostra o prefixo da faixa; com texto, só ele."""
    drawing = draw(model)
    assert BLUE in drawing and ">SAL</text>" in drawing and ">10600</text>" in drawing
    assert "<image" not in drawing
    drawing = draw(model, "<b>&")
    assert "&lt;b&gt;&amp;" in drawing and ">SAL<" not in drawing
    draw(model, code=None)


@pytest.mark.parametrize(
    "change", [{"model": "x"}, {"color": "red"}, {"text": "x" * 31}, {"script": "x"}]
)
def test_invalid_design_is_refused(change: dict) -> None:
    """Modelo, cor, tamanho do texto e campos desconhecidos são conferidos."""
    with pytest.raises(ValidationError):
        LabelDesign.model_validate({"model": "side", "color": BLUE, **change})
