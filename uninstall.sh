#!/usr/bin/env bash
set -Eeuo pipefail
[[ "$(id -u)" != 0 ]] || { echo "Run as the desktop user, not sudo." >&2; exit 1; }
if [[ ${1:-} == --help ]]; then echo "Usage: bash uninstall.sh [--yes]"; exit 0; fi
[[ $# == 0 || ( $# == 1 && ${1:-} == --yes ) ]] || { echo "Usage: bash uninstall.sh [--yes]" >&2; exit 1; }
project="$HOME/.local/share/camera-pan-tilt-test"
unit="$HOME/.config/systemd/user/pan-tilt-cam.service"
marker="camera-pan-tilt-test-managed-v1"
if [[ -e "$project" || -L "$project" ]]; then
    [[ ! -L "$project" && -d "$project" && -f "$project/.managed" &&
       "$(cat "$project/.managed")" == "$marker" ]] || { echo "Unmanaged project; refusing to delete." >&2; exit 1; }
fi
if [[ -e "$unit" || -L "$unit" ]]; then
    [[ -f "$unit" && ! -L "$unit" ]] && grep -Fq "$marker" "$unit" || { echo "Unmanaged service; refusing to delete." >&2; exit 1; }
fi
echo "Remove web service, application files, settings and virtual environment?"
echo "Pictures, shared APT packages, I2C settings and original clone will stay."
if [[ ${1:-} != --yes ]]; then
    read -r -p "Continue? [y/N] " answer
    [[ "$answer" == y || "$answer" == Y || "$answer" == yes ]] || exit 0
fi
if [[ -f "$unit" ]]; then
    export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    systemctl --user disable --now pan-tilt-cam.service
    rm -- "$unit"
    systemctl --user daemon-reload
fi
for file in "$HOME/.local/bin/camera-pan-tilt-test" "$HOME/.local/share/applications/camera-pan-tilt-test.desktop"; do
    if [[ -f "$file" && ! -L "$file" ]] && grep -Fq "$marker" "$file"; then
        rm -- "$file"
    fi
done
if [[ -d "$project" ]]; then rm -rf -- "$project"; fi
echo "Camera & Pan-Tilt uninstalled."
