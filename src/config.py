"""Constantes e configurações centralizadas."""

import json
import os
import secrets
from pathlib import Path

_DB_CREDENTIALS_FILE = Path(__file__).resolve().parent / ".secret" / ".secret_db"
try:
    _db_credentials = json.loads(_DB_CREDENTIALS_FILE.read_text(encoding="utf-8"))
except FileNotFoundError:
    _db_credentials = {}

DB_CFG = {
    "address": "10.88.0.36",
    "port": 5432,
    "database": "DB_EVENTOS",
    "user": _db_credentials.get("user"),
    "password": _db_credentials.get("password"),
}

# Chave do cookie de sessão; sem a variável, as sessões expiram ao reiniciar o servidor.
SESSION_SECRET = os.environ.get("SESSION_SECRET") or secrets.token_hex(32)

# Pasta dos anexos, montada no container (install/appEventos-fastAPI/README.md).
ATTACHMENTS_DIR = Path(
    os.environ.get("APPEVENTOS_ATTACHMENTS_PATH") or "/var/lib/appeventos/anexos"
)
