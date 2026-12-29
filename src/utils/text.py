"""Textos comparados nas buscas."""

import unicodedata


def comparable(text: str) -> str:
    """Prepara um texto para comparação sem maiúsculas nem acentos.

    Args:
        text (str): Texto digitado ou gravado, como "São João".

    Returns:
        str: Texto comparável, como "sao joao".
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(
        char for char in decomposed if not unicodedata.combining(char)
    ).casefold()
