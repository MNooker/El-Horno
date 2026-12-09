#!/usr/bin/env bash
set -euo pipefail

service=el-horno.service
service_dir=$(systemctl --user show "$service" --property=WorkingDirectory --value)
if [[ -z "$service_dir" || ! -d "$service_dir" ]]; then
    echo "No se encontró la carpeta de el-horno.service." >&2
    exit 1
fi
cd -P -- "$service_dir"
if [[ "$(git rev-parse --show-toplevel 2>/dev/null || true)" != "$PWD" ]]; then
    echo "El servicio no usa este checkout. Se omitió la actualización." >&2
    exit 1
fi

export GIT_TERMINAL_PROMPT=0
git fetch --no-tags origin refs/heads/main
current=$(git rev-parse HEAD)
target=$(git rev-parse FETCH_HEAD)
if [[ "$current" == "$target" ]]; then
    exit 0
fi

if [[ -n "$(git status --porcelain)" ]] || ! git merge-base --is-ancestor "$current" "$target"; then
    echo "El checkout tiene cambios locales o diverge de main. Se omitió la actualización." >&2
    exit 1
fi

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir -- "$scratch/source" "$scratch/data"
git archive "$target" | tar -x -C "$scratch/source"
(
    cd "$scratch/source"
    export HORNO_DATA_DIR="$scratch/data" PYTHONDONTWRITEBYTECODE=1
    if command -v node >/dev/null; then
        python3 check.py
    else
        python3 -m unittest test_server
    fi
)

# Con Turso (deploy/el-horno-turso.conf) el respaldo exporta la base de la nube con el Python que tiene libsql.
# Se carga después de las pruebas: check.py nunca debe ver las credenciales reales.
python=python3
turso_env="$HOME/.config/el-horno/turso.env"
if [[ -f "$turso_env" ]]; then
    set -a
    source "$turso_env"
    set +a
    python="$HOME/.local/share/el-horno/venv/bin/python"
fi

# La unidad distribuida usa el directorio data del checkout.
# Se puede configurar explícitamente otro directorio en la unidad actualizadora.
: "${HORNO_DATA_DIR:=$PWD/data}"
if [[ -z "${TURSO_DATABASE_URL:-}" && ! -f "$HORNO_DATA_DIR/elhorno.sqlite3" ]]; then
    echo "No se encontró la base activa en el directorio configurado. Se omitió la actualización." >&2
    exit 1
fi
systemctl --user is-active --quiet "$service"
HORNO_DATA_DIR="$HORNO_DATA_DIR" "$python" backup.py
git merge --ff-only "$target"
systemctl --user restart "$service"
systemctl --user is-active --quiet "$service"
printf 'El Horno actualizado a %s\n' "$target"
