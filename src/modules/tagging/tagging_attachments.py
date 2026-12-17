"""Valida e guarda os documentos e evidências anexados aos testes."""

import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from src.infra.file_store import FileStore
from src.modules.tagging.models import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENT_NAME_LENGTH,
    MAX_ATTACHMENTS,
    MAX_UPLOAD_BYTES,
    AttachmentUpload,
    TaggingAttachment,
    TaggingError,
)

# Subpasta dos anexos de teste, dividida por ano e mês da gravação.
_FOLDER = "teste-etiquetagem"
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
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_MEGABYTE = 1024 * 1024


class TaggingAttachments:
    """Aplica as regras dos anexos e os grava ou apaga na pasta de anexos.

    Args:
        store (FileStore | None): Armazenamento; None usa a pasta configurada.

    Returns:
        TaggingAttachments: Regras dos anexos de teste.
    """

    def __init__(self, store: FileStore | None = None) -> None:
        self.store = store or FileStore()

    def validate(
        self, uploads: Sequence[AttachmentUpload], kept: int
    ) -> list[tuple[str, str, bytes]]:
        """Confere os arquivos enviados, sem gravar nada.

        Args:
            uploads (Sequence[AttachmentUpload]): Arquivos do formulário.
            kept (int): Anexos já gravados que o teste mantém.

        Returns:
            list[tuple[str, str, bytes]]: Nome limpo, extensão e conteúdo de
                cada arquivo, na ordem do envio.

        Raises:
            TaggingError: Se um arquivo ou o conjunto violar uma regra.
        """
        if kept + len(uploads) > MAX_ATTACHMENTS:
            raise TaggingError(
                f"O teste aceita até {MAX_ATTACHMENTS} anexos. "
                "Retire alguns e tente novamente."
            )
        if sum(len(upload.content) for upload in uploads) > MAX_UPLOAD_BYTES:
            raise TaggingError(
                f"Envie até {MAX_UPLOAD_BYTES // _MEGABYTE} MB de anexos por vez. "
                "Salve o teste e acrescente o restante na edição."
            )
        return [self._validate_file(upload) for upload in uploads]

    def store_files(
        self, files: Iterable[tuple[str, str, bytes]]
    ) -> list[TaggingAttachment]:
        """Grava os arquivos validados na pasta de anexos.

        Se um falhar, os já gravados nesta chamada são apagados.

        Args:
            files (Iterable[tuple[str, str, bytes]]): Resultado de validate.

        Returns:
            list[TaggingAttachment]: Anexos prontos para o banco.

        Raises:
            TaggingError: Se a pasta de anexos não aceitar a gravação.
        """
        folder = f"{_FOLDER}/{datetime.now():%Y/%m}"
        stored: list[TaggingAttachment] = []
        try:
            for name, suffix, content in files:
                reference = self.store.save(folder, content, suffix)
                stored.append(
                    TaggingAttachment(
                        name,
                        ATTACHMENT_TYPES[suffix][0],
                        len(content),
                        reference,
                        str(self.store.path(reference)),
                    )
                )
        except OSError as error:
            self.discard(stored)
            raise TaggingError(
                "Não foi possível gravar os anexos. Tente novamente.", unavailable=True
            ) from error
        return stored

    def discard(self, attachments: Iterable[TaggingAttachment | str]) -> None:
        """Apaga da pasta os arquivos de anexos, ou de referências.

        Args:
            attachments (Iterable[TaggingAttachment | str]): Anexos gravados
                por store_files, ou TX_REFERENCIA_ARQUIVO lidas do banco.

        Returns:
            None.
        """
        self.store.delete(
            item.reference if isinstance(item, TaggingAttachment) else item
            for item in attachments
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

    @staticmethod
    def parse_removed(
        values: Collection[str], saved: Collection[int]
    ) -> tuple[int, ...]:
        """Converte os anexos marcados para exclusão, só os do próprio teste.

        Args:
            values (Collection[str]): IDs enviados pelo formulário.
            saved (Collection[int]): IDs dos anexos gravados no teste.

        Returns:
            tuple[int, ...]: IDs a apagar, sem repetição.

        Raises:
            TaggingError: Se um ID não for de um anexo do teste.
        """
        removed: dict[int, None] = {}
        for value in values:
            if not value.isdigit() or int(value) not in saved:
                raise TaggingError(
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
            TaggingError: Com o nome do arquivo e o motivo da recusa.
        """
        name = self._clean_name(upload.file_name)
        suffix = PurePosixPath(name).suffix.lower()
        if suffix not in ATTACHMENT_TYPES:
            raise TaggingError(
                f"O arquivo {name} não é de um tipo aceito. Envie "
                f"{self.accepted_text()}."
            )
        if not upload.content:
            raise TaggingError(f"O arquivo {name} está vazio.")
        if len(upload.content) > MAX_ATTACHMENT_BYTES:
            raise TaggingError(
                f"O arquivo {name} passa de {MAX_ATTACHMENT_BYTES // _MEGABYTE} MB."
            )
        _, signatures, window = ATTACHMENT_TYPES[suffix]
        if upload.content[window] not in signatures:
            raise TaggingError(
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
