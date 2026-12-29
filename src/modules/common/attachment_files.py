"""Valida e guarda os documentos e evidências anexados a um registro."""

import logging
import re
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from io import BytesIO
from pathlib import Path, PurePosixPath, PureWindowsPath

from PIL import Image, ImageOps

from src.infra.file_store import FileStore
from src.modules.common.models import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENT_NAME_LENGTH,
    MAX_ATTACHMENTS,
    MAX_UPLOAD_BYTES,
    Attachment,
    AttachmentUpload,
    RegistrationError,
)

# Contêineres ISO (MP4, MOV, HEIC): o tipo do bloco inicial, nos bytes 4 a 8.
_ISO_BOXES = (b"ftyp",)
_QUICKTIME_BOXES = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip")
_ZIP = (b"PK\x03\x04",)
# Extensão aceita → tipo de conteúdo gravado e assinaturas iniciais. O tipo
# informado pelo navegador é ignorado: vale a extensão, conferida pelo conteúdo.
ATTACHMENT_TYPES: dict[str, tuple[str, tuple[bytes, ...], slice]] = {
    ".pdf": ("application/pdf", (b"%PDF-",), slice(0, 5)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",), slice(0, 3)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",), slice(0, 3)),
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",), slice(0, 8)),
    ".webp": ("image/webp", (b"WEBP",), slice(8, 12)),
    ".heic": ("image/heic", _ISO_BOXES, slice(4, 8)),
    ".heif": ("image/heif", _ISO_BOXES, slice(4, 8)),
    ".mp4": ("video/mp4", _ISO_BOXES, slice(4, 8)),
    ".mov": ("video/quicktime", _QUICKTIME_BOXES, slice(4, 8)),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        _ZIP,
        slice(0, 4),
    ),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        _ZIP,
        slice(0, 4),
    ),
}
# Tipos que o navegador mostra numa aba; os demais são baixados.
INLINE_TYPES = frozenset({"application/pdf", "image/jpeg", "image/png", "image/webp"})
# Tipos com miniatura gerada pelo servidor. HEIC fica de fora: o Pillow não o lê
# sem plugin, e a maioria dos navegadores também não o mostraria.
THUMBNAIL_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
# Lado máximo da miniatura, em pixels: o dobro do exibido, para telas densas.
_THUMBNAIL_SIDE = 160
# A miniatura fica ao lado do anexo: "<uuid>.jpg" ganha "<uuid>.miniatura.jpg".
_THUMBNAIL_SUFFIX = ".miniatura.jpg"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MEGABYTE = 1024 * 1024

logger = logging.getLogger(__name__)


