#!/usr/bin/env python3
"""Private LAN camera and Pimoroni Pan-Tilt HAT web controller."""
import argparse
import base64
import hmac
import io
import ipaddress
import json
import math
import signal
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

DEFAULTS = dict(brightness=0.0, contrast=1.0, saturation=1.0, sharpness=1.0,
                tint=1.0, awb="Auto", red=1.5, blue=1.5, auto_exposure=True,
                exposure_ms=10.0, gain=1.0, rotate=True)
RANGES = dict(brightness=(-1, 1), contrast=(0, 3), saturation=(0, 3),
              sharpness=(0, 4), tint=(.5, 2), red=(.1, 4), blue=(.1, 4),
              exposure_ms=(.1, 33), gain=(1, 8))
AWB = ("Auto", "Tungsten", "Fluorescent", "Indoor", "Daylight", "Cloudy", "Manual")
LAN = tuple(ipaddress.ip_network(net) for net in
            ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))

def allowed_address(address):
    try:
        return any(ipaddress.ip_address(address) in net for net in LAN)
    except ValueError:
        return False

def validate_image(data):
    if not isinstance(data, dict) or not data:
        raise ValueError("Supply at least one image setting.")
    for key, val in data.items():
        if key in RANGES:
            low, high = RANGES[key]
            if type(val) not in (int, float) or not math.isfinite(val) or not low <= val <= high:
                raise ValueError(f"{key} must be between {low} and {high}.")
        elif key in ("auto_exposure", "rotate") and type(val) is bool:
            pass
        elif key == "awb" and val in AWB:
            pass
        else:
            raise ValueError(f"Invalid setting: {key}.")
    return data

def validate_angles(data, limit):
    if not isinstance(data, dict) or set(data) != {"pan", "tilt"}:
        raise ValueError("Supply pan and tilt angles.")
    for val in data.values():
        if type(val) is not int or not -limit <= val <= limit:
            raise ValueError(f"Angles must be integers from {-limit} to {limit}.")
    return data["pan"], data["tilt"]

