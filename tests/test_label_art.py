"""Testes da arte das etiquetas: adaptação do arquivo, página e desenho."""

import json
from contextlib import nullcontext
from dataclasses import replace
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from html_page import HtmlPage
from PIL import Image
from psycopg import OperationalError

from src.modules.arts.label_art_adapter import MAX_UPLOAD_BYTES, LabelArtAdapter
from src.modules.arts.label_design import LabelDesign
from src.modules.arts.label_identity import LabelIdentity
from src.modules.arts.models import ArtError, LabelArt
from src.modules.events.event_handler import EventHandler
from src.modules.tagging.label_batch_handler import LabelBatchHandler
from src.modules.tagging.models import LabelBatch
from src.web.layout.rendering import _templates

URL = "/consulta/evento/5/lotes/1/arte"
ART = LabelArt(400, 200, Decimal(25), Decimal(50), Decimal(20), "#FFFFFF", id=8)
FIRST = LabelBatch(3, 5, "UM_LOCAL", 1, 500, "SAL", id=1)
SECOND = LabelBatch(3, 5, "UM_LOCAL", 731, 731, "SAL", id=2)
OTHER_CODE = LabelBatch(3, 5, "UM_LOCAL", 800, 900, "RIO", id=3)
OTHER_EVENT = LabelBatch(3, 6, "UM_LOCAL", 901, 950, "SAL", id=4)
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {}">{}</svg>'


def image_file(
    mode: str = "RGB", size: tuple[int, int] = (400, 200), kind: str = "PNG"
) -> bytes:
    """Gera uma imagem lisa no formato pedido."""
    output = BytesIO()
    Image.new(mode, size, "red" if mode == "RGB" else None).save(output, kind)
    return output.getvalue()


# --- Adaptação ---


def test_svg_becomes_png_without_transparent_margins() -> None:
    """O SVG vira PNG, recortado no desenho e com a proporção mantida."""
    content = SVG.format("400 400", '<rect x="100" y="100" width="200" height="100"/>')
    art = LabelArtAdapter().adapt(content.encode())

    image = Image.open(BytesIO(art.content))
    assert image.format == "PNG" and image.size == (art.width, art.height)
    assert art.width <= 1060 and art.width / art.height == pytest.approx(2, rel=0.02)


@pytest.mark.parametrize(
    ("content", "size"),
    [
        (image_file(size=(2120, 1000)), (1060, 500)),
        (image_file(kind="JPEG"), (400, 200)),
        (image_file("CMYK", kind="JPEG"), (400, 200)),
    ],
)
def test_bitmap_is_fitted_without_enlarging(content: bytes, size: tuple) -> None:
    """PNG e JPG grandes são reduzidos; os pequenos ficam como estão."""
    art = LabelArtAdapter().adapt(content)
    assert (art.width, art.height) == size


def test_detailed_art_fits_the_database_limit() -> None:
    """Arte com muitos detalhes é gravada com menos cores, abaixo de 1 MiB."""
    noise = Image.effect_noise((1000, 560), 90)
    output = BytesIO()
    channels = (noise, noise.rotate(90), noise.rotate(180))
    Image.merge("RGB", channels).save(output, "JPEG", quality=80)
    assert len(LabelArtAdapter().adapt(output.getvalue()).content) <= 1_048_576


def test_svg_does_not_read_server_files(tmp_path: Path) -> None:
    """Nem pelo endereço direto nem por entidade o SVG alcança outro arquivo."""
    secret = tmp_path / "x.png"
    secret.write_bytes(image_file())
    for prefix, href in (
        ("", str(secret)),
        ("", "https://example.test/x.png"),
        (f'<!DOCTYPE svg [<!ENTITY a "{secret}">]>', "&a;"),
        ("", "data:image/svg+xml;base64,AAAA"),
    ):
        content = prefix + SVG.format("9 9", f'<image href="{href}"/>')
        with pytest.raises(ArtError, match="fora do arquivo"):
            LabelArtAdapter().adapt(content.encode())


def test_svg_text_is_drawn_in_rawline() -> None:
    """Texto do SVG sai com a fonte da aplicação, sem depender do servidor."""
    content = SVG.format("120 60", '<text x="10" y="40" font-size="30">SAL</text>')
    art = LabelArtAdapter().adapt(content.encode())
    assert art.width > art.height > 0


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "Escolha o arquivo"),
        (b"x" * (MAX_UPLOAD_BYTES + 1), "até 1 MB"),
        (b"%PDF-1.7", "SVG, PNG ou JPG"),
        (image_file()[:60], "SVG, PNG ou JPG"),
        (b"<html></html>", "não é um SVG"),
        (b"<svg", "inválido"),
        (b"<svg/>", "não informa o seu tamanho"),
        (SVG.format("0 9", "").encode(), "não informa o seu tamanho"),
        (SVG.format("9 900", "").encode(), "comprida demais"),
        (SVG.format("9 9", "").encode(), "está vazia"),
        (SVG.format("90 90", '<text data-numero="">00001</text>').encode(), "vazia"),
        (image_file(size=(50, 50)), "pequena demais"),
    ],
)
def test_bad_file_is_refused(content: bytes, message: str) -> None:
    """A mensagem diz o que corrigir no arquivo."""
    with pytest.raises(ArtError, match=message):
        LabelArtAdapter().adapt(content)


