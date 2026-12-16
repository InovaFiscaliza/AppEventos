"""Carrega a API do appEventos ou, se falhar, uma aplicação mínima de diagnóstico."""

import logging
import os
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse

PROJECT_DIR = Path("/appEventos/AppEventos")
PROJECT_PYTHON = PROJECT_DIR / ".venv" / "bin" / "python"
EXEC_GUARD = "APPEVENTOS_BOOTSTRAP_EXEC"

logger = logging.getLogger("uvicorn.error")


def _exec_project_uvicorn() -> None:
    """Substitui o processo pelo Uvicorn do `.venv` do projeto, se possível.

    O Uvicorn importa a aplicação antes de abrir a porta, então o `exec` mantém
    o mesmo PID para o supervisor sem conflito de socket.
    """
    argv = sys.argv[1:]
    if (
        os.environ.get(EXEC_GUARD)
        or not os.access(PROJECT_PYTHON, os.X_OK)
        or Path(sys.executable) == PROJECT_PYTHON
        or not Path(sys.argv[0]).name.startswith("uvicorn")
        or "bootstrap:app" not in argv
    ):
        return
    new_argv: list[str] = []
    skip_next = False
    for arg in argv:
        if skip_next:
            skip_next = False
        elif arg == "--app-dir":
            skip_next = True
        elif not arg.startswith("--app-dir="):
            new_argv.append("src.main:app" if arg == "bootstrap:app" else arg)
    os.environ[EXEC_GUARD] = "1"
    logger.warning("Reiniciando com %s -m uvicorn src.main:app.", PROJECT_PYTHON)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(
        PROJECT_PYTHON,
        [
            str(PROJECT_PYTHON),
            "-m",
            "uvicorn",
            *new_argv,
            "--app-dir",
            str(PROJECT_DIR),
        ],
    )


def _create_fallback_app() -> FastAPI:
    """Cria a aplicação mínima usada quando `src.main:app` não pode ser importada.

    Returns:
        FastAPI: Aplicação com as rotas `/` e `/health` (503).
    """
    fallback = FastAPI(title="appEventos", version="0.1.0")

    @fallback.get("/")
    def index() -> dict[str, str]:
        """Retorna a identificação inicial da API.

        Returns:
            dict[str, str]: Chaves obrigatórias `application` (nome da aplicação)
                e `docs` (caminho da documentação interativa), ambas strings.
        """
        return {"application": "appEventos", "docs": "/docs"}

    @fallback.get("/health")
    def health() -> JSONResponse:
        """Indica que só a aplicação mínima está no ar, não o projeto.

        O 503 faz o HEALTHCHECK e o deploy acusarem a falha, em vez de darem a
        aplicação como pronta.

        Returns:
            JSONResponse: Status 503 com a chave `status` valendo `fallback`.
        """
        return JSONResponse({"status": "fallback"}, status_code=503)

    return fallback


def _load_app() -> FastAPI:
    """Importa `src.main:app` do projeto, recorrendo à aplicação mínima em caso de erro.

    Returns:
        FastAPI: Aplicação do projeto ou a aplicação mínima.
    """
    if PROJECT_DIR.is_dir() and str(PROJECT_DIR) not in sys.path:
        sys.path.insert(0, str(PROJECT_DIR))
    try:
        from src.main import app as project_app
    except Exception:
        logger.exception("Falha ao importar src.main:app com %s.", sys.executable)
        _exec_project_uvicorn()
        logger.error("Usando a aplicação mínima.")
        return _create_fallback_app()
    return project_app


app = _load_app()
