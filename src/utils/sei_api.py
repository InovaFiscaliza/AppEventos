"""Baixa documentos públicos do SEI da Anatel."""

import re
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPDefaultErrorHandler,
    HTTPErrorProcessor,
    HTTPSHandler,
    OpenerDirector,
    ProxyHandler,
    Request,
)

SEI_HOST = "sei.anatel.gov.br"
REQUEST_TIMEOUT = 15  # Segundos.
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024  # O maior ato conhecido tem 130 KB.

_CHARSET = re.compile(r"charset=[\"']?([\w-]+)", re.IGNORECASE)


def is_sei_url(url: str) -> bool:
    """Indica se um endereço é do SEI da Anatel, por HTTPS.

    É o que impede o servidor de acessar outro endereço a pedido de um
    usuário, e a tela de mostrar um link para fora do SEI.

    Args:
        url (str): Endereço informado.

    Returns:
        bool: True só para `https://sei.anatel.gov.br/...`.
    """
    if re.search(r"[\s\x00-\x1f\\]", url):
        return False
    try:
        # netloc inteiro: recusa também porta e usuário no endereço.
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc.lower() == SEI_HOST


def fetch_document(url: str) -> str:
    """Baixa um documento HTML do SEI.

    Args:
        url (str): Endereço público do documento.

    Returns:
        str: HTML decodificado com a codificação que o documento declara.

    Raises:
        ValueError: Se o endereço não for do SEI.
        RuntimeError: Se o SEI não responder, redirecionar ou devolver algo
            que não seja uma página HTML de tamanho plausível.
    """
    if not is_sei_url(url):
        raise ValueError("O endereço não é do SEI da Anatel.")
    request = Request(url, headers={"User-Agent": "AppEventos/1.0"})
    try:
        with _create_client().open(request, timeout=REQUEST_TIMEOUT) as response:
            content_type = response.headers.get("Content-Type", "")
            content = response.read(MAX_DOCUMENT_BYTES + 1)
    except (HTTPError, OSError, HTTPException) as error:
        raise RuntimeError("Falha na consulta ao SEI.") from error
    if "html" not in content_type.lower() or len(content) > MAX_DOCUMENT_BYTES:
        raise RuntimeError("O SEI não devolveu uma página de documento.")
    return _decode(content, content_type)


def _create_client() -> OpenerDirector:
    """Cria o cliente HTTPS, que trata redirecionamentos como erro.

    Sem isso, uma página do SEI poderia levar o servidor a outro endereço.

    Args:
        None.

    Returns:
        OpenerDirector: Cliente com suporte a proxy.
    """
    client = OpenerDirector()
    for handler in (
        ProxyHandler(),
        HTTPSHandler(),
        HTTPErrorProcessor(),
        HTTPDefaultErrorHandler(),
    ):
        client.add_handler(handler)
    return client


def _decode(content: bytes, content_type: str) -> str:
    """Decodifica a página pela codificação do cabeçalho ou da própria página.

    Args:
        content (bytes): Corpo da resposta.
        content_type (str): Cabeçalho Content-Type.

    Returns:
        str: Texto; ISO-8859-1, a do SEI, quando nenhuma é declarada.
    """
    head = content[:2048].decode("ascii", errors="ignore")
    found = _CHARSET.search(content_type) or _CHARSET.search(head)
    try:
        return content.decode(found[1] if found else "iso-8859-1", errors="replace")
    except LookupError:
        return content.decode("iso-8859-1")
