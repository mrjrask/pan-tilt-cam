# Camera & Pan-Tilt Test

Desktop testing utility for a Raspberry Pi 4 running Raspberry Pi OS with a CSI camera and Pimoroni Pan-Tilt HAT. Includes live preview, exposure, brightness, contrast, saturation, sharpness, white-balance presets, manual red/blue gains, software green-tint correction, rotation, snapshots and servo positioning.

## Install

From a terminal on the Pi, as your normal desktop user (not root):

```bash
git clone https://github.com/mrjrask/pan-tilt-cam.git
cd pan-tilt-cam
bash install.sh
```

The installer uses sudo for APT dependencies and I2C configuration, creates a dedicated system-site-packages Python virtual environment, installs the Pimoroni library, verifies Python imports, and adds an application menu entry.

Run **Camera & Pan-Tilt Test** from the desktop application menu, or run:

```bash
~/.local/bin/camera-pan-tilt-test
```

Reboot if the installer reports that I2C is not yet available.

## Camera and servo safety

The camera preview is 640×480. A photo saved by the utility is a preview frame and includes any selected software tint and rotation. Servo commands are limited to ±45° by default; the application does not move the servos at startup. Check cable slack before moving the assembly, and hold or support it before releasing the servos if necessary.

After checking mounting and cable clearance, expand the range if desired:

```bash
~/.local/bin/camera-pan-tilt-test --limit 90
```

## Update or repair

Pull the updated source in the cloned repository and rerun the installer. The environment is reused unless Python has changed or the rebuild option is supplied.

```bash
git pull
bash install.sh
# Rebuild the virtual environment instead:
bash install.sh --recreate-venv
```

## Uninstall

Close the GUI, then run:

```bash
bash ~/.local/share/camera-pan-tilt-test/uninstall.sh
```

Use `--yes` to skip the confirmation. This removes the installed project, its virtual environment and its menu and command launchers. Shared APT packages, I2C configuration, photos in Pictures, the original clone, and any earlier manually installed copies are preserved. Delete the original clone separately if no longer needed.

## Testing

```bash
python3 -m compileall -q camera_pan_tilt_test.py tests
bash -n install.sh
bash -n uninstall.sh
python3 tests/test_installer.py
```

The lifecycle test uses simulated APT, sudo and Python hardware dependencies in a temporary home directory; it does not require a camera, I2C, real package installation, or administrator privileges. CI runs on GitHub-hosted Linux runners. Manual testing on the Pi is still necessary to verify camera and servo operation.
