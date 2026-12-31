#!/usr/bin/env bash
set -Eeuo pipefail

if (($#)); then
    case "$1" in
        --help|-h) printf 'Usage: %s\n' "$0"; exit 0 ;;
        *) printf 'ERROR: Unknown option: %s\n' "$1" >&2; exit 2 ;;
    esac
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
project_dir="$(cd "$script_dir/../.." && pwd)"
container_name="appeventos-fastapi"
image_name="appeventos-fastapi:debian13"
# Anexos de testes de etiquetagem, emissões e incidentes: fora do código, no /home.
attachments_dir="${APPEVENTOS_ATTACHMENTS_DIR:-$HOME/appeventos-dados/anexos}"
SSH_PASSWORD="${SSH_PASSWORD:-changeme}"
export SSH_PASSWORD

if [[ ! -d /appEventos ]]; then
    echo "ERROR: Create /appEventos on the Podman host before deploying." >&2
    exit 1
fi
if [[ ! -r "$project_dir/.python-version" ]]; then
    echo "ERROR: $project_dir/.python-version not found; it sets the image Python." >&2
    exit 1
fi
python_version="$(tr -d '[:space:]' < "$project_dir/.python-version")"
# Versão do playwright no uv.lock: o Chromium da imagem é o dessa versão.
playwright_version="$(awk '/^name = "playwright"$/ {found=1; next}
    found && /^version = / {gsub(/"/, "", $3); print $3; exit}' "$project_dir/uv.lock")"
mkdir -p "$attachments_dir"
if podman container exists "$container_name"; then
    echo "ERROR: $container_name already exists; no resources were replaced." >&2
    exit 1
fi
# Chave que assina as sessões: criada uma vez e reaproveitada nas recriações.
if [[ -z "${SESSION_SECRET:-}" ]]; then
    session_secret_file="$HOME/appeventos-dados/session-secret"
    if [[ ! -s "$session_secret_file" ]]; then
        mkdir -p "$(dirname "$session_secret_file")"
        (umask 077; od -An -N32 -tx1 /dev/urandom | tr -d ' \n' > "$session_secret_file")
    fi
    SESSION_SECRET="$(<"$session_secret_file")"
fi
export SESSION_SECRET
podman network inspect podman >/dev/null
podman build --pull=always --build-arg "PYTHON_VERSION=$python_version" \
    --build-arg "PLAYWRIGHT_VERSION=$playwright_version" \
    -t "$image_name" "$script_dir"
podman volume exists appeventos-fastapi-ssh || podman volume create appeventos-fastapi-ssh >/dev/null
podman run -d \
    --name "$container_name" --hostname appeventos-fastapi \
    --restart unless-stopped --network podman \
    -p 9087:22 -p 9088:80 \
    -e EFISCALIZA_CA_FILE \
    -e SESSION_SECRET \
    -e SSH_PASSWORD -e "APP_MODULE=${APP_MODULE:-bootstrap:app}" \
    -v /appEventos:/appEventos:z \
    -v "$attachments_dir":/var/lib/appeventos/anexos:Z \
    -v appeventos-fastapi-ssh:/var/lib/appeventos-ssh \
    "$image_name"

# A primeira subida instala as dependências do uv.lock: espera até 3 minutos.
for ((attempt=1; attempt<=90; attempt++)); do
    if podman exec "$container_name" curl --fail --silent --max-time 2 \
        http://127.0.0.1/health >/dev/null && \
        podman exec "$container_name" /bin/bash -c 'exec 3<>/dev/tcp/127.0.0.1/22'; then
        printf '%s ready. Web: http://127.0.0.1:9088/docs | SSH: port 9087\n' "$container_name"
        exit 0
    fi
    if [[ "$(podman inspect -f '{{.State.Status}}' "$container_name")" != running ]]; then
        break
    fi
    sleep 2
done
echo "ERROR: Runtime did not become ready (a 503 on /health means the project failed and the fallback app is up). Inspect podman logs $container_name; resources were retained." >&2
exit 1
