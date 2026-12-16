"""Adapta a arte enviada (SVG, PNG ou JPG) ao padrão das etiquetas."""

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

import resvg_py
from PIL import Image, ImageOps

from src.modules.arts.models import ArtError

# O NGINX recusa corpos acima de 1 MiB; sobra espaço para o resto do formulário.
MAX_UPLOAD_BYTES = 1_000_000
_MAX_SIZE = (1060, 560)  # Nítido para a tela e a impressão; menor que 1 MiB em PNG.
_MAX_STORED_BYTES = 1_048_576  # O mesmo limite da coluna BI_ARTE.
_MAX_PIXELS = 40_000_000  # Um arquivo pequeno pode abrir em uma imagem gigante.
_MIN_SIDE = 60
_MAX_RATIO = 8  # Entre o lado maior e o menor.
_SVG_SIDE = 2000  # Lado maior do desenho do SVG, antes de tirar as margens.
_EMBEDDED_IMAGE = re.compile(r"\s*data:image/(png|jpe?g|gif|webp)[;,]", re.IGNORECASE)
_LENGTH = re.compile(r"\s*([0-9]*\.?[0-9]+)\s*(px|pt|pc|mm|cm|in)?\s*")
# Textos do SVG saem sempre em Rawline, a fonte da aplicação: o desenho não depende
# das fontes instaladas no servidor. Os TTF vêm dos WOFF2 de web/layout/static/fonts.
_FONTS = sorted(str(path) for path in (Path(__file__).parent / "fonts").glob("*.ttf"))


@dataclass(frozen=True)
class AdaptedArt:
    """Arte pronta para gravar.

    Args:
        content (bytes): Imagem em PNG.
        width (int): Largura em pixels.
        height (int): Altura em pixels.

    Returns:
        AdaptedArt: Arte no padrão da aplicação.
    """

    content: bytes
    width: int
    height: int


