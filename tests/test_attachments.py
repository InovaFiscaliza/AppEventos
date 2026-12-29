"""Testes dos anexos dos registros: regras, pasta, miniaturas e entrega."""

from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest
from doubles import EMISSION_FORM, FakeRecords, files_in, stub
from fastapi.testclient import TestClient
from html_page import HtmlPage
from PIL import Image

from src.infra.file_store import FileStore
from src.modules.common.models import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MAX_UPLOAD_BYTES,
    AttachmentUpload,
)
from src.modules.emissions.emission_attachments import EmissionAttachments
from src.modules.emissions.emission_handler import EmissionHandler
from src.modules.emissions.models import EmissionError

FORM_URL = "/cadastro/emissao-suspeita"
DETAIL_URL = "/consulta/emissao-suspeita/7"
FOLDER = "emissao-suspeita/2026/12"
PDF = b"%PDF-1.7 laudo"
JPEG = b"\xff\xd8\xff\xe0 foto"


def image_bytes(size: tuple[int, int], fmt: str, mode: str = "RGB") -> bytes:
    """Imagem de teste, de uma cor só, no formato pedido."""
    buffer = BytesIO()
    color = (200, 30, 30, 0) if mode == "RGBA" else "red"
    Image.new(mode, size, color).save(buffer, fmt)
    return buffer.getvalue()


# --- Regras ---


