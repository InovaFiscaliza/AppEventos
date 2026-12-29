"""Aviso mostrado na página aberta depois de uma gravação."""

from fastapi import Request


def notify(
    request: Request, title: str, text: str, *, kind: str = "sucesso", **extras: bool
) -> None:
    """Guarda na sessão o aviso da próxima página.

    Args:
        request (Request): Requisição com a sessão do fiscal.
        title (str): Título do aviso.
        text (str): O que aconteceu.
        kind (str): `sucesso` ou `falha`, que compõe a classe CSS.
        **extras (bool): Opções lidas pelo template, como `offer_new`.

    Returns:
        None.
    """
    request.session["notice"] = {"kind": kind, "title": title, "text": text, **extras}