# --- Página ---


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Substitui as gravações da arte, aceitas por padrão."""
    mocks = {
        name: Mock(return_value=True) for name in ("replace_art", "move_art_number")
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(LabelBatchHandler, name, mock)
    return mocks


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch, sign_in, writes: dict):
    """Cria um cliente no modo e com a arte pedidos, sem acessar o banco."""
    event = {"ID_EVENTO": 5, "ID_GRUPO_EVENTO": 3, "IC_ATIVO": 1}
    monkeypatch.setattr(EventHandler, "get_event", lambda *_: event)

    def _login(role: str = "admin", art: LabelArt | None = ART) -> TestClient:
        batches = [replace(FIRST, art=art), SECOND, OTHER_CODE, OTHER_EVENT]
        monkeypatch.setattr(LabelBatchHandler, "list_batches", lambda *_: batches)
        return sign_in(role, {5: True})

    return _login


def chosen(page: str) -> tuple[str, str]:
    """Origem da aparência no formulário e se o JavaScript sabe que há imagem."""
    shown = HtmlPage(page)
    (identity,) = shown.fields["label_identity"]
    (has_image,) = shown.data_values("data-tem-imagem")
    return json.loads(identity)["source"], has_image


def test_page_shows_art_and_batches_of_same_model(login) -> None:
    """A página diz em que outros lotes a arte vale e traz a escolha atual."""
    page = login().get(URL).text
    # O desenho atual usa a imagem gravada.
    assert "/consulta/etiquetas/arte/8" in page
    assert "00731 a 00731" in page
    assert "00800" not in page and "00901" not in page
    assert chosen(page) == ("image", "true")

    assert chosen(login(art=None).get(URL).text) == ("generic", "false")


NUMBER = {"x": 33.3333, "y": 20, "size": 18.5, "color": "#ffcc00"}
MOVED = LabelArt(0, 0, Decimal("33.33"), Decimal("20.00"), Decimal("18.50"), "#FFCC00")


def identity(source: str, **values: object) -> dict[str, str]:
    """Monta o campo oculto da aparência, como a tela o envia."""
    return {"label_identity": json.dumps({"source": source, **values})}


def test_upload_is_saved_with_number_position(login, writes) -> None:
    """O arquivo e o lugar do número são gravados juntos, em todo o modelo."""
    response = login(art=None).post(
        URL,
        data=identity("image", number=NUMBER),
        files={"label_image": ("a.png", image_file(size=(300, 100)))},
        follow_redirects=False,
    )
    assert response.status_code == 303
    # A arte é mudada no modo de edição do evento, para onde a página volta.
    assert response.headers["location"] == "../../../5?edit=1"
    ids, art = writes["replace_art"].call_args.args
    assert ids == [1, 2]
    assert art == replace(MOVED, width=300, height=100, content=art.content)
    assert art.content.startswith(b"\x89PNG")


def test_number_moves_without_sending_the_file_again(login, writes) -> None:
    """Sem arquivo novo, a imagem gravada é mantida."""
    login().post(URL, data=identity("image", number=NUMBER), follow_redirects=False)
    expected = replace(MOVED, width=400, height=200, id=8)
    writes["move_art_number"].assert_called_once_with([1, 2], expected)
    writes["replace_art"].assert_not_called()


def test_model_and_generic_labels(login, writes) -> None:
    """O modelo substitui a imagem; a padrão retira a arte."""
    design = {"model": "wide", "color": "#b3261e", "text": "NÃO USE"}
    login().post(URL, data=identity("design", design=design), follow_redirects=False)
    ids, art = writes["replace_art"].call_args.args
    assert ids == [1, 2]
    assert (art.width, art.height, art.id, art.content) == (264, 70, None, None)
    saved = LabelDesign(model="wide", color="#B3261E", text="NÃO USE")
    assert art.design == saved
    assert LabelIdentity.from_art(art) == LabelIdentity(source="design", design=saved)
    assert art.columns()["BI_ARTE"] is None

    login().post(URL, data=identity("generic"), follow_redirects=False)
    writes["replace_art"].assert_called_with([1, 2], None)


def test_refused_art_shows_reason(login, writes) -> None:
    """Sem arquivo, com arquivo ou valor inválido, nada é gravado."""
    client = login(art=None)
    file = {"label_image": ("a.txt", b"abc")}
    for data, files in (
        (identity("image"), file),
        (identity("image"), None),
        (identity("design"), None),
        (identity("image", number={**NUMBER, "x": 101}), None),
        (identity("image", number={**NUMBER, "color": "red"}), None),
        ({"label_identity": "x"}, None),
    ):
        response = client.post(URL, data=data, files=files)
        assert response.status_code == 400
        assert any(HtmlPage(response.text).alerts)
    for mock in writes.values():
        mock.assert_not_called()


def test_preview_is_drawn_without_saving(login, writes) -> None:
    """A prévia usa o mesmo desenho das telas e embute o arquivo enviado."""
    path = "/cadastro/etiquetas/previa"
    client = login()
    generic = client.post(path, data={"code": "RIO", "number": "00007"}).text
    assert "<tspan>RIO</tspan>" in generic and ">00007</tspan>" in generic
    assert "<html" not in generic

    design = {"model": "side", "color": "#0150AE"}
    data = {
        "identity": identity("design", design=design)["label_identity"],
        "code": "RIO",
    }
    assert ">RIO</text>" in client.post(path, data=data).text

    data = {"identity": identity("image")["label_identity"]}
    sent = client.post(path, data=data, files={"image": ("a.png", image_file())})
    assert 'href="data:image/png;base64,' in sent.text
    refused = client.post(path, data=data, files={"image": ("a.txt", b"abc")})
    assert refused.status_code == 400 and "SVG, PNG ou JPG" in refused.json()["detail"]
    assert login("fiscal").post(path).status_code == 403
    for mock in writes.values():
        mock.assert_not_called()


def test_each_prefix_gets_its_own_art(monkeypatch: pytest.MonkeyPatch) -> None:
    """As faixas de um prefixo dividem a arte; outro prefixo tem a própria cópia."""
    arts, saved = iter((10, 11)), []

    def insert(_self, table, data, returning=()):
        if table == LabelArt.TABLE:
            return {"ID_ARTE_ETIQUETA": next(arts)}
        saved.append((data["SG_LOTE"], data["ID_ARTE_ETIQUETA"]))
        return None

    monkeypatch.setattr(LabelBatchHandler, "_unit_of_work", lambda _: nullcontext())
    monkeypatch.setattr(LabelBatchHandler, "_select_batch", lambda *_, **__: [])
    monkeypatch.setattr(LabelBatchHandler, "_insert_row", insert)
    art = replace(ART, id=None, content=b"png")
    batches = [replace(item, id=None, art=art) for item in (FIRST, SECOND, OTHER_CODE)]
    LabelBatchHandler().insert_batches(batches)
    assert saved == [("SAL", 10), ("SAL", 10), ("RIO", 11)]


def test_changed_batch_is_reported(login, writes) -> None:
    """Lote excluído enquanto a página estava aberta não recebe a arte."""
    writes["replace_art"].return_value = False
    response = login().post(URL, data=identity("generic"))
    assert response.status_code == 400 and "O lote mudou" in response.text


def test_art_of_other_event_is_not_found(login, writes) -> None:
    """A arte de lote de outro evento, ou inexistente, não se muda por aqui."""
    for batch_id in (4, 99):
        assert login().get(URL.replace("/1/", f"/{batch_id}/")).status_code == 404
    for mock in writes.values():
        mock.assert_not_called()


def test_image_is_delivered_to_identified_users(
    login, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Qualquer fiscal recebe a imagem, que o navegador pode guardar."""
    path = "/consulta/etiquetas/arte/8"
    read = Mock(return_value=b"png")
    monkeypatch.setattr(LabelBatchHandler, "get_art_image", read)
    client = login("fiscal")
    response = client.get(path)
    assert response.content == b"png"
    assert response.headers["content-type"] == "image/png"
    assert "immutable" in response.headers["cache-control"]

    read.return_value = None
    assert client.get(path).status_code == 404
    read.side_effect = OperationalError()
    assert client.get(path).status_code == 503
    client.headers.clear()
    assert client.get(path).status_code == 401


# --- Desenho ---


def test_label_with_art_uses_image_and_position() -> None:
    """Com arte própria, o número vai para o lugar marcado nela."""
    macro = _templates.env.get_template("events/label_svg.html").module.label_svg
    label = macro("SAL", "#0150AE", "00731", False, ART, "/arte/8")
    assert '<image href="/arte/8" width="400" height="200"/>' in label
    assert 'x="100.0" y="100.0"' in label and 'font-size="40.0"' in label
    assert 'fill="#FFFFFF">00731<' in label and "ANATEL" not in label