class Rig:
    def __init__(self, limit=45):
        self.limit = limit
        self.cv = threading.Condition()
        self.servo_lock = threading.Lock()
        self.stop = threading.Event()
        self.settings = DEFAULTS.copy()
        self.revision = 0
        self.frame = None
        self.sequence = 0
        self.camera_status = "Starting camera..."
        self.control_error = ""
        self.metadata = {}
        self.servo_status = "Servos not moved."
        self.pan = self.tilt = None
        self.servo = None
        self.worker = None

    def start(self):
        self.worker = threading.Thread(target=self.capture_loop, daemon=True)
        self.worker.start()

    def status(self):
        with self.cv:
            return dict(settings=self.settings.copy(), metadata=self.metadata.copy(),
                        camera=self.camera_status, control_error=self.control_error,
                        servo=self.servo_status, pan=self.pan, tilt=self.tilt,
                        limit=self.limit, ready=self.frame is not None)

    def update(self, data):
        values = validate_image(data)
        with self.cv:
            self.settings.update(values)
            self.revision += 1

    def _command_angles(self, pan, tilt, *, changed_only=False):
        """Caller holds servo_lock. Angles are already validated and bounded."""
        try:
            if self.servo is None:
                import pantilthat
                self.servo = pantilthat
            if not changed_only or pan != self.pan:
                self.servo.pan(pan)
                with self.cv:
                    self.pan = pan
            if not changed_only or tilt != self.tilt:
                self.servo.tilt(tilt)
                with self.cv:
                    self.tilt = tilt
            with self.cv:
                self.servo_status = f"Commanded pan {pan}°, tilt {tilt}°."
        except Exception as exc:
            with self.cv:
                self.servo_status = f"Pan-Tilt error: {exc}"
            raise RuntimeError(self.servo_status) from exc

    def move(self, data):
        pan, tilt = validate_angles(data, self.limit)
        with self.servo_lock:
            self._command_angles(pan, tilt)

    def jog(self, data):
        # Stateless incremental commands cannot continue after a client disconnects.
        pan_delta, tilt_delta = validate_angles(data, 4)
        with self.servo_lock:
            if self.pan is None or self.tilt is None:
                raise RuntimeError("Center or use manual angles before jogging.")
            if pan_delta == tilt_delta == 0:
                return
            pan = min(self.limit, max(-self.limit, self.pan + pan_delta))
            tilt = min(self.limit, max(-self.limit, self.tilt + tilt_delta))
            self._command_angles(pan, tilt, changed_only=True)

    def release(self):
        with self.servo_lock:
            if self.servo is None:
                return
            errors = []
            for channel in (1, 2):
                try:
                    self.servo.servo_enable(channel, False)
                except Exception as exc:
                    errors.append(str(exc))
            with self.cv:
                # Without powered drive the mount may sag or be moved by hand.
                self.pan = self.tilt = None
                self.servo_status = ("Servo release error: " + "; ".join(errors)
                                     if errors else "Servo drive released; position unknown.")
            if errors:
                raise RuntimeError(self.servo_status)

    def next_frame(self, seq):
        with self.cv:
            self.cv.wait_for(lambda: self.sequence != seq or self.stop.is_set(), timeout=5)
            return (self.sequence, self.frame) if self.sequence != seq else (seq, None)

    def snapshot(self):
        with self.cv:
            return self.frame

    def save(self):
        frame = self.snapshot()
        if frame is None:
            raise RuntimeError("Camera has not provided a frame yet.")
        folder = Path.home() / "Pictures"
        folder.mkdir(exist_ok=True)
        path = folder / f"camera-test-{datetime.now():%Y%m%d-%H%M%S-%f}.jpg"
        path.write_bytes(frame)
        return str(path)

    @staticmethod
    def native_controls(camera, s, controls):
        values = dict(Brightness=s["brightness"], Contrast=s["contrast"],
                      Saturation=s["saturation"], Sharpness=s["sharpness"],
                      AwbEnable=s["awb"] != "Manual", AeEnable=s["auto_exposure"])
        if s["awb"] == "Manual":
            values["ColourGains"] = (s["red"], s["blue"])
        else:
            values["AwbMode"] = getattr(controls.AwbModeEnum, s["awb"])
        if not s["auto_exposure"]:
            values.update(ExposureTime=round(s["exposure_ms"] * 1000), AnalogueGain=s["gain"])
        supported = camera.camera_controls
        for name in ("Brightness", "Contrast", "Saturation", "Sharpness", "ExposureTime", "AnalogueGain"):
            if name in values and name in supported:
                low, high, _ = supported[name]
                values[name] = min(high, max(low, values[name]))
        return {key: value for key, value in values.items() if key in supported}

    def capture_loop(self):
        while not self.stop.is_set():
            camera = None
            try:
                from picamera2 import Picamera2
                from libcamera import controls
                from PIL import Image, ImageOps
                camera = Picamera2()
                camera.configure(camera.create_preview_configuration(
                    main={"size": (640, 480), "format": "BGR888"}))
                camera.start()
                applied = -1
                while not self.stop.is_set():
                    with self.cv:
                        s, revision = self.settings.copy(), self.revision
                    if revision != applied:
                        try:
                            camera.set_controls(self.native_controls(camera, s, controls))
                            with self.cv:
                                self.control_error = ""
                        except Exception as exc:
                            with self.cv:
                                self.control_error = str(exc)
                        applied = revision
                    request = camera.capture_request()
                    try:
                        image = Image.fromarray(request.make_array("main")).copy()
                        info = request.get_metadata()
                    finally:
                        request.release()
                    if s["tint"] != 1:
                        r, g, b = image.split()
                        g = g.point([min(255, round(i*s["tint"])) for i in range(256)])
                        image = Image.merge("RGB", (r, g, b))
                    if s["rotate"]:
                        image = ImageOps.flip(ImageOps.mirror(image))
                    out = io.BytesIO()
                    image.save(out, format="JPEG", quality=82)
                    duration = info.get("FrameDuration", 0)
                    gains = info.get("ColourGains", (0, 0))
                    with self.cv:
                        self.frame = out.getvalue()
                        self.sequence += 1
                        self.metadata = dict(fps=round(1e6/duration, 1) if duration else 0,
                            exposure_ms=round(info.get("ExposureTime", 0)/1000, 2),
                            gain=round(info.get("AnalogueGain", 0), 2),
                            red=round(gains[0], 2), blue=round(gains[1], 2))
                        self.camera_status = "Live"
                        self.cv.notify_all()
                    self.stop.wait(.045)
            except Exception as exc:
                with self.cv:
                    self.camera_status = f"Camera unavailable: {exc}"
                    self.frame, self.metadata = None, {}
                    self.sequence += 1
                    self.cv.notify_all()
            finally:
                if camera is not None:
                    try:
                        camera.stop()
                    except Exception:
                        pass
                    try:
                        camera.close()
                    except Exception:
                        pass
            self.stop.wait(5)

    def close(self):
        self.stop.set()
        with self.cv:
            self.cv.notify_all()
        if self.worker:
            self.worker.join(5)
        try:
            self.release()
        except RuntimeError:
            pass

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, rig, password, web_dir):
        super().__init__(address, Handler)
        self.rig = rig
        self.credentials = "Basic " + base64.b64encode(f"camera:{password}".encode()).decode()
        self.web_dir = Path(web_dir)
        self.stream_slots = threading.BoundedSemaphore(4)

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(15)
        return conn, addr

