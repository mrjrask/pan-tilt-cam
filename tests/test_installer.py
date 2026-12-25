import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

source = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="camera test ") as tmp:
    base = Path(tmp)
    home = base / "home with spaces"
    home.mkdir()
    mockbin = base / "mockbin"
    mockbin.mkdir()
    bundle = base / "bundle"
    bundle.mkdir()
    for name in ("install.sh", "uninstall.sh", "camera_pan_tilt_test.py"):
        shutil.copy2(source / name, bundle / name)
    for name in ("sudo", "apt-get"):
        p = mockbin / name
        p.write_text("#!/bin/bash\necho \"$0 $*\" >> \"$MOCK_LOG\"\nexit 0\n")
        p.chmod(0o755)
    mockpython = mockbin / "system-python"
    mockpython.write_text("""#!/usr/bin/env python3
import os, pathlib, shutil, sys
args = sys.argv[1:]
if args[:2] == ['-m', 'venv']:
    venv = pathlib.Path(args[-1])
    (venv/'bin').mkdir(parents=True, exist_ok=True)
    shutil.copy(os.path.abspath(__file__), venv/'bin/python')
    (venv/'bin/python').chmod(0o755)
elif args and args[0] == '-c' and 'version_info' in args[1]:
    print((3, 13))
elif args and args[0] == '-':
    sys.argv = args
    exec(compile(sys.stdin.read(), '<desktop>', 'exec'))
else:
    pass
""")
    mockpython.chmod(0o755)
    install = bundle / "install.sh"
    install.write_text(install.read_text().replace("/usr/bin/python3", '"$MOCK_PYTHON"'))
    env = dict(os.environ, HOME=str(home), PATH=str(mockbin) + ":" + os.environ["PATH"], MOCK_PYTHON=str(mockpython), MOCK_LOG=str(base / "commands.log"))
    project = home / ".local/share/camera-pan-tilt-test"
    launcher = home / ".local/bin/camera-pan-tilt-test"
    desktop = home / ".local/share/applications/camera-pan-tilt-test.desktop"
    photos = home / "Pictures"
    photos.mkdir()
    (photos / "camera-test.jpg").write_text("photo")
    def run(*args, expected=0):
        p = subprocess.run(["bash", *map(str,args)], env=env, capture_output=True, text=True)
        assert p.returncode == expected, p.stdout + p.stderr
        return p
    run(install)
    assert project.is_dir() and (project/".venv/bin/python").is_file()
    assert launcher.is_file() and desktop.is_file()
    assert f'Exec="{launcher}"' in desktop.read_text()
    assert "apt-get install -y" in (base/"commands.log").read_text()
    assert "raspi-config nonint do_i2c 0" in (base/"commands.log").read_text()
    sentinel = project/".venv/sentinel"
    sentinel.touch()
    run(install)
    assert sentinel.exists(), "Normal reinstall removed venv data"
    run(install, "--recreate-venv")
    assert not sentinel.exists(), "Recreate did not replace venv"
    run(project/"uninstall.sh", "--yes")
    assert not project.exists() and not launcher.exists() and not desktop.exists()
    assert (photos/"camera-test.jpg").exists()
    run(bundle/"uninstall.sh", "--yes")
    project.mkdir()
    (project/"important.txt").write_text("keep")
    run(install, expected=1)
    run(bundle/"uninstall.sh", "--yes", expected=1)
    assert (project/"important.txt").exists()
print("PASS: mocked fresh install, paths with spaces, reinstall, rebuild, uninstall, repeat uninstall, photo preservation, unmanaged folder safety.")
