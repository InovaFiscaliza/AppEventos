"""Lê as faixas de etiquetas adicionadas nos formulários."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise

from src.modules.tagging.models import MAX_BATCH_CODE_LENGTH, TaggingError

_MAX_INTEGER = 2_147_483_647  # Limite do tipo INTEGER do PostgreSQL.
_MAX_RANGES = 200  # Faixas por formulário.


@dataclass(frozen=True)
class LabelRange:
    """Faixa de etiquetas com o mesmo prefixo.

    Args:
        code (str | None): Prefixo, gravado em SG_LOTE; None sem prefixo.
        first (int): Primeira etiqueta.
        last (int): Última etiqueta.

    Returns:
        LabelRange: Faixa validada.
    """

    code: str | None
    first: int
    last: int


class LabelRanges:
    """Valida as faixas, recebidas em listas paralelas.

    Args:
        None.

    Returns:
        LabelRanges: Leitura das faixas, sem estado próprio.
    """

    @staticmethod
    def parse(
        codes: Sequence[str], firsts: Sequence[str], lasts: Sequence[str]
    ) -> list[LabelRange]:
        """Converte as listas em faixas, na ordem em que foram adicionadas.

        Args:
            codes (Sequence[str]): Prefixos; vazio na faixa sem prefixo.
            firsts (Sequence[str]): Primeira etiqueta de cada faixa.
            lasts (Sequence[str]): Última etiqueta; vazia na faixa de uma só.

        Returns:
            list[LabelRange]: Faixas lidas. Vazia se nenhuma foi adicionada.

        Raises:
            TaggingError: Se um prefixo ou número for inválido, ou a faixa
                estiver invertida.
        """
        if not len(codes) == len(firsts) == len(lasts):
            raise TaggingError("As faixas de etiquetas chegaram incompletas.")
        if len(firsts) > _MAX_RANGES:
            raise TaggingError(f"O limite é de {_MAX_RANGES} faixas de etiquetas.")
        ranges = []
        for code, first, last in zip(codes, firsts, lasts, strict=True):
            code = " ".join(code.split())
            if len(code) > MAX_BATCH_CODE_LENGTH:
                raise TaggingError(
                    f"O prefixo deve ter até {MAX_BATCH_CODE_LENGTH} caracteres."
                )
            start = LabelRanges._parse_number(first)
            end = LabelRanges._parse_number(last) if last.strip() else start
            if start > end:
                raise TaggingError(
                    f"Na faixa {code}{start:05d} a {code}{end:05d}, a última etiqueta "
                    "vem antes da primeira."
                )
            ranges.append(LabelRange(code or None, start, end))
        return ranges

    @staticmethod
    def check_disjoint(ranges: Iterable[LabelRange]) -> None:
        """Confere que nenhum número se repete nas faixas de um formulário.

        Todas valem nos mesmos eventos. Lá, o teste identifica a etiqueta só
        pelo número, por isso o prefixo não permite repeti-lo.

        Args:
            ranges (Iterable[LabelRange]): Faixas lidas por `parse`, inclusive as
                de uso não permitido.

        Returns:
            None.

        Raises:
            TaggingError: Se duas faixas tiverem um número em comum.
        """
        ordered = sorted(ranges, key=lambda item: item.first)
        for previous, current in pairwise(ordered):
            if current.first <= previous.last:
                raise TaggingError(
                    f"A etiqueta {current.first:05d} está em mais de uma faixa. "
                    "Com prefixos diferentes, o número só pode se repetir entre "
                    "eventos do mesmo grupo."
                )

    @staticmethod
    def _parse_number(text: str) -> int:
        """Converte o número de uma etiqueta.

        Args:
            text (str): Número como impresso, com ou sem zeros à esquerda.

        Returns:
            int: Número da etiqueta.

        Raises:
            TaggingError: Se não for um número inteiro ou for grande demais.
        """
        text = text.strip()
        if not re.fullmatch(r"[0-9]{1,15}", text):
            raise TaggingError("Informe a primeira e a última etiqueta só com números.")
        if int(text) > _MAX_INTEGER:
            raise TaggingError(f"O número {text} é grande demais para etiqueta.")
        return int(text)
