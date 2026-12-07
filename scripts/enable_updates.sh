#!/usr/bin/env bash
set -euo pipefail

# Puede ejecutarse desde una copia temporal del repositorio oficial.
source_dir=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
service_dir=$(systemctl --user show el-horno.service --property=WorkingDirectory --value)
if [[ -z "$service_dir" || ! -d "$service_dir" ]]; then
    echo "No se pudo localizar la carpeta de el-horno.service." >&2
    exit 1
fi
cd -- "$service_dir"
service_dir=$(pwd -P)
printf 'Carpeta del servicio: %s\n' "$service_dir"
git_root=$(git rev-parse --show-toplevel 2>/dev/null || true)
if [[ "$git_root" != "$service_dir" ]]; then
    echo "La carpeta activa no es la raíz de un repositorio Git. Para actualizar esta instalación empaquetada se necesita revisar su instalar.sh. No se modificó el servidor." >&2
    exit 1
fi
origin=$(git remote get-url origin)
case "${origin%.git}" in
    https://github.com/MNooker/El-Horno|git@github.com:MNooker/El-Horno|ssh://git@github.com/MNooker/El-Horno) ;;
    *) echo "La instalación usa otro repositorio. Revisa su instalar.sh antes de activar este actualizador." >&2; exit 1 ;;
esac

# Usa la copia descargada para la primera actualización, incluso en versiones antiguas.
bash "$source_dir/scripts/update_server.sh"
test -f scripts/update_server.sh
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
install -Dm644 "$source_dir/deploy/el-horno-update.service" "$unit_dir/el-horno-update.service"
install -Dm644 "$source_dir/deploy/el-horno-update.timer" "$unit_dir/el-horno-update.timer"
systemctl --user daemon-reload
systemctl --user enable --now el-horno-update.timer
systemctl --user is-active --quiet el-horno-update.timer
systemctl --user list-timers --no-pager el-horno-update.timer
