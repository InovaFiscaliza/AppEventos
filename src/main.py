"""Configuração principal da aplicação web."""

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

# A execução por arquivo adiciona src/, em vez da raiz do projeto, ao sys.path.
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import SESSION_SECRET
from src.infra.debugger import start_debugger
from src.web.common import router as common
from src.web.emissions import router as emissions
from src.web.events import group_router as event_groups
from src.web.events import label_router as event_labels
from src.web.events import router as events
from src.web.fiscais import router as fiscais
from src.web.issues import router as issues
from src.web.layout import router as layout
from src.web.tagging import router as tagging
from src.web.tickets import router as tickets
from src.web.utes import router as utes

APP_DIR = Path(__file__).resolve().parent

start_debugger()

app = FastAPI(title="AppGrandesEventos")
# Cookie assinado guarda quem fez login; same_site="lax" barra POST vindo de outros
# sites.
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET, same_site="lax")
# Cada pasta de src/web (layout e um módulo por pasta) publica seu static/ em
# /static/<pasta>, com o nome "<pasta>_static" no url_for.
for static_dir in sorted((APP_DIR / "web").glob("*/static")):
    area = static_dir.parent.name
    app.mount(
        f"/static/{area}", StaticFiles(directory=static_dir), name=f"{area}_static"
    )
# Na ordem dos menus: moldura comum e, depois, os roteadores de cada módulo.
app.include_router(layout.router)
app.include_router(events.router)
app.include_router(event_groups.router)
app.include_router(event_labels.router)
app.include_router(common.router)
app.include_router(tagging.router)
app.include_router(emissions.router)
app.include_router(issues.router)
app.include_router(utes.router)
app.include_router(tickets.router)
app.include_router(fiscais.router)


@app.get("/health")
def health() -> dict[str, str]:
    """Responde à verificação de saúde usada pelo script de implantação.

    Args:
        None.

    Returns:
        dict[str, str]: Sempre `{"status": "ok"}` enquanto a aplicação responde.
    """
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    # A 8080 pertence ao serviço supervisionado; para depurá-lo, use
    # shell/depurar-fastapi.sh.
    uvicorn.run(app, host="127.0.0.1", port=8001)
