#!/usr/bin/env bash
# Liga ou desliga o depurador no FastAPI da porta 8080, sem derrubar o contêiner.
# Com ele ligado, conecte o VS Code pela configuração "Anexar ao FastAPI (8080)".
set -Eeuo pipefail

sinalizador=/run/appeventos-fastapi/depurar
reiniciar="$(dirname "${BASH_SOURCE[0]}")/reiniciar-fastapi.sh"

case "${1:-}" in
    ligar)
        touch "$sinalizador"
        "$reiniciar"
        # Só observa a porta: uma conexão de teste seria tratada pelo debugpy como cliente.
        if ss -Hltn 'sport = :5678' | grep -q .; then
            printf 'Depurador aguardando em 127.0.0.1:5678. Use "Anexar ao FastAPI (8080)" no VS Code.\n'
        else
            printf 'O FastAPI reiniciou, mas o depurador não abriu. Confira os logs do contêiner.\n' >&2
            exit 1
        fi
        ;;
    desligar)
        rm -f "$sinalizador"
        "$reiniciar"
        printf 'Depurador desligado.\n'
        ;;
    *)
        printf 'Uso: %s ligar|desligar\n' "$0" >&2
        exit 2
        ;;
esac
