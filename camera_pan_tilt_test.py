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
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

DEFAULTS = dict(brightness=0.0, contrast=1.0, saturation=1.0, sharpness=1.0,
                tint=1.0, awb="Auto", red=1.5, blue=1.5, auto_exposure=True,
                exposure_ms=10.0, gain=1.0, rotate=True,
                focus_mode="Continuous", lens_position=0.0, hdr=False,
                resolution="640x480")
RANGES = dict(brightness=(-1, 1), contrast=(0, 3), saturation=(0, 3),
              sharpness=(0, 4), tint=(.5, 2), red=(.1, 4), blue=(.1, 4),
              exposure_ms=(.1, 33), gain=(1, 8), lens_position=(0, 100))
FOCUS_MODES = ("Continuous", "Auto", "Manual")
STREAM_SIZES = {"640x480": (640, 480), "1280x720": (1280, 720), "1920x1080": (1920, 1080)}
STREAM_INTERVALS = {"640x480": .045, "1280x720": .075, "1920x1080": .12}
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
        elif key in ("auto_exposure", "rotate", "hdr") and type(val) is bool:
            pass
        elif key == "awb" and val in AWB:
            pass
        elif key == "focus_mode" and val in FOCUS_MODES:
            pass
        elif key == "resolution" and isinstance(val, str) and val in STREAM_SIZES:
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
        self.mode_error = ""
        self.capabilities = dict(model="", autofocus=False, single_focus=False, lens=None,
                                 hdr=False, resolutions=list(STREAM_SIZES), photo_size=None)
        self.focus_pending = False
        self.photo_pending = None
        self.photo_busy = False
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
                        mode_error=self.mode_error, capabilities=self.capabilities.copy(),
                        photo_busy=self.photo_busy,
                        servo=self.servo_status, pan=self.pan, tilt=self.tilt,
                        limit=self.limit, ready=self.frame is not None)

    def update(self, data):
        values = validate_image(data)
        with self.cv:
            if values.get("hdr") is True and not self.capabilities["hdr"]:
                raise ValueError("On-sensor HDR is not available for this camera.")
            if "resolution" in values and values["resolution"] not in self.capabilities["resolutions"]:
                raise ValueError("This stream resolution is not supported.")
            if values.get("focus_mode") == "Auto" and not self.capabilities["single_focus"]:
                raise ValueError("Single autofocus is not available.")
            if values.get("focus_mode") == "Manual" and self.capabilities["lens"] is None:
                raise ValueError("Manual focus is not available.")
            values = values.copy()
            if values.get("focus_mode") == "Manual" and "lens_position" not in values:
                low, high, default = self.capabilities["lens"]
                current = self.metadata.get("lens_position", default)
                values["lens_position"] = min(high, max(low, current if current is not None else default))
            if "lens_position" in values and self.capabilities["lens"] is not None:
                low, high, _ = self.capabilities["lens"]
                values["lens_position"] = min(high, max(low, values["lens_position"]))
            if any(key in values and values[key] != self.settings[key] for key in ("hdr", "resolution")):
                self.mode_error = ""
            self.settings.update(values)
            self.revision += 1

    def trigger_focus(self):
        with self.cv:
            if not self.capabilities["single_focus"] or self.settings["focus_mode"] != "Auto":
                raise ValueError("Select the Single autofocus mode first.")
            if self.frame is None or self.photo_busy:
                raise RuntimeError("Camera is not ready for autofocus.")
            self.focus_pending = True

    def full_photo(self):
        # Exactly one pending or active still capture. Hardware stays on the camera thread.
        with self.cv:
            if self.frame is None or not self.capabilities["photo_size"]:
                raise RuntimeError("Camera is not ready for a full-resolution photo.")
            if self.photo_busy:
                raise RuntimeError("A photo is already being captured.")
            future = Future()
            self.photo_pending = future
            self.photo_busy = True
        try:
            return future.result(timeout=45)
        except FutureTimeout as exc:
            future.cancel()
            with self.cv:
                if self.photo_pending is future:
                    self.photo_pending = None
                    self.photo_busy = False
            raise RuntimeError("Photo capture timed out.") from exc

    def _fail_pending_photo(self, error):
        with self.cv:
            future = self.photo_pending
            self.photo_pending = None
            if future is not None:
                self.photo_busy = False
        if future is not None and future.set_running_or_notify_cancel():
            future.set_exception(RuntimeError(str(error)))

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

    def save(self, frame=None, full=False):
        if frame is None:
            frame = self.snapshot()
        if frame is None:
            raise RuntimeError("Camera has not provided a frame yet.")
        folder = Path.home() / "Pictures"
        folder.mkdir(exist_ok=True)
        prefix = "camera-full" if full else "camera-test"
        path = folder / f"{prefix}-{datetime.now():%Y%m%d-%H%M%S-%f}.jpg"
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
        if "AfMode" in supported and hasattr(controls, "AfModeEnum"):
            values["AfMode"] = getattr(controls.AfModeEnum, s["focus_mode"])
            if s["focus_mode"] == "Manual" and "LensPosition" in supported:
                values["LensPosition"] = s["lens_position"]
        for name in ("Brightness", "Contrast", "Saturation", "Sharpness", "ExposureTime",
                     "AnalogueGain", "LensPosition"):
            if name in values and name in supported:
                low, high, _ = supported[name]
                values[name] = min(high, max(low, values[name]))
        return {key: value for key, value in values.items() if key in supported}

    @staticmethod
    def photo_size(camera, hdr):
        # Query modes before configuring the camera; Picamera2 probes the sensor.
        try:
            sizes = [tuple(mode["size"]) for mode in camera.sensor_modes if mode.get("size")]
        except Exception:
            sizes = []
        if not sizes:
            sizes = [tuple(camera.sensor_resolution)]
        if hdr:
            # IMX708 on-sensor HDR is limited to 2304 x 1296.
            sizes = [size for size in sizes if size[0] <= 2304 and size[1] <= 1296]
            if not sizes:
                sizes = [(2304, 1296)]
        return max(sizes, key=lambda size: size[0] * size[1])

    @staticmethod
    def encode(image, settings, Image, ImageOps, quality):
        if settings["tint"] != 1:
            r, g, b = image.split()
            g = g.point([min(255, round(i * settings["tint"])) for i in range(256)])
            image = Image.merge("RGB", (r, g, b))
        if settings["rotate"]:
            image = ImageOps.flip(ImageOps.mirror(image))
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=quality)
        return out.getvalue()

    def reconfiguring(self, message):
        with self.cv:
            self.camera_status = message
            self.frame = None
            self.metadata = {}
            self.sequence += 1
            self.cv.notify_all()

    def capture_still(self, camera, preview_config, settings, photo_size, controls, Image, ImageOps):
        # Stop/reconfigure the existing camera, not a second competing camera owner.
        still_settings = settings.copy()
        with self.cv:
            position = self.metadata.get("lens_position")
        if settings["focus_mode"] == "Auto" and position is not None and "LensPosition" in camera.camera_controls:
            still_settings.update(focus_mode="Manual", lens_position=position)
        self.reconfiguring("Capturing full-resolution photo; preview will resume...")
        camera.stop()
        try:
            still_config = camera.create_still_configuration(
                main={"size": photo_size, "format": "BGR888"}, buffer_count=1, queue=False)
            camera.configure(still_config)
            camera.set_controls(self.native_controls(camera, still_settings, controls))
            camera.start()
            try:
                # Give the exposure and white-balance algorithms a few frames to settle.
                for _ in range(4):
                    request = camera.capture_request()
                    request.release()
                request = camera.capture_request()
                try:
                    image = Image.fromarray(request.make_array("main")).copy()
                finally:
                    request.release()
                return self.encode(image, settings, Image, ImageOps, 94)
            finally:
                camera.stop()
        finally:
            camera.configure(preview_config)
            camera.set_controls(self.native_controls(camera, settings, controls))
            camera.start()

    def capture_loop(self):
        hdr_applied = None
        hdr_failed = False
        last_good_mode = None
        while not self.stop.is_set():
            camera = None
            retry = False
            mode = None
            try:
                from picamera2 import Picamera2
                from libcamera import controls
                from PIL import Image, ImageOps
                info = Picamera2.global_camera_info()
                if not info:
                    raise RuntimeError("No camera detected.")
                model = str(info[0].get("Model", "Unknown camera"))
                is_imx708 = "imx708" in model.lower()
                sensor_hdr = None
                if is_imx708 and not hdr_failed:
                    try:
                        from picamera2.devices.imx708 import IMX708
                        sensor_hdr = IMX708
                    except ImportError:
                        pass
                with self.cv:
                    desired_hdr = self.settings["hdr"]
                if sensor_hdr and desired_hdr != hdr_applied:
                    try:
                        # The sensor driver must be changed before opening Picamera2.
                        with sensor_hdr(0) as sensor:
                            sensor.set_sensor_hdr_mode(desired_hdr)
                        hdr_applied = desired_hdr
                    except Exception as exc:
                        hdr_failed = True
                        sensor_hdr = None
                        with self.cv:
                            self.mode_error = f"Could not change sensor HDR: {exc}"
                actual_hdr = bool(hdr_applied)
                with self.cv:
                    if self.settings["hdr"] != actual_hdr and not sensor_hdr:
                        self.settings["hdr"] = actual_hdr
                        self.revision += 1
                    self.capabilities["hdr"] = sensor_hdr is not None
                    self.capabilities["model"] = model
                    mode = (self.settings["resolution"], actual_hdr)
                camera = Picamera2(0)
                photo_size = self.photo_size(camera, actual_hdr)
                resolutions = [name for name, (w, h) in STREAM_SIZES.items()
                               if w <= photo_size[0] and h <= photo_size[1]]
                if not resolutions:
                    raise RuntimeError("Camera has no supported preview resolution.")
                with self.cv:
                    if self.settings["resolution"] not in resolutions:
                        self.settings["resolution"] = resolutions[0]
                        self.revision += 1
                    s = self.settings.copy()
                mode = (s["resolution"], actual_hdr)
                preview_config = camera.create_preview_configuration(
                    main={"size": STREAM_SIZES[s["resolution"]], "format": "BGR888"})
                camera.configure(preview_config)
                available = camera.camera_controls
                af = "AfMode" in available and hasattr(controls, "AfModeEnum")
                single = af and "AfTrigger" in available and hasattr(controls, "AfTriggerEnum")
                lens = None
                if af and "LensPosition" in available:
                    low, high, default = available["LensPosition"]
                    lens = [float(low), float(high), float(default if default is not None else low)]
                with self.cv:
                    self.capabilities.update(autofocus=af, single_focus=single, lens=lens,
                                             resolutions=resolutions, photo_size=list(photo_size))
                camera.start()
                last_good_mode = mode
                applied = -1
                last_frame_time = None
                while not self.stop.is_set():
                    with self.cv:
                        s, revision = self.settings.copy(), self.revision
                        focus = self.focus_pending
                        self.focus_pending = False
                        future = self.photo_pending
                    if (s["resolution"], s["hdr"]) != mode:
                        self._fail_pending_photo("Camera is changing resolution or HDR; retry after it is live.")
                        self.reconfiguring("Reconfiguring camera...")
                        break
                    if revision != applied or focus:
                        try:
                            values = self.native_controls(camera, s, controls)
                            if focus and s["focus_mode"] == "Auto" and single:
                                values["AfTrigger"] = controls.AfTriggerEnum.Start
                            camera.set_controls(values)
                            with self.cv:
                                self.control_error = ""
                        except Exception as exc:
                            with self.cv:
                                self.control_error = str(exc)
                        applied = revision
                    if future is not None:
                        with self.cv:
                            if self.photo_pending is future:
                                self.photo_pending = None
                            else:
                                future = None
                        if future is not None:
                            try:
                                if future.set_running_or_notify_cancel():
                                    jpeg = self.capture_still(camera, preview_config, s, photo_size,
                                                              controls, Image, ImageOps)
                                    future.set_result(jpeg)
                            except Exception as exc:
                                future.set_exception(RuntimeError(f"Full-resolution capture failed: {exc}"))
                                raise
                            finally:
                                with self.cv:
                                    self.photo_busy = False
                            applied = -1
                            last_frame_time = None
                            continue
                    request = camera.capture_request()
                    try:
                        image = Image.fromarray(request.make_array("main")).copy()
                        metadata = request.get_metadata()
                    finally:
                        request.release()
                    jpeg = self.encode(image, s, Image, ImageOps, 82)
                    duration = metadata.get("FrameDuration", 0)
                    gains = metadata.get("ColourGains", (0, 0))
                    lens_position = metadata.get("LensPosition")
                    state = metadata.get("AfState")
                    if state is not None and hasattr(controls, "AfStateEnum"):
                        try:
                            state = controls.AfStateEnum(state)
                        except (ValueError, TypeError):
                            pass
                    now = time.monotonic()
                    with self.cv:
                        self.frame = jpeg
                        self.sequence += 1
                        self.metadata = dict(fps=round(1e6/duration, 1) if duration else 0,
                            stream_fps=round(1/(now-last_frame_time), 1) if last_frame_time else 0,
                            width=image.width, height=image.height,
                            exposure_ms=round(metadata.get("ExposureTime", 0)/1000, 2),
                            gain=round(metadata.get("AnalogueGain", 0), 2),
                            red=round(gains[0], 2), blue=round(gains[1], 2),
                            lens_position=round(float(lens_position), 2) if lens_position is not None else None,
                            focus_state=getattr(state, "name", str(state)) if state is not None else None,
                            hdr=actual_hdr)
                        self.camera_status = "Live"
                        self.cv.notify_all()
                    last_frame_time = now
                    self.stop.wait(STREAM_INTERVALS[s["resolution"]])
            except Exception as exc:
                retry = True
                self._fail_pending_photo(exc)
                # Revert a failed mode change to the last working combination.
                with self.cv:
                    if mode is not None and last_good_mode is not None and mode != last_good_mode:
                        self.settings["resolution"], self.settings["hdr"] = last_good_mode
                        self.revision += 1
                        self.mode_error = f"Mode change failed; reverted: {exc}"
                self.reconfiguring(f"Camera unavailable: {exc}")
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
            if retry:
                self.stop.wait(5)

    def close(self):
        self.stop.set()
        self._fail_pending_photo("Camera service is stopping.")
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
            elif path == "/api/focus":
                rig.trigger_focus()
            elif path == "/api/photo":
                if set(data) != {"save"} or type(data["save"]) is not bool:
                    raise ValueError("Specify whether to save the photo to the Pi.")
                jpeg = rig.full_photo()
                if data["save"]:
                    self.report(200, {"saved": rig.save(jpeg, full=True)})
                else:
                    self.respond(200, jpeg, "image/jpeg",
                        (("Content-Disposition", f'attachment; filename="camera-full-{datetime.now():%Y%m%d-%H%M%S}.jpg"'),))
                return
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
