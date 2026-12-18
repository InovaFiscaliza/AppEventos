"""Gravação, leitura e exclusão de arquivos numa pasta fora do código."""

import logging
import os
import uuid
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from src.config import ATTACHMENTS_DIR

logger = logging.getLogger(__name__)


class FileStore:
    """Guarda arquivos sob uma pasta raiz, identificados por uma referência.

    A referência é o caminho relativo à raiz, gerado aqui (pasta + UUID +
    extensão): nunca vem do nome enviado pelo usuário.

    Args:
        root (Path | None): Pasta raiz; None usa ATTACHMENTS_DIR.

    Returns:
        FileStore: Armazenamento pronto para uso.
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or ATTACHMENTS_DIR).resolve()

    def save(self, folder: str, content: bytes, suffix: str) -> str:
        """Grava um arquivo novo, por inteiro ou nada.

        O conteúdo vai primeiro para um arquivo temporário na mesma pasta e só
        então recebe o nome final, para que uma falha não deixe arquivo pela metade.

        Args:
            folder (str): Subpasta relativa à raiz (ex.: "teste-etiquetagem/2026/12").
            content (bytes): Conteúdo do arquivo.
            suffix (str): Extensão com o ponto (ex.: ".pdf").

        Returns:
            str: Referência do arquivo, relativa à raiz.

        Raises:
            OSError: Se a pasta não puder ser criada ou o arquivo gravado.
            ValueError: Se a subpasta sair da raiz.
        """
        reference = str(PurePosixPath(folder) / f"{uuid.uuid4().hex}{suffix}")
        self.write(reference, content)
        return reference

    def write(self, reference: str, content: bytes) -> None:
        """Grava um arquivo numa referência escolhida, por inteiro ou nada.

        Usado para arquivos derivados de um anexo, como a miniatura, cuja
        referência sai da do anexo. Duas gravações simultâneas não se
        atrapalham: cada uma usa o próprio temporário, e a última vence.

        Args:
            reference (str): Referência relativa à raiz.
            content (bytes): Conteúdo do arquivo.

        Returns:
            None.

        Raises:
            OSError: Se a pasta não puder ser criada ou o arquivo gravado.
            ValueError: Se a referência sair da raiz.
        """
        target = self.path(reference)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_bytes(content)
            os.replace(temporary, target)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise

    def path(self, reference: str) -> Path:
        """Converte uma referência no caminho do arquivo, sem sair da raiz.

        Args:
            reference (str): Referência devolvida por save.

        Returns:
            Path: Caminho absoluto, que pode não existir.

        Raises:
            ValueError: Se a referência apontar para fora da raiz.
        """
        target = (self.root / reference).resolve()
        if not target.is_relative_to(self.root) or target == self.root:
            raise ValueError("Referência de arquivo fora da pasta de anexos.")
        return target

    def delete(self, references: Iterable[str]) -> None:
        """Apaga arquivos; os que já não existem são ignorados.

        Uma falha é registrada no log e não interrompe as demais: o registro no
        banco já foi apagado, e um arquivo órfão não afeta o usuário.

        Args:
            references (Iterable[str]): Referências devolvidas por save.

        Returns:
            None.
        """
        for reference in references:
            try:
                self.path(reference).unlink(missing_ok=True)
            except (OSError, ValueError):
                logger.exception("Falha ao apagar o anexo %s.", reference)
