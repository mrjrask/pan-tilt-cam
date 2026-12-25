#!/usr/bin/env python3
"""Desktop test panel for a Raspberry Pi CSI camera and Pimoroni Pan-Tilt HAT."""

import argparse
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path
from datetime import datetime

from PIL import Image, ImageTk, ImageOps
from picamera2 import Picamera2
from libcamera import controls

try:
    import pantilthat
except ImportError:
    pantilthat = None

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--limit", type=int, choices=range(5, 91), default=45,
                    metavar="5-90", help="maximum pan/tilt travel in degrees")
args = parser.parse_args()

root = tk.Tk()
root.title("Camera & Pan-Tilt Test")
root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=1)
camera = None
try:
    camera = Picamera2()
    camera.configure(camera.create_preview_configuration(
        main={"size": (640, 480), "format": "BGR888"}))
    camera.start()
except Exception as exc:
    if camera:
        camera.close()
    messagebox.showerror("Camera error", str(exc))
    root.destroy()
    raise SystemExit(1)

supported = camera.camera_controls
latest_image = None
pending = None
closing = False
servo_used = False

layout = ttk.Frame(root, padding=10)
layout.grid(sticky="nsew")
layout.columnconfigure(0, weight=1)
layout.rowconfigure(0, weight=1)
left = ttk.Frame(layout)
left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
right = ttk.Frame(layout)
right.grid(row=0, column=1, sticky="ns")
preview = ttk.Label(left, anchor="center")
preview.pack(fill="both", expand=True)
metadata = tk.StringVar(value="Waiting for camera...")
ttk.Label(left, textvariable=metadata, wraplength=640).pack(pady=5)
status = tk.StringVar(value="Ready. Servos have not been moved.")
ttk.Label(layout, textvariable=status, wraplength=950).grid(
    row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))

def scale(parent, label, low, high, initial, step, callback=None):
    variable = tk.DoubleVar(value=initial)
    widget = tk.Scale(parent, label=label, from_=low, to=high,
                      resolution=step, orient="horizontal", length=260,
                      variable=variable, command=callback)
    widget.pack(fill="x")
    return variable, widget

def bounds(name, low, high, initial):
    if name in supported:
        actual_low, actual_high, _ = supported[name]
        low = max(low, float(actual_low))
        high = min(high, float(actual_high))
        if high < low:
            low, high = float(actual_low), float(actual_high)
    return low, high, min(high, max(low, initial))

def queue_camera(*_):
    global pending
    if closing:
        return
    if pending is not None:
        root.after_cancel(pending)
    pending = root.after(100, apply_camera)

def apply_camera():
    global pending
    pending = None
    auto = awb.get() != "Manual"
    values = {name: var.get() for name, (var, _) in image_controls.items()}
    values["AwbEnable"] = auto
    if auto:
        values["AwbMode"] = getattr(controls.AwbModeEnum, awb.get())
    else:
        values["ColourGains"] = (red.get(), blue.get())
    values["AeEnable"] = auto_exposure.get()
    if not auto_exposure.get():
        values["ExposureTime"] = round(exposure.get() * 1000)
        values["AnalogueGain"] = gain.get()
    values = {k: v for k, v in values.items() if k in supported}
    for widget, enabled in [
        (red_widget, not auto and "ColourGains" in supported),
        (blue_widget, not auto and "ColourGains" in supported),
        (exposure_widget, not auto_exposure.get() and "ExposureTime" in supported),
        (gain_widget, not auto_exposure.get() and "AnalogueGain" in supported),
    ]:
        widget.configure(state="normal" if enabled else "disabled")
    try:
        camera.set_controls(values)
    except Exception as exc:
        status.set(f"Camera control error: {exc}")

camera_box = ttk.LabelFrame(right, text="Camera adjustments", padding=6)
camera_box.pack(fill="x")
image_controls = {}
defaults = {"Brightness": 0.0, "Contrast": 1.0,
            "Saturation": 1.0, "Sharpness": 1.0}
for name, low, high in [
    ("Brightness", -1, 1), ("Contrast", 0, 3),
    ("Saturation", 0, 3), ("Sharpness", 0, 4),
]:
    lo, hi, initial = bounds(name, low, high, defaults[name])
    var, widget = scale(camera_box, name, lo, hi, initial, 0.05, queue_camera)
    image_controls[name] = (var, widget)
    if name not in supported:
        widget.configure(state="disabled")

# Software green-channel correction, independent of the camera's AWB.
tint, _ = scale(camera_box, "Green tint correction (preview)", 0.5, 2, 1, 0.05)

wb_box = ttk.LabelFrame(left, text="White balance / exposure", padding=6)
wb_box.pack(fill="x")
wb_row = ttk.Frame(wb_box)
wb_row.pack(fill="x")
awb = tk.StringVar(value="Auto")
ttk.Label(wb_row, text="White balance:").pack(side="left")
awb_modes = [name for name in
             ("Auto", "Tungsten", "Fluorescent", "Indoor", "Daylight", "Cloudy")
             if hasattr(controls.AwbModeEnum, name)] + ["Manual"]
choice = ttk.Combobox(wb_row, values=awb_modes, textvariable=awb,
                      state="readonly", width=14)
choice.pack(side="left", padx=5)
choice.bind("<<ComboboxSelected>>", queue_camera)
auto_exposure = tk.BooleanVar(value=True)
ttk.Checkbutton(wb_row, text="Auto exposure", variable=auto_exposure,
                command=queue_camera).pack(side="right")
