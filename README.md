# Camera & Pan-Tilt

Headless LAN web application for Raspberry Pi OS, a CSI camera and the Pimoroni Pan-Tilt HAT. View a shared 640×480 MJPEG stream and control brightness, contrast, saturation, sharpness, white balance, manual exposure/gain, green tint correction, image rotation, pan and tilt from a browser. Download a photo or save it to the Pi's Pictures directory.

## Install or upgrade

Close the old desktop application if it is running. On the Pi as your regular user:

    git clone https://github.com/mrjrask/pan-tilt-cam.git
    cd pan-tilt-cam
    bash install.sh

If you already cloned the repository, run:

    cd ~/pan-tilt-cam
    git pull
    bash install.sh

The installer manages APT, I2C, a dedicated Python virtual environment, Picamera2/Pimoroni dependencies, and a systemd user service enabled at boot via loginctl lingering. It replaces the installer-managed desktop shortcut, preserves existing web credentials on upgrades, and prints the LAN addresses and login details. No desktop session is required. If I2C is not ready, reboot.

Open **http://<Pi-LAN-IP>:8080/** in any browser on the same trusted LAN. Use username **camera** and the generated password displayed by the installer. Read existing settings with:

    cat ~/.local/share/camera-pan-tilt-test/config.json

The file is mode 600. HTTP Basic authentication is not encrypted over HTTP; use only a trusted private network and never forward this port to the internet. The service rejects clients outside the RFC1918 IPv4 ranges and loopback. If you need remote access, use an authenticated VPN or an HTTPS reverse proxy with suitable access restrictions. Four simultaneous live streams are supported; all viewers share camera settings and servo commands.

## Service controls

    systemctl --user status pan-tilt-cam.service
    systemctl --user restart pan-tilt-cam.service
    systemctl --user stop pan-tilt-cam.service
    systemctl --user start pan-tilt-cam.service
    journalctl --user -u pan-tilt-cam.service -f

Use a different port or servo limit:

    bash install.sh --port 8081 --limit 45

The default servo limit is ±45 degrees. Expand only after checking cable travel and mounting clearance. No movement occurs at startup; angles shown after motion are commanded positions, not sensor measurements. Support the camera before releasing servo drive. The application retries camera startup every five seconds if unavailable.

The preview's green correction and rotation are software adjustments; the saved/downloaded JPEG includes them. Image settings reset when the server restarts.

Recreate the virtual environment if necessary:

    bash install.sh --recreate-venv

## Uninstall

    bash ~/.local/share/camera-pan-tilt-test/uninstall.sh

Use --yes to skip the confirmation. This removes the installed service, app, credentials, web assets and virtual environment. Photos, APT dependencies, I2C configuration, loginctl lingering (which may be shared with other services), and the original repository clone stay. Delete the clone separately if desired.

## CI

GitHub-hosted Linux runners validate Python and Bash syntax, installer lifecycle with mocked dependencies, and authenticated HTTP API, synthetic MJPEG streaming, control range checks and JavaScript syntax. Physical camera/servo operation must still be tested on the Pi.