class AttachmentFiles:
    """Aplica as regras dos anexos e os grava ou apaga na pasta de anexos.

    Cada módulo define uma subclasse com a classe da tabela de anexos, a
    subpasta, o nome do registro nas mensagens e o próprio erro.

    Args:
        store (FileStore | None): Armazenamento; None usa a pasta configurada.

    Returns:
        AttachmentFiles: Regras dos anexos do módulo.
    """

    attachment: type[Attachment]
    # Subpasta dos anexos do módulo, dividida por ano e mês da gravação.
    folder: str
    # Registro dono dos anexos, como aparece nas mensagens ("o teste").
    owner: str
    error: type[RegistrationError] = RegistrationError

    def __init__(self, store: FileStore | None = None) -> None:
        self.store = store or FileStore()

    def validate(
        self, uploads: Sequence[AttachmentUpload], kept: int
    ) -> list[tuple[str, str, bytes]]:
        """Confere os arquivos enviados, sem gravar nada.

        Args:
            uploads (Sequence[AttachmentUpload]): Arquivos do formulário.
            kept (int): Anexos já gravados que o registro mantém.

        Returns:
            list[tuple[str, str, bytes]]: Nome limpo, extensão e conteúdo de
                cada arquivo, na ordem do envio.

        Raises:
            RegistrationError: Se um arquivo ou o conjunto violar uma regra.
        """
        if kept + len(uploads) > MAX_ATTACHMENTS:
            raise self.error(
                f"{self.owner.capitalize()} aceita até {MAX_ATTACHMENTS} anexos. "
                "Retire alguns e tente novamente."
            )
        if sum(len(upload.content) for upload in uploads) > MAX_UPLOAD_BYTES:
            raise self.error(
                f"Envie até {MAX_UPLOAD_BYTES // _MEGABYTE} MB de anexos por vez. "
                f"Salve {self.owner} e acrescente o restante na edição."
            )
        return [self._validate_file(upload) for upload in uploads]

    def store_files(self, files: Iterable[tuple[str, str, bytes]]) -> list[Attachment]:
        """Grava os arquivos validados na pasta de anexos.

        Se um falhar, os já gravados nesta chamada são apagados.

        Args:
            files (Iterable[tuple[str, str, bytes]]): Resultado de validate.

        Returns:
            list[Attachment]: Anexos prontos para o banco, da classe `attachment`.

        Raises:
            RegistrationError: Se a pasta de anexos não aceitar a gravação.
        """
        folder = f"{self.folder}/{datetime.now():%Y/%m}"
        stored: list[Attachment] = []
        try:
            for name, suffix, content in files:
                reference = self.store.save(folder, content, suffix)
                stored.append(
                    self.attachment(
                        file_name=name,
                        content_type=ATTACHMENT_TYPES[suffix][0],
                        size_bytes=len(content),
                        file_reference=reference,
                        path_name=str(self.store.path(reference)),
                    )
                )
        except OSError as error:
            self.discard(stored)
            raise self.error(
                "Não foi possível gravar os anexos. Tente novamente.", unavailable=True
            ) from error
        return stored

    @contextmanager
    def stored(
        self, uploads: Sequence[AttachmentUpload], kept: int
    ) -> Iterator[tuple[Attachment, ...]]:
        """Grava os arquivos enviados e os apaga se o bloco falhar.

        Args:
            uploads (Sequence[AttachmentUpload]): Arquivos do formulário.
            kept (int): Anexos já gravados que o registro mantém.

        Returns:
            Iterator[tuple[Attachment, ...]]: Anexos prontos para o banco.

        Raises:
            RegistrationError: Se um arquivo for inválido ou a pasta falhar.
        """
        stored = self.store_files(self.validate(uploads, kept))
        try:
            yield tuple(stored)
        except BaseException:
            self.discard(stored)
            raise

    def discard(self, attachments: Iterable[Attachment | str]) -> None:
        """Apaga da pasta os arquivos de anexos, ou de referências.

        Args:
            attachments (Iterable[Attachment | str]): Anexos gravados
                por store_files, ou TX_REFERENCIA_ARQUIVO lidas do banco.

        Returns:
            None.
        """
        references = [
            item.file_reference if isinstance(item, Attachment) else item
            for item in attachments
        ]
        # A miniatura, se já tiver sido gerada, sai junto com o anexo.
        self.store.delete(
            references + [self._thumbnail_reference(item) for item in references]
        )

    def find_file(self, reference: str) -> Path | None:
        """Localiza o arquivo de um anexo gravado.

        Args:
            reference (str): TX_REFERENCIA_ARQUIVO.

        Returns:
            Path | None: Caminho do arquivo; None se ele não existir.
        """
        try:
            path = self.store.path(reference)
        except ValueError:
            return None
        return path if path.is_file() else None

    def find_thumbnail(self, reference: str) -> Path | None:
        """Localiza a miniatura de uma imagem anexada, gerando-a na primeira vez.

        A miniatura é um JPEG de até 160 pixels de lado, já na orientação da
        foto (EXIF), gravado ao lado do anexo e reaproveitado nas próximas vezes.

        Args:
            reference (str): TX_REFERENCIA_ARQUIVO de um anexo JPG, PNG ou WEBP.

        Returns:
            Path | None: Caminho da miniatura; None se o anexo não for uma
                dessas imagens, faltar ou não puder ser lido.
        """
        source = self.find_file(reference)
        suffix = PurePosixPath(reference).suffix.lower()
        if (
            source is None
            or suffix not in ATTACHMENT_TYPES
            or ATTACHMENT_TYPES[suffix][0] not in THUMBNAIL_TYPES
        ):
            return None
        thumbnail = self._thumbnail_reference(reference)
        target = self.store.path(thumbnail)
        if target.is_file():
            return target
        try:
            content = self._make_thumbnail(source)
            self.store.write(thumbnail, content)
        except OSError:
            logger.exception("Falha ao gerar a miniatura do anexo %s.", reference)
            return None
        return target

    @staticmethod
    def _make_thumbnail(source: Path) -> bytes:
        """Reduz uma imagem a uma miniatura JPEG.

        Args:
            source (Path): Arquivo JPG, PNG ou WEBP.

        Returns:
            bytes: Miniatura em JPEG; a transparência vira fundo branco.

        Raises:
            OSError: Se a imagem não puder ser lida ou for grande demais.
        """
        size = (_THUMBNAIL_SIDE, _THUMBNAIL_SIDE)
        try:
            with Image.open(source, formats=("JPEG", "PNG", "WEBP")) as image:
                # No JPEG, decodifica já reduzido: bem mais rápido em fotos grandes.
                image.draft("RGB", size)
                picture = ImageOps.exif_transpose(image)
                picture.thumbnail(size, Image.Resampling.LANCZOS)
                rgba = picture.convert("RGBA")
        except (SyntaxError, ValueError, Image.DecompressionBombError) as error:
            raise OSError(f"Imagem ilegível: {source.name}") from error
        flat = Image.new("RGB", rgba.size, "white")
        flat.paste(rgba, mask=rgba.getchannel("A"))
        buffer = BytesIO()
        flat.save(buffer, "JPEG", quality=80, optimize=True)
        return buffer.getvalue()

    @staticmethod
    def _thumbnail_reference(reference: str) -> str:
        """Referência da miniatura de um anexo.

        Args:
            reference (str): TX_REFERENCIA_ARQUIVO do anexo.

        Returns:
            str: Referência na mesma pasta, como "<uuid>.miniatura.jpg".
        """
        path = PurePosixPath(reference)
        return str(path.with_name(path.stem + _THUMBNAIL_SUFFIX))

    @classmethod
    def parse_removed(
        cls, values: Collection[str], saved: Collection[int]
    ) -> tuple[int, ...]:
        """Converte os anexos marcados para exclusão, só os do próprio registro.

        Args:
            values (Collection[str]): IDs enviados pelo formulário.
            saved (Collection[int]): IDs dos anexos gravados no registro.

        Returns:
            tuple[int, ...]: IDs a apagar, sem repetição.

        Raises:
            RegistrationError: Se um ID não for de um anexo do registro.
        """
        removed: dict[int, None] = {}
        for value in values:
            if not value.isdigit() or int(value) not in saved:
                raise cls.error(
                    "Um dos anexos marcados para exclusão não existe mais. "
                    "Recarregue a página e tente novamente."
                )
            removed[int(value)] = None
        return tuple(removed)

    def _validate_file(self, upload: AttachmentUpload) -> tuple[str, str, bytes]:
        """Confere um arquivo: nome, extensão, tamanho e conteúdo.

        Args:
            upload (AttachmentUpload): Arquivo enviado.

        Returns:
            tuple[str, str, bytes]: Nome limpo, extensão e conteúdo.

        Raises:
            RegistrationError: Com o nome do arquivo e o motivo da recusa.
        """
        name = self._clean_name(upload.file_name)
        suffix = PurePosixPath(name).suffix.lower()
        if suffix not in ATTACHMENT_TYPES:
            raise self.error(
                f"O arquivo {name} não é de um tipo aceito. Envie "
                f"{self.accepted_text()}."
            )
        if not upload.content:
            raise self.error(f"O arquivo {name} está vazio.")
        if len(upload.content) > MAX_ATTACHMENT_BYTES:
            raise self.error(
                f"O arquivo {name} passa de {MAX_ATTACHMENT_BYTES // _MEGABYTE} MB."
            )
        _, signatures, window = ATTACHMENT_TYPES[suffix]
        if upload.content[window] not in signatures:
            raise self.error(
                f"O conteúdo do arquivo {name} não corresponde à extensão {suffix}."
            )
        return name, suffix, upload.content

    @staticmethod
    def _clean_name(file_name: str) -> str:
        """Limpa o nome do arquivo para exibir e gravar em NO_ARQUIVO.

        Retira o caminho (alguns navegadores o enviam), os caracteres de
        controle e, se preciso, encurta o nome mantendo a extensão.

        Args:
            file_name (str): Nome enviado pelo navegador.

        Returns:
            str: Nome com até MAX_ATTACHMENT_NAME_LENGTH caracteres.
        """
        name = PureWindowsPath(file_name).name
        name = _CONTROL.sub("", unicodedata.normalize("NFC", name)).strip() or "arquivo"
        if len(name) <= MAX_ATTACHMENT_NAME_LENGTH:
            return name
        suffix = PurePosixPath(name).suffix[:20]
        return name[: MAX_ATTACHMENT_NAME_LENGTH - len(suffix)] + suffix

    @staticmethod
    def accepted_text() -> str:
        """Descreve os tipos aceitos, para mensagens e para o formulário.

        Args:
            None.

        Returns:
            str: Texto como "PDF, JPG, ... ou XLSX".
        """
        names = list(
            dict.fromkeys(
                suffix.lstrip(".").upper().replace("JPEG", "JPG")
                for suffix in ATTACHMENT_TYPES
            )
        )
        return ", ".join(names[:-1]) + " ou " + names[-1]
