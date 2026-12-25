#!/usr/bin/env bash
set -Eeuo pipefail
if [[ "$(id -u)" == 0 ]]; then
    echo "Run as the desktop user, without sudo." >&2
    exit 1
fi
if [[ ${1:-} == --help ]]; then
    echo "Usage: bash uninstall.sh [--yes]"
    exit 0
fi
if [[ $# != 0 && ( $# != 1 || ${1:-} != --yes ) ]]; then
    echo "Usage: bash uninstall.sh [--yes]" >&2
    exit 1
fi

project="$HOME/.local/share/camera-pan-tilt-test"
launcher="$HOME/.local/bin/camera-pan-tilt-test"
desktop="$HOME/.local/share/applications/camera-pan-tilt-test.desktop"
marker="camera-pan-tilt-test-managed-v1"

if [[ -e "$project" || -L "$project" ]]; then
    if [[ -L "$project" || ! -d "$project" || ! -f "$project/.managed" ||
          "$(cat "$project/.managed")" != "$marker" ]]; then
        echo "Refusing to delete an unmanaged project: $project" >&2
        exit 1
    fi
fi

echo "This removes the installed camera test application, virtual environment,"
echo "and its menu/command launchers. Close the application before continuing."
echo "Saved photos, shared system packages, I2C settings and unrelated files stay."
if [[ ${1:-} != --yes ]]; then
    read -r -p "Continue? [y/N] " answer
    [[ "$answer" == y || "$answer" == Y || "$answer" == yes ]] || {
        echo "Cancelled."
        exit 0
    }
fi

for file in "$launcher" "$desktop"; do
    if [[ -f "$file" && ! -L "$file" ]] && grep -Fq "$marker" "$file"; then
        rm -- "$file"
    elif [[ -e "$file" || -L "$file" ]]; then
        echo "Preserving unmanaged file: $file"
    fi
done

if [[ -d "$project" ]]; then
    rm -rf -- "$project"
fi
echo "Camera & Pan-Tilt Test uninstalled."
