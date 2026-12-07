"""Abre o depurador no processo do Uvicorn quando a depuração está ligada.

O serviço da porta 8080 é supervisionado e derruba o contêiner se parar, por
isso o depurador é aberto dentro dele, e o VS Code se conecta (attach). Assim as
requisições reais, que chegam pelo NGINX com a identidade do usuário, param nos
pontos de parada. Use `shell/depurar-fastapi.sh` para ligar e desligar.
"""

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# Fica fora do volume do projeto para não ser versionado nem compartilhado.
FLAG_FILE = Path("/run/appeventos-fastapi/depurar")
# Só aceita conexões de dentro do contêiner, como a do VS Code pelo Remote-SSH.
ADDRESS = ("127.0.0.1", 5678)


def start_debugger() -> bool:
    """Abre o depurador se o arquivo sinalizador existir.

    Args:
        None.

    Returns:
        bool: True se o depurador passou a aguardar conexões. False quando a
            depuração está desligada ou não pôde ser aberta, o que não impede
            a aplicação de subir.
    """
    if not FLAG_FILE.exists():
        return False
    try:
        # Abrir o depurador é a finalidade deste módulo.
        import debugpy  # noqa: T100

        debugpy.listen(ADDRESS)  # noqa: T100
    except (ImportError, OSError, RuntimeError) as error:
        # Ex.: debugpy ausente, porta ocupada por outro processo ou testes em execução.
        logger.warning("Depurador não aberto: %s", error)
        return False
    logger.warning("Depurador aguardando conexão em %s:%s.", *ADDRESS)
    return True
