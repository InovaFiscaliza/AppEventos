"""Lê a identidade do usuário nos cabeçalhos que o NGINX encaminha à aplicação."""

import re
from collections.abc import Mapping
from urllib.parse import urlsplit

# Os limites de nome e e-mail acompanham as colunas de TB_FISCAL.
_TAMANHO_MAXIMO_NOME = 200
_TAMANHO_MAXIMO_EMAIL = 254
_TAMANHO_MAXIMO_URL = 2048

# A validação é apenas estrutural: um "@" entre dois trechos sem espaços.
_FORMATO_EMAIL = re.compile(r"[^@\s]+@[^@\s]+")


def _ler_texto(cabecalhos: Mapping[str, str], nome: str) -> str | None:
    """Lê um cabeçalho textual e recupera os acentos enviados em UTF-8.

    O Starlette apresenta os bytes do cabeçalho como Latin-1.

    Args:
        cabecalhos (Mapping[str, str]): Cabeçalhos HTTP da requisição.
        nome (str): Nome do cabeçalho em minúsculas.

    Returns:
        str | None: Texto sem espaços nas extremidades. None quando o cabeçalho
            está ausente, vazio ou contém caracteres de controle.
    """
    valor = cabecalhos.get(nome, "")
    try:
        valor = valor.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass  # O valor não está em UTF-8 e permanece como recebido.

    texto = valor.strip()
    if not texto or any(ord(caractere) < 32 for caractere in texto):
        return None
    return texto


def _ler_nome(cabecalhos: Mapping[str, str]) -> str | None:
    """Lê o nome do usuário.

    Args:
        cabecalhos (Mapping[str, str]): Cabeçalhos HTTP da requisição.

    Returns:
        str | None: Nome ou None quando ausente, inválido ou longo demais.
    """
    nome = _ler_texto(cabecalhos, "x-user-name")
    if nome is None or len(nome) > _TAMANHO_MAXIMO_NOME:
        return None
    return nome


def _ler_email(cabecalhos: Mapping[str, str]) -> str | None:
    """Lê o e-mail que identifica o usuário.

    Args:
        cabecalhos (Mapping[str, str]): Cabeçalhos HTTP da requisição.

    Returns:
        str | None: E-mail em minúsculas ou None quando ausente, inválido ou
            longo demais.
    """
    email = _ler_texto(cabecalhos, "x-user-email")
    if email is None or not _FORMATO_EMAIL.fullmatch(email):
        return None

    # O limite vale após a conversão, que pode alongar alguns caracteres.
    email = email.lower()
    return email if len(email) <= _TAMANHO_MAXIMO_EMAIL else None


def _ler_url_avatar(cabecalhos: Mapping[str, str]) -> str | None:
    """Lê o endereço da foto do usuário.

    Credenciais, parâmetros e fragmentos são recusados para que tokens
    presentes na URL não sejam gravados.

    Args:
        cabecalhos (Mapping[str, str]): Cabeçalhos HTTP da requisição.

    Returns:
        str | None: URL HTTPS absoluta ou None quando ausente ou não permitida.
    """
    endereco = _ler_texto(cabecalhos, "x-user-avatar-url")
    if endereco is None or len(endereco) > _TAMANHO_MAXIMO_URL:
        return None

    try:
        url = urlsplit(endereco)
    except ValueError:
        return None

    https_absoluta = url.scheme == "https" and bool(url.hostname)
    contem_credencial = "@" in url.netloc
    contem_parametros = bool(url.query or url.fragment)
    if not https_absoluta or contem_credencial or contem_parametros:
        return None
    return endereco


def ler_perfil_usuario(cabecalhos: Mapping[str, str]) -> dict[str, str | None] | None:
    """Extrai e normaliza a identidade dos cabeçalhos `X-User-*`.

    Nome e e-mail são obrigatórios. As permissões vêm do banco da aplicação.

    Args:
        cabecalhos (Mapping[str, str]): Cabeçalhos HTTP da requisição.

    Returns:
        dict[str, str | None] | None: Perfil com `nome`, `email`, `cargo`,
            `departamento`, `local` e `avatar_url`. Os quatro últimos são None
            quando ausentes ou inválidos. Retorna None quando o nome ou o
            e-mail estiver ausente ou inválido.
    """
    nome = _ler_nome(cabecalhos)
    email = _ler_email(cabecalhos)
    if nome is None or email is None:
        return None

    return {
        "nome": nome,
        "email": email,
        "cargo": _ler_texto(cabecalhos, "x-user-job-title"),
        "departamento": _ler_texto(cabecalhos, "x-user-department"),
        "local": _ler_texto(cabecalhos, "x-user-location"),
        "avatar_url": _ler_url_avatar(cabecalhos),
    }
