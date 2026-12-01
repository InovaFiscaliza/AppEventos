"""Compartilha entre os roteadores o ambiente de templates da aplicação."""

from pathlib import Path

from fastapi.templating import Jinja2Templates

from src.modules.sessao import sessao_fiscal

# Todas as telas recebem o perfil e os eventos exibidos no cabeçalho.
templates = Jinja2Templates(
    directory=Path(__file__).resolve().parent / "templates",
    context_processors=[sessao_fiscal.contexto_perfil_cabecalho],
)