class LabelArtAdapter:
    """Converte a arte em PNG sem margens transparentes e de tamanho limitado.

    O SVG também vira PNG: assim nenhum script ou endereço externo do arquivo
    chega ao navegador de quem usa a etiqueta. A proporção da arte é mantida.

    Args:
        None.

    Returns:
        LabelArtAdapter: Conversor, sem estado próprio.
    """

    def adapt(self, content: bytes) -> AdaptedArt:
        """Converte o arquivo enviado.

        Args:
            content (bytes): Arquivo SVG, PNG ou JPG, identificado pelo conteúdo.

        Returns:
            AdaptedArt: Arte no padrão.

        Raises:
            ArtError: Se o arquivo não for uma imagem aceita, ou for grande,
                pequeno, comprido ou vazio demais.
        """
        if not content:
            raise ArtError("Escolha o arquivo da arte.")
        if len(content) > MAX_UPLOAD_BYTES:
            raise ArtError("O arquivo da arte deve ter até 1 MB.")
        if content.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
            content = self._render_svg(content)
        image = self._open(content)

        # Só a margem transparente sai: uma borda branca pode ser parte da arte.
        box = image.getchannel("A").getbbox()
        if box is None:
            raise ArtError("A arte está vazia.")
        image = image.crop(box)
        self._check_ratio(*image.size)
        if min(image.size) < _MIN_SIDE:
            raise ArtError(
                f"A arte é pequena demais: {image.width} × {image.height} pixels. "
                f"O menor lado deve ter ao menos {_MIN_SIDE}."
            )
        image.thumbnail(_MAX_SIZE, Image.Resampling.LANCZOS)

        data = self._to_png(image)
        if len(data) > _MAX_STORED_BYTES:
            # Arte com fotografia: 256 cores bastam no tamanho de uma etiqueta.
            data = self._to_png(image.quantize(method=Image.Quantize.FASTOCTREE))
        return AdaptedArt(data, image.width, image.height)

    @staticmethod
    def _open(content: bytes) -> Image.Image:
        """Abre um PNG ou JPG já na orientação correta.

        Args:
            content (bytes): Arquivo de imagem.

        Returns:
            Image.Image: Imagem em RGBA.

        Raises:
            ArtError: Se não for PNG ou JPG, ou tiver pixels demais.
        """
        try:
            with Image.open(BytesIO(content), formats=("PNG", "JPEG")) as image:
                if image.width * image.height > _MAX_PIXELS:
                    raise ArtError("A imagem da arte tem pixels demais.")
                return ImageOps.exif_transpose(image).convert("RGBA")
        except (
            OSError,
            SyntaxError,
            ValueError,
            Image.DecompressionBombError,
        ) as error:
            if isinstance(error, ArtError):
                raise
            raise ArtError(
                "Não foi possível ler a arte. Envie um arquivo SVG, PNG ou JPG."
            ) from error

    def _render_svg(self, content: bytes) -> bytes:
        """Desenha o SVG em PNG, sem ler nada fora do próprio arquivo.

        Args:
            content (bytes): Arquivo SVG.

        Returns:
            bytes: Desenho em PNG.

        Raises:
            ArtError: Se o SVG for inválido, não tiver dimensões ou usar
                imagens que não estejam dentro dele.
        """
        try:
            root = ElementTree.fromstring(content)
        except (ElementTree.ParseError, ValueError, LookupError) as error:
            raise ArtError("O arquivo SVG da arte está inválido.") from error
        if root.tag.rpartition("}")[2] != "svg":
            raise ArtError("O arquivo da arte não é um SVG.")
        self._remove_sample_number(root)
        for element in root.iter():
            for name, value in element.attrib.items():
                if (
                    name.rpartition("}")[2] == "href"
                    and element.tag.rpartition("}")[2] in ("image", "feImage", "use")
                    and not value.strip().startswith("#")
                    and not _EMBEDDED_IMAGE.match(value)
                ):
                    raise ArtError(
                        "O SVG usa uma imagem de fora do arquivo. "
                        "Incorpore-a ao SVG ou envie a arte em PNG."
                    )

        width, height = self._svg_size(root)
        self._check_ratio(width, height)
        # O tamanho fica só no viewBox, para o desenho sair sempre do mesmo tamanho.
        root.attrib.pop("width", None)
        root.attrib.pop("height", None)
        side = "width" if width >= height else "height"
        try:
            # Desenha a árvore conferida acima, e não o texto recebido.
            return resvg_py.svg_to_bytes(
                svg_string=ElementTree.tostring(root, encoding="unicode"),
                skip_system_fonts=True,
                font_files=_FONTS,
                font_family="Rawline",
                serif_family="Rawline",
                sans_serif_family="Rawline",
                monospace_family="Rawline",
                **{side: _SVG_SIDE},
            )
        except ValueError as error:
            raise ArtError("Não foi possível desenhar o SVG da arte.") from error

    @staticmethod
    def _remove_sample_number(root: ElementTree.Element) -> None:
        """Tira do SVG o número de exemplo, marcado com `data-numero`.

        A arte vai sem número: a aplicação escreve o de cada etiqueta.

        Args:
            root (ElementTree.Element): Elemento `<svg>`, alterado no lugar.

        Returns:
            None.
        """
        for parent in list(root.iter()):
            for child in list(parent):
                if "data-numero" in child.attrib:
                    parent.remove(child)

    @staticmethod
    def _svg_size(root: ElementTree.Element) -> tuple[float, float]:
        """Lê as dimensões do SVG e garante que ele tenha viewBox.

        Args:
            root (ElementTree.Element): Elemento `<svg>`; recebe o viewBox que
                faltar.

        Returns:
            tuple[float, float]: Largura e altura, em unidades do desenho.

        Raises:
            ArtError: Se não houver dimensões válidas.
        """
        try:
            if "viewBox" in root.attrib:
                parts = re.split(r"[\s,]+", root.attrib["viewBox"].strip())
                _, _, width, height = map(float, parts)
            else:
                matches = [
                    _LENGTH.fullmatch(root.get(name, ""))
                    for name in ("width", "height")
                ]
                width, height = (float(match[1]) for match in matches if match)
                root.set("viewBox", f"0 0 {width} {height}")
        except ValueError as error:
            raise ArtError("O SVG da arte não informa o seu tamanho.") from error
        if not (0 < width < float("inf") and 0 < height < float("inf")):
            raise ArtError("O SVG da arte não informa o seu tamanho.")
        return width, height

    @staticmethod
    def _check_ratio(width: float, height: float) -> None:
        """Recusa imagens compridas demais para uma etiqueta.

        Args:
            width (float): Largura.
            height (float): Altura.

        Returns:
            None.

        Raises:
            ArtError: Se um lado for mais de oito vezes o outro.
        """
        if max(width, height) > _MAX_RATIO * min(width, height):
            raise ArtError("A arte é comprida demais para uma etiqueta.")

    @staticmethod
    def _to_png(image: Image.Image) -> bytes:
        """Grava a imagem em PNG.

        Args:
            image (Image.Image): Imagem.

        Returns:
            bytes: Arquivo PNG, sem os metadados do original.
        """
        output = BytesIO()
        image.save(output, "PNG", optimize=True)
        return output.getvalue()
