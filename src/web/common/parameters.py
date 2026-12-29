"""Parâmetros usados pelas rotas de vários módulos."""

from typing import Annotated

from fastapi import Path, Query

from src.modules.common.models import MAX_INTEGER

# Identificador no endereço ou na busca, dentro do INTEGER do PostgreSQL.
PathId = Annotated[int, Path(ge=1, le=MAX_INTEGER)]
QueryId = Annotated[int, Query(ge=1, le=MAX_INTEGER)]
OptionalQueryId = Annotated[int | None, Query(ge=1, le=MAX_INTEGER)]
