#!/usr/bin/env bash
set -Eeuo pipefail
[[ "$(id -u)" != 0 ]] || { echo "Run as your regular Pi user, not sudo." >&2; exit 1; }
source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project="$HOME/.local/share/camera-pan-tilt-test"
unit="$HOME/.config/systemd/user/pan-tilt-cam.service"
marker="camera-pan-tilt-test-managed-v1"
service="pan-tilt-cam.service"
if [[ ${1:-} == --help ]]; then
    echo "Usage: bash update.sh"
    echo "Pulls Git updates, deploys app files, and restarts the service. No APT or pip."
    exit 0
fi
[[ $# == 0 || ( $# == 1 && ${1:-} == --deploy ) ]] || { echo "Usage: bash update.sh" >&2; exit 1; }
if [[ -L "$project" || ! -d "$project" || ! -f "$project/.managed" ||
      "$(cat "$project/.managed")" != "$marker" ||
      -L "$unit" || ! -f "$unit" ]] || ! grep -Fq "$marker" "$unit"; then
    echo "No managed web installation found. Run bash install.sh once first." >&2
    exit 1
fi
[[ -d "$project/.venv" && ! -L "$project/.venv" && -x "$project/.venv/bin/python" &&
   -f "$project/config.json" && ! -L "$project/config.json" ]] || {
    echo "Missing managed environment or configuration. Run bash install.sh to repair it." >&2
    exit 1
}
if [[ $# == 0 ]]; then
    [[ "$(git -C "$source_dir" rev-parse --show-toplevel)" == "$source_dir" ]] || {
        echo "Run update.sh from the original repository clone." >&2; exit 1;
    }
    [[ -z "$(git -C "$source_dir" status --porcelain --untracked-files=no)" ]] || {
        echo "Tracked local changes detected. Commit or stash them before updating." >&2; exit 1;
    }
    echo "[1/3] Fetching and fast-forwarding the repository..."
    git -C "$source_dir" pull --ff-only
    # Run the newly downloaded updater, including any revised deployment logic.
    exec bash "$source_dir/update.sh" --deploy
fi

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
files=(camera_pan_tilt_test.py uninstall.sh web/index.html web/app.js web/style.css)
[[ ! -L "$project/web" && -d "$project/web" ]] || { echo "Invalid installed web folder." >&2; exit 1; }
for file in "${files[@]}"; do
    [[ -f "$source_dir/$file" && -f "$project/$file" && ! -L "$project/$file" ]] || {
        echo "Missing or unmanaged application file: $file. Run install.sh to repair." >&2; exit 1;
    }
done
stage="$(mktemp -d "$project/.update.XXXXXX")"
cleanup() { rm -rf -- "$stage"; }
trap cleanup EXIT
mkdir -p "$stage/new/web" "$stage/old/web"
echo "[2/3] Staging updated application files..."
for file in "${files[@]}"; do
    mode=0644
    [[ "$file" != uninstall.sh ]] || mode=0755
    install -m "$mode" "$source_dir/$file" "$stage/new/$file"
    cp -p -- "$project/$file" "$stage/old/$file"
done
# Compile using the existing environment; never install or upgrade dependencies.
"$project/.venv/bin/python" -m py_compile "$stage/new/camera_pan_tilt_test.py"
echo "[3/3] Deploying and restarting $service..."
rollback() {
    echo "Update failed; restoring previous application files." >&2
    for file in "${files[@]}"; do
        cp -p -- "$stage/old/$file" "$project/$file" || return 1
    done
    systemctl --user restart "$service"
}
deploy() {
    for file in "${files[@]}"; do
        mv -f -- "$stage/new/$file" "$project/$file" || return 1
    done
    systemctl --user restart "$service" && systemctl --user is-active --quiet "$service"
}
if ! deploy; then
    if ! rollback; then
        echo "Rollback failed; recover the installed files from $stage/old." >&2
        trap - EXIT
    fi
    exit 1
fi
echo "Update complete. Your virtual environment, dependencies and configuration were preserved."
echo "Refresh the browser to load the updated controls."
