"""Exercise real Git fast-forward and app deployment without system package changes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FILES = ("camera_pan_tilt_test.py", "uninstall.sh", "web/index.html", "web/app.js", "web/style.css")


def main():
    with tempfile.TemporaryDirectory(prefix="pan updater ") as tmp:
        base = Path(tmp)
        seed = base / "seed"
        seed.mkdir()
        home = base / "home"
        home.mkdir()
        commands = base / "commands.log"
        fail_once = base / "fail-once"
        mock = base / "mock"
        mock.mkdir()
        env = dict(os.environ, HOME=str(home), PATH=str(mock)+":"+os.environ["PATH"],
                   GIT_AUTHOR_NAME="Update Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                   GIT_COMMITTER_NAME="Update Test", GIT_COMMITTER_EMAIL="test@example.invalid",
                   COMMANDS=str(commands), FAIL_ONCE=str(fail_once))
        for name in ("sudo", "apt-get", "pip", "pip3"):
            path = mock / name
            path.write_text('#!/bin/bash\necho "DEPENDENCY CALL $0 $*" >> "$COMMANDS"\nexit 99\n')
            path.chmod(0o755)
        systemctl = mock / "systemctl"
        systemctl.write_text("""#!/bin/bash
echo "$*" >> "$COMMANDS"
if [[ "$*" == *restart* && -f "$FAIL_ONCE" ]]; then
    rm -- "$FAIL_ONCE"
    exit 1
fi
exit 0
""")
        systemctl.chmod(0o755)

        def run(*args, cwd=None, expected=0):
            result = subprocess.run(args, env=env, cwd=cwd, capture_output=True, text=True)
            assert result.returncode == expected, (args, result.stdout, result.stderr)
            return result

        for name in (*FILES, "update.sh"):
            path = seed / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, path)
        run("git", "init", "-b", "main", cwd=seed)
        run("git", "add", ".", cwd=seed)
        run("git", "commit", "-m", "Initial", cwd=seed)
        remote = base / "remote.git"
        run("git", "clone", "--bare", str(seed), str(remote))
        run("git", "remote", "add", "origin", str(remote), cwd=seed)
        clone = base / "clone"
        run("git", "clone", str(remote), str(clone))

        project = home / ".local/share/camera-pan-tilt-test"
        (project / "web").mkdir(parents=True)
        (project / ".managed").write_text("camera-pan-tilt-test-managed-v1\n")
        for name in FILES:
            shutil.copy2(clone / name, project / name)
        config = project / "config.json"
        config.write_text(json.dumps({"password": "unchanged-test-password", "port": 8089, "limit": 40}))
        original_config = config.read_bytes()
        venv = project / ".venv"
        (venv / "bin").mkdir(parents=True)
        (venv / "bin/python").symlink_to(sys.executable)
        sentinel = venv / "keep.txt"
        sentinel.write_text("unchanged")
        unit = home / ".config/systemd/user/pan-tilt-cam.service"
        unit.parent.mkdir(parents=True)
        unit.write_text("# camera-pan-tilt-test-managed-v1\n")
        original_unit = unit.read_bytes()

        def publish(text):
            (seed / "web/app.js").write_text("// " + text + "\n")
            run("git", "add", ".", cwd=seed)
            run("git", "commit", "-m", text, cwd=seed)
            run("git", "push", "origin", "main", cwd=seed)

        publish("version two")
        run("bash", "update.sh", cwd=clone)
        assert (project / "web/app.js").read_text() == "// version two\n"
        assert (clone / "web/app.js").read_text() == "// version two\n"
        assert "restart pan-tilt-cam.service" in commands.read_text()
        assert config.read_bytes() == original_config and sentinel.read_text() == "unchanged"
        assert unit.read_bytes() == original_unit
        assert "DEPENDENCY CALL" not in commands.read_text()
        assert not list(project.glob(".update.*"))

        publish("version three")
        fail_once.touch()
        run("bash", "update.sh", cwd=clone, expected=1)
        assert (project / "web/app.js").read_text() == "// version two\n", "Rollback did not restore files"
        run("bash", "update.sh", cwd=clone)
        assert (project / "web/app.js").read_text() == "// version three\n"
        assert config.read_bytes() == original_config and sentinel.exists()

        (clone / "web/app.js").write_text("// local edit")
        run("bash", "update.sh", cwd=clone, expected=1)
        assert (clone / "web/app.js").read_text() == "// local edit"
        assert (project / "web/app.js").read_text() == "// version three\n"
        assert "DEPENDENCY CALL" not in commands.read_text()
        print("PASS: Git fast-forward, deployment, restart, rollback, credential/venv preservation, no apt/pip, dirty checkout guard")

if __name__ == "__main__":
    main()