@pytest.mark.parametrize(
    ("uploads", "kept", "message"),
    [
        ([AttachmentUpload("virus.exe", b"MZ")], 0, "não é de um tipo aceito"),
        ([AttachmentUpload("vazio.pdf", b"")], 0, "está vazio"),
        (
            [AttachmentUpload("grande.pdf", PDF + b"0" * MAX_ATTACHMENT_BYTES)],
            0,
            "passa de 20 MB",
        ),
        ([AttachmentUpload("falso.pdf", JPEG)], 0, "não corresponde à extensão .pdf"),
        ([AttachmentUpload("foto.jpg", JPEG)], MAX_ATTACHMENTS, "até 20 anexos"),
        (
            [AttachmentUpload("a.pdf", PDF + b"0" * (MAX_UPLOAD_BYTES // 5))] * 5,
            0,
            "até 90 MB de anexos por vez",
        ),
    ],
    ids=["tipo", "vazio", "grande", "conteudo", "quantidade", "envio"],
)
def test_rules_refuse(uploads: list, kept: int, message: str) -> None:
    """Tipo, conteúdo, tamanho e quantidade fora das regras recusam o envio."""
    with pytest.raises(EmissionError, match=message):
        EmissionAttachments().validate(uploads, kept)


def test_rules_clean_the_name() -> None:
    """O nome fica sem caminho e sem controle, com a extensão, em 255 caracteres."""
    files = EmissionAttachments().validate(
        [
            AttachmentUpload("C:\\Fotos\\cabine\x07.png", b"\x89PNG\r\n\x1a\n img"),
            AttachmentUpload("a" * 300 + ".JPG", JPEG),
        ],
        kept=MAX_ATTACHMENTS - 2,
    )
    (first, first_suffix, _), (name, suffix, _) = files
    assert (first, first_suffix) == ("cabine.png", ".png")
    assert len(name) == 255 and name.endswith(".JPG") and suffix == ".jpg"


def test_removed_attachments_must_belong_to_the_record() -> None:
    """Só os anexos do próprio registro podem ser marcados para exclusão."""
    assert EmissionAttachments.parse_removed(["2", "2"], {1, 2}) == (2,)
    with pytest.raises(EmissionError, match="não existe mais"):
        EmissionAttachments.parse_removed(["7"], {1, 2})


# --- Pasta e miniaturas ---


def test_file_store_keeps_files_inside_root(tmp_path: Path) -> None:
    """A referência gerada fica sob a raiz; uma que saia dela é recusada."""
    store = FileStore(tmp_path)
    reference = store.save(FOLDER, PDF, ".pdf")

    assert store.path(reference).read_bytes() == PDF
    with pytest.raises(ValueError):
        store.path("../fora.pdf")
    store.delete([reference, "../fora.pdf"])
    assert files_in(tmp_path) == []


def test_thumbnail_is_small_and_made_once(
    attachment_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A foto vira um JPEG de até 160 px, reaproveitado e apagado com o anexo."""
    reference = FileStore().save(FOLDER, image_bytes((1200, 600), "JPEG"), ".jpg")
    files = EmissionAttachments()

    path = files.find_thumbnail(reference)

    with Image.open(path) as thumbnail:
        assert (thumbnail.format, thumbnail.size) == ("JPEG", (160, 80))
    stub(monkeypatch, EmissionAttachments, _make_thumbnail=AssertionError("de novo"))
    assert files.find_thumbnail(reference) == path

    files.discard([reference])
    assert files_in(attachment_dir) == []


# --- Telas ---


@pytest.fixture
def attached(records: FakeRecords, attachment_dir: Path) -> list[dict]:
    """Dá à emissão 7 uma foto e um PDF gravados, com os arquivos na pasta."""
    rows = [
        {
            "ID_EMISSAO_SUSPEITA_ANEXO": number,
            "NO_ARQUIVO": name,
            "DE_TIPO_CONTEUDO": content_type,
            "QT_TAMANHO_BYTES": 1536,
            "TX_REFERENCIA_ARQUIVO": FileStore().save(FOLDER, content, suffix),
            "DH_CRIACAO": datetime(2026, 6, 1, 18, 5, tzinfo=UTC),
        }
        for number, name, content_type, content, suffix in (
            (1, "espectro.jpg", "image/jpeg", image_bytes((800, 800), "JPEG"), ".jpg"),
            (2, "laudo.pdf", "application/pdf", PDF, ".pdf"),
        )
    ]
    records.rows[EmissionHandler] = {**records.rows[EmissionHandler], "ANEXOS": rows}
    return rows


def test_save_stores_files_with_the_checked_type(
    team_client: TestClient, records: FakeRecords, attachment_dir: Path
) -> None:
    """O tipo gravado vem da extensão conferida, não do que o navegador informou."""
    files = [
        ("attachments", ("laudo.pdf", PDF, "text/html")),
        ("attachments", ("foto.jpeg", JPEG, "image/jpeg")),
    ]
    team_client.post(FORM_URL, data=EMISSION_FORM, files=files)

    attachments = records.inserted[0].attachments
    assert [
        (item.file_name, item.content_type, item.size_bytes) for item in attachments
    ] == [
        ("laudo.pdf", "application/pdf", len(PDF)),
        ("foto.jpeg", "image/jpeg", len(JPEG)),
    ]
    paths = [attachment_dir / item.file_reference for item in attachments]
    assert [path.read_bytes() for path in paths] == [PDF, JPEG]
    # NO_PATH leva o caminho absoluto do arquivo gravado.
    assert [item.columns(7)["NO_PATH"] for item in attachments] == [
        str(path) for path in paths
    ]


def test_edit_swaps_files_after_saving(
    team_client: TestClient, records: FakeRecords, attached: list, attachment_dir: Path
) -> None:
    """O anexo marcado sai do banco e da pasta; o novo se soma aos que ficam."""
    team_client.post(
        DETAIL_URL,
        data={**EMISSION_FORM, "removed_attachment_ids": ["1"]},
        files=[("attachments", ("nova.jpg", JPEG, "image/jpeg"))],
    )

    ((record, removed),) = records.updated
    assert removed == (1,)
    (added,) = record.attachments
    assert files_in(attachment_dir) == sorted(
        attachment_dir / reference
        for reference in (attached[1]["TX_REFERENCIA_ARQUIVO"], added.file_reference)
    )


def test_detail_lists_and_serves_files(team_client: TestClient, attached: list) -> None:
    """O detalhe mostra os anexos, e o link os abre com o nome original."""
    page = HtmlPage(team_client.get(DETAIL_URL).text)
    assert "espectro.jpg" in page.text
    assert "laudo.pdf" in page.text and "2 KB · 01/06/2026 15:05" in page.text
    assert {f"{DETAIL_URL}/anexos/1", f"{DETAIL_URL}/anexos/2"} <= page.links

    response = team_client.get(f"{DETAIL_URL}/anexos/2")
    assert response.content == PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'inline; filename="laudo.pdf"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert team_client.get(f"{DETAIL_URL}/anexos/3").status_code == 404