class Handler(BaseHTTPRequestHandler):
    server_version = "PanTiltCam"
    sys_version = ""

    def respond(self, status, body, content_type, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def report(self, status, data):
        self.respond(status, json.dumps(data).encode(), "application/json")

    def authorized(self):
        if not allowed_address(self.client_address[0]):
            self.report(403, {"error": "Private IPv4 LAN access only."})
            return False
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode(), self.server.credentials.encode()):
            self.respond(401, b"Authentication required", "text/plain",
                         (("WWW-Authenticate", 'Basic realm="Camera and Pan-Tilt"'),))
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        path = urlsplit(self.path).path
        rig = self.server.rig
        if path in ("/", "/app.js", "/style.css"):
            name, kind = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/style.css": ("style.css", "text/css; charset=utf-8"),
            }[path]
            self.respond(200, (self.server.web_dir/name).read_bytes(), kind,
                         (("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'"),))
        elif path == "/api/status":
            self.report(200, rig.status())
        elif path == "/snapshot.jpg":
            frame = rig.snapshot()
            if frame is None:
                self.report(503, {"error": "Camera is not ready."})
            else:
                self.respond(200, frame, "image/jpeg",
                    (("Content-Disposition", f'attachment; filename="camera-test-{datetime.now():%Y%m%d-%H%M%S}.jpg"'),))
        elif path == "/stream.mjpg":
            self.stream()
        else:
            self.report(404, {"error": "Not found."})

    def stream(self):
        if not self.server.stream_slots.acquire(blocking=False):
            self.report(503, {"error": "Maximum of four live viewers reached."})
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            sequence = -1
            while not self.server.rig.stop.is_set():
                sequence, frame = self.server.rig.next_frame(sequence)
                if frame:
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n"
                                     + f"Content-Length: {len(frame)}\r\n\r\n".encode()
                                     + frame + b"\r\n")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            self.server.stream_slots.release()

    def do_POST(self):
        if not self.authorized():
            return
        if (self.headers.get("X-Camera-Control") != "1" or
                self.headers.get_content_type() != "application/json"):
            self.report(403, {"error": "Control requests require the web application."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError("Invalid request length.")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
            rig = self.server.rig
            path = urlsplit(self.path).path
            if path == "/api/image":
                rig.update(data)
            elif path == "/api/reset":
                rig.update(DEFAULTS)
            elif path == "/api/move":
                rig.move(data)
            elif path == "/api/jog":
                rig.jog(data)
            elif path == "/api/release":
                rig.release()
            elif path == "/api/save":
                self.report(200, {"saved": rig.save()})
                return
            else:
                self.report(404, {"error": "Not found."})
                return
            self.report(200, rig.status())
        except (ValueError, UnicodeError, OverflowError) as exc:
            self.report(400, {"error": str(exc)})
        except (RuntimeError, OSError) as exc:
            self.report(503, {"error": str(exc)})

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.json"))
    config = json.loads(parser.parse_args().config.read_text())
    password = config["password"]
    port, limit = config.get("port", 8080), config.get("limit", 45)
    if not isinstance(password, str) or len(password) < 16 or ":" in password:
        raise ValueError("A password of at least 16 characters is required.")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Invalid port.")
    if type(limit) is not int or not 5 <= limit <= 90:
        raise ValueError("Invalid servo limit.")
    rig = Rig(limit)
    server = Server(("0.0.0.0", port), rig, password, Path(__file__).with_name("web"))

    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    rig.start()
    try:
        server.serve_forever()
    finally:
        rig.close()
        server.server_close()

if __name__ == "__main__":
    main()