manual = ttk.Frame(wb_box)
manual.pack(fill="x")
wb_sliders = ttk.Frame(manual)
wb_sliders.pack(side="left", fill="x", expand=True)
ae_sliders = ttk.Frame(manual)
ae_sliders.pack(side="left", fill="x", expand=True)
red, red_widget = scale(wb_sliders, "Red gain", 0.1, 4, 1.5, 0.05, queue_camera)
blue, blue_widget = scale(wb_sliders, "Blue gain", 0.1, 4, 1.5, 0.05, queue_camera)
lo, hi, initial = bounds("ExposureTime", 100, 33000, 10000)
exposure, exposure_widget = scale(ae_sliders, "Exposure (ms)", lo/1000,
                                  hi/1000, initial/1000, 0.1, queue_camera)
lo, hi, initial = bounds("AnalogueGain", 1, 8, 1)
gain, gain_widget = scale(ae_sliders, "Analogue gain", lo, hi, initial,
                          0.1, queue_camera)

hat_box = ttk.LabelFrame(right, text=f"Pan-Tilt HAT (±{args.limit}°)", padding=6)
hat_box.pack(fill="x", pady=(6, 0))
pan, _ = scale(hat_box, "Pan (degrees)", -args.limit, args.limit, 0, 1)
tilt, _ = scale(hat_box, "Tilt (degrees)", -args.limit, args.limit, 0, 1)

def move():
    global servo_used
    if pantilthat is None:
        status.set("Pan-Tilt library missing. Install pantilthat in your virtual environment.")
        return
    try:
        servo_used = True
        pantilthat.pan(round(pan.get()))
        pantilthat.tilt(round(tilt.get()))
        status.set(f"Commanded pan {pan.get():.0f}°, tilt {tilt.get():.0f}°.")
    except Exception as exc:
        status.set(f"Pan-Tilt error: {exc}. Check I2C, HAT and power.")

def center():
    pan.set(0)
    tilt.set(0)
    move()

def release():
    if pantilthat is None:
        return
    errors = []
    for index in (1, 2):
        try:
            pantilthat.servo_enable(index, False)
        except Exception as exc:
            errors.append(str(exc))
    status.set("Servo drive released." if not errors else
               "Servo release error: " + "; ".join(errors))

ttk.Button(hat_box, text="Move to angles", command=move).pack(fill="x")
buttons = ttk.Frame(hat_box)
buttons.pack(fill="x", pady=4)
ttk.Button(buttons, text="Center", command=center).pack(side="left", expand=True, fill="x")
ttk.Button(buttons, text="Release servos", command=release).pack(side="left", expand=True, fill="x")
ttk.Label(hat_box, text="Check ribbon-cable slack before moving.",
          wraplength=260).pack()

def reset():
    for name, (var, _) in image_controls.items():
        lo, hi, initial = bounds(name, -1 if name == "Brightness" else 0,
                                 1 if name == "Brightness" else 4, defaults[name])
        var.set(initial)
    tint.set(1)
    awb.set("Auto")
    auto_exposure.set(True)
    red.set(1.5)
    blue.set(1.5)
    exposure.set(bounds("ExposureTime", 100, 33000, 10000)[2] / 1000)
    gain.set(bounds("AnalogueGain", 1, 8, 1)[2])
    flip.set(False)
    queue_camera()
    status.set("Image controls reset; servo positions unchanged.")

def snapshot():
    if latest_image is None:
        return
    try:
        folder = Path.home() / "Pictures"
        folder.mkdir(exist_ok=True)
        path = folder / f"camera-test-{datetime.now():%Y%m%d-%H%M%S-%f}.jpg"
        latest_image.save(path, quality=95)
        status.set(f"Saved {path}")
    except Exception as exc:
        status.set(f"Snapshot error: {exc}")

bottom = ttk.Frame(right)
bottom.pack(fill="x", pady=6)
flip = tk.BooleanVar(value=False)
ttk.Checkbutton(bottom, text="Rotate preview 180°", variable=flip).pack(anchor="w")
ttk.Button(bottom, text="Reset image controls", command=reset).pack(fill="x")
ttk.Button(bottom, text="Save preview photo", command=snapshot).pack(fill="x")

def refresh():
    global latest_image
    if closing:
        return
    try:
        request = camera.capture_request()
        try:
            image = Image.fromarray(request.make_array("main")).copy()
            info = request.get_metadata()
        finally:
            request.release()
        if tint.get() != 1:
            r, g, b = image.split()
            g = g.point([min(255, round(i * tint.get())) for i in range(256)])
            image = Image.merge("RGB", (r, g, b))
        if flip.get():
            image = ImageOps.flip(ImageOps.mirror(image))
        latest_image = image
        shown = ImageTk.PhotoImage(image.resize((480, 360), Image.Resampling.LANCZOS))
        preview.configure(image=shown)
        preview.image = shown
        duration = info.get("FrameDuration", 0)
        gains = info.get("ColourGains", (0, 0))
        metadata.set(
            f"640×480 | {1e6/duration if duration else 0:.1f} fps (sensor) | "
            f"Exposure {info.get('ExposureTime', 0)/1000:.1f} ms | "
            f"Gain {info.get('AnalogueGain', 0):.2f} | "
            f"WB R {gains[0]:.2f}, B {gains[1]:.2f}")
    except Exception as exc:
        status.set(f"Preview error: {exc}")
    root.after(40, refresh)

def close():
    global closing
    closing = True
    if pending is not None:
        root.after_cancel(pending)
    if servo_used:
        release()
    try:
        camera.stop()
        camera.close()
    finally:
        root.destroy()

root.protocol("WM_DELETE_WINDOW", close)
apply_camera()
root.after(100, refresh)
root.mainloop()
