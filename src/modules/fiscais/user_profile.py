"""Lê a identidade do usuário nos cabeçalhos que o NGINX encaminha à aplicação."""

import re
from collections.abc import Mapping
from urllib.parse import urlsplit

# Os limites de nome e e-mail acompanham as colunas de TB_FISCAL.
_MAX_NAME_LENGTH = 200
_MAX_EMAIL_LENGTH = 254
_MAX_URL_LENGTH = 2048

# A validação é apenas estrutural: um "@" entre dois trechos sem espaços.
_EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+")


class UserProfile:
    """Extrai e normaliza a identidade dos cabeçalhos `X-User-*`.

    Nome e e-mail são obrigatórios. As permissões vêm do banco da aplicação.

    Args:
        None.

    Returns:
        UserProfile: Leitor de cabeçalhos, sem estado próprio.
    """

    def read(self, headers: Mapping[str, str]) -> dict[str, str | None] | None:
        """Lê o perfil do usuário identificado pelo NGINX.

        Args:
            headers (Mapping[str, str]): Cabeçalhos HTTP da requisição.

        Returns:
            dict[str, str | None] | None: Perfil com `name`, `email`, `job_title`,
                `department`, `location` e `avatar_url`. Os quatro últimos são None
                quando ausentes ou inválidos. Retorna None quando o nome ou o
                e-mail estiver ausente ou inválido.
        """
        name = self._read_name(headers)
        email = self._read_email(headers)
        if name is None or email is None:
            return None

        return {
            "name": name,
            "email": email,
            "job_title": self._read_text(headers, "x-user-job-title"),
            "department": self._read_text(headers, "x-user-department"),
            "location": self._read_text(headers, "x-user-location"),
            "avatar_url": self._read_avatar_url(headers),
        }

    @staticmethod
    def _read_text(headers: Mapping[str, str], name: str) -> str | None:
        """Lê um cabeçalho textual e recupera os acentos enviados em UTF-8.

        O Starlette apresenta os bytes do cabeçalho como Latin-1.

        Args:
            headers (Mapping[str, str]): Cabeçalhos HTTP da requisição.
            name (str): Nome do cabeçalho em minúsculas.

        Returns:
            str | None: Texto sem espaços nas extremidades. None quando o cabeçalho
                está ausente, vazio ou contém caracteres de controle.
        """
        value = headers.get(name, "")
        try:
            value = value.encode("latin-1").decode("utf-8")
        except UnicodeError:
            pass  # O valor não está em UTF-8 e permanece como recebido.

        text = value.strip()
        if not text or any(ord(character) < 32 for character in text):
            return None
        return text

    def _read_name(self, headers: Mapping[str, str]) -> str | None:
        """Lê o nome do usuário.

        Args:
            headers (Mapping[str, str]): Cabeçalhos HTTP da requisição.

        Returns:
            str | None: Nome ou None quando ausente, inválido ou longo demais.
        """
        name = self._read_text(headers, "x-user-name")
        if name is None or len(name) > _MAX_NAME_LENGTH:
            return None
        return name

    def _read_email(self, headers: Mapping[str, str]) -> str | None:
        """Lê o e-mail que identifica o usuário.

        Args:
            headers (Mapping[str, str]): Cabeçalhos HTTP da requisição.

        Returns:
            str | None: E-mail em minúsculas ou None quando ausente, inválido ou
                longo demais.
        """
        email = self._read_text(headers, "x-user-email")
        if email is None or not _EMAIL_PATTERN.fullmatch(email):
            return None

        # O limite vale após a conversão, que pode alongar alguns caracteres.
        email = email.lower()
        return email if len(email) <= _MAX_EMAIL_LENGTH else None

    def _read_avatar_url(self, headers: Mapping[str, str]) -> str | None:
        """Lê o endereço da foto do usuário.

        Credenciais, parâmetros e fragmentos são recusados para que tokens
        presentes na URL não sejam gravados.

        Args:
            headers (Mapping[str, str]): Cabeçalhos HTTP da requisição.

        Returns:
            str | None: URL HTTPS absoluta ou None quando ausente ou não permitida.
        """
        address = self._read_text(headers, "x-user-avatar-url")
        if address is None or len(address) > _MAX_URL_LENGTH:
            return None

        try:
            url = urlsplit(address)
        except ValueError:
            return None

        is_absolute_https = url.scheme == "https" and bool(url.hostname)
        has_credentials = "@" in url.netloc
        has_params = bool(url.query or url.fragment)
        if not is_absolute_https or has_credentials or has_params:
            return None
        return address
