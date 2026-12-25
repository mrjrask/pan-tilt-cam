#!/usr/bin/env bash
set -Eeuo pipefail
[[ "$(id -u)" != 0 ]] || { echo "Run as your normal Pi user, not sudo." >&2; exit 1; }
port="" limit="" recreate=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --port) [[ $# -ge 2 ]] || exit 1; port="$2"; shift 2 ;;
        --limit) [[ $# -ge 2 ]] || exit 1; limit="$2"; shift 2 ;;
        --recreate-venv) recreate=1; shift ;;
        --help) echo "Usage: bash install.sh [--port 8080] [--limit 45] [--recreate-venv]"; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done
if [[ -n "$port" ]] && { [[ ! "$port" =~ ^[0-9]{1,5}$ ]] || ((10#$port < 1024 || 10#$port > 65535)); }; then
    echo "Port must be 1024-65535." >&2; exit 1
fi
if [[ -n "$limit" ]] && { [[ ! "$limit" =~ ^[0-9]{1,2}$ ]] || ((10#$limit < 5 || 10#$limit > 90)); }; then
    echo "Servo limit must be 5-90 degrees." >&2; exit 1
fi
source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project="$HOME/.local/share/camera-pan-tilt-test"
venv="$project/.venv"
unit="$HOME/.config/systemd/user/pan-tilt-cam.service"
marker="camera-pan-tilt-test-managed-v1"
config="$project/config.json"
trap 'echo "Installation failed. Correct the error and rerun the installer." >&2' ERR
for file in camera_pan_tilt_test.py uninstall.sh web/index.html web/app.js web/style.css; do
    [[ -f "$source_dir/$file" ]] || { echo "Missing source: $file" >&2; exit 1; }
done
command -v apt-get >/dev/null
command -v systemctl >/dev/null
if [[ -e "$project" || -L "$project" ]]; then
    [[ ! -L "$project" && -d "$project" && -f "$project/.managed" &&
       "$(cat "$project/.managed")" == "$marker" ]] || { echo "Unmanaged project; refusing to overwrite." >&2; exit 1; }
fi
if [[ -e "$unit" || -L "$unit" ]]; then
    [[ -f "$unit" && ! -L "$unit" ]] && grep -Fq "$marker" "$unit" || { echo "Unmanaged service; refusing to overwrite." >&2; exit 1; }
fi
[[ ! -L "$venv" && ! -L "$config" && ! -L "$project/web" ]] || { echo "Refusing symbolic-link installation paths." >&2; exit 1; }

echo "[1/5] Installing Raspberry Pi packages and enabling I2C..."
sudo apt-get update
sudo apt-get install -y python3-picamera2 python3-pil python3-venv python3-smbus i2c-tools raspi-config
sudo raspi-config nonint do_i2c 0
echo "[2/5] Preparing service and environment..."
sudo loginctl enable-linger "$(id -un)"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [[ -f "$unit" ]]; then
    systemctl --user stop pan-tilt-cam.service
fi
mkdir -p "$project/web" "$(dirname "$unit")"
printf '%s\n' "$marker" > "$project/.managed"
install -m 0644 "$source_dir/camera_pan_tilt_test.py" "$project/camera_pan_tilt_test.py"
install -m 0755 "$source_dir/uninstall.sh" "$project/uninstall.sh"
for file in index.html app.js style.css; do
    install -m 0644 "$source_dir/web/$file" "$project/web/$file"
done
if [[ -d "$venv" ]]; then
    current="$("$venv/bin/python" -c 'import sys; print(sys.version_info[:2])' 2>/dev/null || true)"
    system_version="$(/usr/bin/python3 -c 'import sys; print(sys.version_info[:2])')"
    if [[ "$recreate" == 1 || "$current" != "$system_version" ]]; then
        rm -rf -- "$venv"
    fi
elif [[ -e "$venv" ]]; then
    echo "Invalid virtual environment path." >&2; exit 1
fi
/usr/bin/python3 -m venv --system-site-packages "$venv"
echo "[3/5] Installing and validating Python dependencies..."
"$venv/bin/python" -m pip --disable-pip-version-check install pantilthat
"$venv/bin/python" -c 'import PIL.Image, picamera2, libcamera, pantilthat'
"$venv/bin/python" -m py_compile "$project/camera_pan_tilt_test.py"

echo "[4/5] Preparing persistent LAN settings..."
/usr/bin/python3 - "$config" "$port" "$limit" <<'PY'
import json, os, secrets, sys, tempfile
from pathlib import Path
path, port, limit = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
settings = json.loads(path.read_text()) if path.exists() else {
    "password": secrets.token_urlsafe(20), "port": 8080, "limit": 45,
}
if port:
    settings["port"] = int(port)
if limit:
    settings["limit"] = int(limit)
if (not isinstance(settings.get("password"), str) or len(settings["password"]) < 16
        or ":" in settings["password"]
        or type(settings.get("port")) is not int or not 1024 <= settings["port"] <= 65535
        or type(settings.get("limit")) is not int or not 5 <= settings["limit"] <= 90):
    raise ValueError("Invalid existing configuration.")
os.umask(0o077)
with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as temp:
    json.dump(settings, temp, indent=2)
    temp.write("\n")
os.replace(temp.name, path)
path.chmod(0o600)
PY
cat > "$unit" <<'UNIT'
[Unit]
Description=Camera and Pan-Tilt LAN Web Server
# camera-pan-tilt-test-managed-v1
After=network.target

[Service]
Type=simple
WorkingDirectory=%h/.local/share/camera-pan-tilt-test
ExecStart="%h/.local/share/camera-pan-tilt-test/.venv/bin/python" "%h/.local/share/camera-pan-tilt-test/camera_pan_tilt_test.py"
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
UMask=0077
TimeoutStopSec=15

[Install]
WantedBy=default.target
UNIT
chmod 0644 "$unit"
# Remove only the previous installer-managed desktop entry and launcher.
for file in "$HOME/.local/bin/camera-pan-tilt-test" "$HOME/.local/share/applications/camera-pan-tilt-test.desktop"; do
    if [[ -f "$file" && ! -L "$file" ]] && grep -Fq "$marker" "$file"; then
        rm -- "$file"
    fi
done
echo "[5/5] Starting web service..."
systemctl --user daemon-reload
systemctl --user enable --now pan-tilt-cam.service
/usr/bin/python3 - "$config" <<'PY'
import json, sys
from pathlib import Path
s = json.loads(Path(sys.argv[1]).read_text())
print(f"Open http://<Pi LAN IP>:{s['port']}/ in your browser.")
print(f"Username: camera\nPassword: {s['password']}")
PY
echo "Pi addresses: $(hostname -I 2>/dev/null || true)"
echo "Service: systemctl --user status pan-tilt-cam.service"
[[ -e /dev/i2c-1 ]] || echo "I2C device not present yet; reboot the Pi."
echo "For trusted LAN use only. Do not port-forward this HTTP service."
