# Camera & Pan-Tilt

Headless LAN web application for Raspberry Pi OS, a CSI camera and the Pimoroni Pan-Tilt HAT. View a shared selectable-resolution MJPEG stream and control brightness, contrast, saturation, sharpness, white balance, manual exposure/gain, green tint correction, image rotation, pan and tilt from a browser. Rotation defaults to 180 degrees. Download a photo or save it to the Pi's Pictures directory.

## Install or upgrade

Close the old desktop application if it is running. On the Pi as your regular user:

    git clone https://github.com/mrjrask/pan-tilt-cam.git
    cd pan-tilt-cam
    bash install.sh

If you already installed the web service, fetch the new updater once:

    cd ~/pan-tilt-cam
    git pull --ff-only
    bash update.sh

For later updates, simply run:

    cd ~/pan-tilt-cam
    bash update.sh

The updater pulls a fast-forward Git update, stages only the web application files,
checks Python syntax using the existing environment, and restarts the installed service.
It preserves the virtual environment, APT/pip dependencies, credentials, configuration,
and photos. It refuses to overwrite tracked local Git changes and attempts to restore
the previous application files if deployment or service restart fails. Run the installer
instead if the service has not been installed yet or dependencies need updating.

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

The live preview stays visible while scrolling through the controls: beside them on wide displays, or pinned at the top on portrait phones and tablets.

### Live controller

Center or set manual angles once after startup or after releasing the servos.
Drag the joystick or hold one of the direction buttons to move continuously in bounded
steps; let go to stop. Desktop users can focus the joystick and use the arrow keys.
Choose Slow, Normal or Fast. Direction buttons, joystick, and keyboard arrows
automatically reverse both axes when 180° video rotation is enabled so movement
follows the preview. Reverse either axis independently if mounting requires an
additional adjustment. Manual angle sliders retain physical servo angles. The manual angle sliders are still available under **Manual angle controls**.
The server clamps every incremental command to the configured servo travel limit.
A lost connection cannot leave a sustained server-side move running.

The preview's green correction and 180° rotation are software adjustments; the saved/downloaded JPEG includes them. Rotation is on by default and can be toggled in Image adjustments. Image settings reset to their defaults when the server restarts.

### Camera Module 3 features

The Camera panel detects the camera model and available controls. On an IMX708
Camera Module 3 (including Wide), use:

- **Continuous autofocus** for live tracking, **Single autofocus** with Focus now
  for a stationary subject, or **Manual focus** using the lens-position slider.
  Position is in dioptres (0 is infinity); the range comes from libcamera.
- **Sensor HDR** to improve bright/dark detail. On Pi 4 this changes the IMX708
  sensor mode, not the Pi 5 ISP HDR mode. Switching HDR briefly interrupts the
  live preview; supported stills are up to 2304×1296 with HDR, or 4608×2592
  with HDR off. The available resolution is shown in the Camera panel.
- **Live resolution**: 640×480, 1280×720 or 1920×1080, depending on the camera.
  Higher resolutions use more CPU and network bandwidth and stream at lower
  frame rates. The default is 640×480. The status displays actual frame size
  and measured streaming rate.
- **Full-resolution photo** captures the largest supported still image using
  the camera, not an enlarged preview. The shared preview pauses briefly and
  then resumes. Download the JPEG directly or save it to the Pi's Pictures
  directory. Existing preview-frame capture remains available.

Focus/HDR controls are disabled when unsupported. Camera settings (including
focus, resolution and HDR) reset to defaults when the service restarts.
No extra packages are required for these features on a current Picamera2 installation.
Stop the service before running standalone rpicam utilities, then start it again.

Recreate the virtual environment if necessary:

    bash install.sh --recreate-venv

## Uninstall

    bash ~/.local/share/camera-pan-tilt-test/uninstall.sh

Use --yes to skip the confirmation. This removes the installed service, app, credentials, web assets and virtual environment. Photos, APT dependencies, I2C configuration, loginctl lingering (which may be shared with other services), and the original repository clone stay. Delete the clone separately if desired.

## CI

GitHub-hosted Linux runners validate Python and Bash syntax, installer lifecycle with mocked dependencies, and authenticated HTTP API, synthetic MJPEG streaming, control range checks JavaScript syntax, updater deployment and rollback, and responsive Chromium controls across phone, tablet, and desktop sizes. Physical camera/servo operation must still be tested on the Pi.
