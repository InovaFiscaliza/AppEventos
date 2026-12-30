"""Procura uma etiqueta vista em campo entre os lotes e os testes gravados."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from src.infra.db_handler import DbRow
from src.modules.tagging.models import LabelBatch, TaggingError

# Prefixo opcional e, no fim, o número: "00123", "SAL 00123", "SAL-123".
_LABEL_PATTERN = re.compile(r"(.*?)(\d{1,10})", re.DOTALL)
_NOT_WORD = re.compile(r"[\W_]+")


@dataclass(frozen=True)
class LabelMatch:
    """Uma etiqueta com o número procurado: o lote dela e o teste que a usa.

    Args:
        batch (LabelBatch): Lote em que o número cai.
        number (int): Número procurado.
        test_id (int | None): Teste que registrou a etiqueta; None se nenhum.

    Returns:
        LabelMatch: Correspondência encontrada.
    """

    batch: LabelBatch
    number: int
    test_id: int | None = None


class LabelSearch:
    """Interpreta o que foi digitado e cruza com os lotes, sem ler o banco.

    Args:
        None.

    Returns:
        LabelSearch: Regras da busca, sem estado próprio.
    """

    @staticmethod
    def parse(text: str, acronym: str = "") -> tuple[str, int]:
        """Separa o prefixo e o número da etiqueta digitada.

        Args:
            text (str): Número, com ou sem o prefixo impresso.
            acronym (str): Prefixo escolhido na lista; o digitado prevalece.

        Returns:
            tuple[str, int]: Prefixo, vazio se não informado, e número.

        Raises:
            TaggingError: Se o texto não terminar em um número.
        """
        match = _LABEL_PATTERN.fullmatch(text.strip())
        if match is None:
            raise TaggingError(
                "Informe o número da etiqueta, com ou sem o prefixo (ex.: 00123)."
            )
        typed = match[1].strip(" -–.:/#")
        return typed or acronym.strip(), int(match[2])

    @staticmethod
    def find_batches(
        batches: Iterable[LabelBatch], acronym: str, number: int, event_id: int
    ) -> list[LabelBatch]:
        """Acha o lote da etiqueta entre os que valem no evento.

        São os do próprio evento e os que valem em todo o grupo; os de outras
        sedes ficam de fora.

        Args:
            batches (Iterable[LabelBatch]): Lotes do evento e do grupo dele.
            acronym (str): Prefixo; vazio aceita qualquer um.
            number (int): Número da etiqueta.
            event_id (int): Evento consultado.

        Returns:
            list[LabelBatch]: Lotes cuja faixa contém o número. No máximo um,
                porque os lotes que valem num evento não repetem números.
        """
        return [
            batch
            for batch in batches
            if batch.is_valid_in(event_id)
            and batch.initial_number <= number <= batch.final_number
            and LabelSearch.has_acronym(batch, acronym)
        ]

    @staticmethod
    def has_acronym(batch: LabelBatch, acronym: str) -> bool:
        """Indica se o lote tem o prefixo, sem olhar espaços, sinais e caixa.

        Args:
            batch (LabelBatch): Lote de etiquetas.
            acronym (str): Prefixo; vazio aceita qualquer um.

        Returns:
            bool: True se for o mesmo prefixo.
        """
        return not acronym or _key(batch.acronym or "") == _key(acronym)

    @staticmethod
    def match_tests(
        batches: Iterable[LabelBatch], number: int, used: Iterable[DbRow]
    ) -> list[LabelMatch]:
        """Liga cada lote achado aos testes que registraram a etiqueta.

        A comparação é numérica: "015" e "15" são a mesma etiqueta.

        Args:
            batches (Iterable[LabelBatch]): Resultado de find_batches.
            number (int): Número da etiqueta.
            used (Iterable[DbRow]): Resultado de TaggingHandler.list_used_labels.

        Returns:
            list[LabelMatch]: Um item por teste, ou um sem teste por lote em
                que a etiqueta não foi usada, na ordem dos lotes.
        """
        tests: dict[object, list[int]] = {}
        for row in used:
            code = str(row["CO_ETIQUETA"])
            if code.isdigit() and int(code) == number:
                ids = tests.setdefault(row["ID_LOTE_ETIQUETA"], [])
                ids.append(row["ID_TESTE_ETIQUETAGEM"])
        return [
            LabelMatch(batch, number, test_id)
            for batch in batches
            for test_id in tests.get(batch.id, [None])
        ]


def _key(acronym: str) -> str:
    """Manipulação: forma de comparar prefixos, sem espaços, sinais e caixa.

    Args:
        acronym (str): Prefixo gravado ou digitado.

    Returns:
        str: Ex.: "DO NOT USE" e "do-not-use" dão "donotuse".
    """
    return _NOT_WORD.sub("", acronym).casefold()
