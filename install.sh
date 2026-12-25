#!/usr/bin/env bash
set -Eeuo pipefail
if [[ "$(id -u)" == 0 ]]; then
    echo "Run this installer as your desktop user, without sudo." >&2
    exit 1
fi

if [[ ${1:-} == --help ]]; then
    echo "Usage: bash install.sh [--recreate-venv]"
    exit 0
fi
recreate=0
if [[ ${1:-} == --recreate-venv && $# == 1 ]]; then
    recreate=1
elif [[ $# != 0 ]]; then
    echo "Usage: bash install.sh [--recreate-venv]" >&2
    exit 1
fi

source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project="$HOME/.local/share/camera-pan-tilt-test"
venv="$project/.venv"
launcher="$HOME/.local/bin/camera-pan-tilt-test"
desktop="$HOME/.local/share/applications/camera-pan-tilt-test.desktop"
marker="camera-pan-tilt-test-managed-v1"

trap 'echo "Installation failed. Correct the error and rerun this installer." >&2' ERR

[[ -f "$source_dir/camera_pan_tilt_test.py" && -f "$source_dir/uninstall.sh" ]] || {
    echo "Keep the installer, application and uninstaller in the same extracted folder." >&2
    exit 1
}
command -v apt-get >/dev/null || {
    echo "This installer requires Raspberry Pi OS (APT)." >&2
    exit 1
}

# Never overwrite a similarly named but unrelated application.
if [[ -e "$project" || -L "$project" ]]; then
    if [[ -L "$project" || ! -d "$project" || ! -f "$project/.managed" ||
          "$(cat "$project/.managed")" != "$marker" ]]; then
        echo "Refusing to overwrite an unmanaged project: $project" >&2
        exit 1
    fi
fi
for file in "$launcher" "$desktop"; do
    if [[ -e "$file" || -L "$file" ]]; then
        if [[ -L "$file" || ! -f "$file" ]] || ! grep -Fq "$marker" "$file"; then
            echo "Refusing to overwrite an unmanaged file: $file" >&2
            exit 1
        fi
    fi
done

echo "[1/5] Installing Raspberry Pi system packages..."
sudo apt-get update
sudo apt-get install -y python3-picamera2 python3-tk python3-pil.imagetk \
    python3-venv python3-smbus i2c-tools raspi-config

echo "[2/5] Enabling I2C for the Pimoroni HAT..."
sudo raspi-config nonint do_i2c 0

echo "[3/5] Preparing the managed project and virtual environment..."
mkdir -p "$project" "$(dirname "$launcher")" "$(dirname "$desktop")"
printf '%s\n' "$marker" > "$project/.managed"
install -m 0644 "$source_dir/camera_pan_tilt_test.py" "$project/camera_pan_tilt_test.py"
install -m 0755 "$source_dir/uninstall.sh" "$project/uninstall.sh"
if [[ -L "$venv" ]]; then
    echo "Refusing to use a symbolic-link virtual environment: $venv" >&2
    exit 1
fi
if [[ -d "$venv" ]]; then
    current_version="$("$venv/bin/python" -c 'import sys; print(sys.version_info[:2])' 2>/dev/null || true)"
    system_version="$(/usr/bin/python3 -c 'import sys; print(sys.version_info[:2])')"
    if [[ "$recreate" == 1 || "$current_version" != "$system_version" ]]; then
        rm -rf -- "$venv"
    fi
elif [[ -e "$venv" ]]; then
    echo "Refusing to overwrite a non-directory virtual environment: $venv" >&2
    exit 1
fi
/usr/bin/python3 -m venv --system-site-packages "$venv"

echo "[4/5] Installing the Python dependency and checking imports..."
"$venv/bin/python" -m pip --disable-pip-version-check install pantilthat
"$venv/bin/python" -c 'import tkinter, PIL.ImageTk, picamera2, libcamera, pantilthat'
"$venv/bin/python" -m py_compile "$project/camera_pan_tilt_test.py"

echo "[5/5] Creating application menu entry and command..."
cat > "$launcher" <<'LAUNCHER'
#!/usr/bin/env bash
# camera-pan-tilt-test-managed-v1
set -e
project="$HOME/.local/share/camera-pan-tilt-test"
exec "$project/.venv/bin/python" "$project/camera_pan_tilt_test.py" "$@"
LAUNCHER
chmod 0755 "$launcher"

/usr/bin/python3 - "$desktop" "$launcher" <<'PY'
import sys
from pathlib import Path
desktop, command = sys.argv[1:]
# Desktop Entry Exec argument quoting (also escape literal percent codes).
command = command.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$").replace("%", "%%")
# The Desktop Entry parser processes backslash escaping once before Exec parsing.
command = command.replace("\\", "\\\\")
Path(desktop).write_text(
    "[Desktop Entry]\n"
    "# camera-pan-tilt-test-managed-v1\n"
    "Type=Application\n"
    "Name=Camera & Pan-Tilt Test\n"
    "Comment=Test the CSI camera and Pimoroni Pan-Tilt HAT\n"
    f'Exec="{command}"\n'
    "Icon=camera-photo\n"
    "Terminal=false\n"
    "Categories=Utility;AudioVideo;\n"
)
PY
chmod 0644 "$desktop"

echo
echo "Installation complete. Run from the application menu or:"
printf '  "%s"\n' "$launcher"
echo "To uninstall:"
printf '  bash "%s/uninstall.sh"\n' "$project"
if [[ ! -e /dev/i2c-1 ]]; then
    echo "I2C device not present yet. Reboot the Raspberry Pi before testing."
fi
