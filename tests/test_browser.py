"""Responsive layout and real Chromium interaction tests using a mocked rig."""
import io
import os
import re
import sys
import threading
import time
from pathlib import Path
from unittest.mock import Mock

from PIL import Image, ImageDraw
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera_pan_tilt_test import Rig, Server

SIZES = [
    ("small-phone", 320, 568, True),
    ("phone", 390, 844, True),
    ("phone-landscape", 844, 390, True),
    ("tablet-portrait", 768, 1024, True),
    ("tablet-landscape", 1024, 768, True),
    ("desktop", 1440, 900, False),
]

def check_layout(page, label):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{label} overflows horizontally"
    for selector in ("#joystick", ".dir-left", ".dir-right", "#center"):
        box = page.locator(selector).bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"] + 1, (label, selector, box)
    for button in page.locator(".dir-button").all():
        box = button.bounding_box()
        assert box and box["height"] >= 44 and box["width"] >= 44, (label, box)
    assert page.locator("#rotate").is_checked(), "Rotation should default to 180 degrees"

def stable_position(rig):
    time.sleep(.2)  # allow any already-sent, bounded request to finish
    previous = (rig.pan, rig.tilt)
    time.sleep(.3)
    assert (rig.pan, rig.tilt) == previous, "Camera kept moving after release"

def main():
    rig = Rig(45)
    rig.servo = Mock()
    image = Image.new("RGB", (640, 480), "#283d52")
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 30, 610, 450), outline="#6aa6c0", width=4)
    draw.line((0, 240, 640, 240), fill="#7190a8", width=2)
    draw.line((320, 0, 320, 480), fill="#7190a8", width=2)
    draw.text((250, 204), "MOCK CAMERA", fill="white")
    output = io.BytesIO()
    image.save(output, "JPEG")
    rig.frame = output.getvalue()
    rig.camera_status = "Live"
    rig.capabilities.update(model="imx708_wide", autofocus=True, single_focus=True,
                            lens=[0, 32, 1], hdr=True, photo_size=[4608, 2592])
    rig.full_photo = Mock(return_value=rig.frame)
    rig.save = Mock(return_value="/home/pi/Pictures/camera-full-test.jpg")
    rig.metadata = dict(fps=15, exposure_ms=10, gain=1, red=1.5, blue=1.5)
    server = Server(("127.0.0.1", 0), rig, "test-password-12345678", Path(__file__).resolve().parents[1] / "web")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    def frames():
        while not rig.stop.wait(.12):
            with rig.cv:
                rig.sequence += 1
                rig.cv.notify_all()
    threading.Thread(target=frames, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        with sync_playwright() as p:
            options = {"executable_path": os.environ["CHROMIUM_PATH"]} if os.environ.get("CHROMIUM_PATH") else {}
            browser = p.chromium.launch(headless=True, **options)
            for label, width, height, touch in SIZES:
                context = browser.new_context(viewport={"width": width, "height": height},
                    has_touch=touch, is_mobile=touch,
                    http_credentials={"username": "camera", "password": "test-password-12345678"})
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url, wait_until="domcontentloaded")
                expect(page.locator("#connection")).to_have_class(re.compile(r"\blive\b"))
                check_layout(page, label)
                if os.environ.get("SCREENSHOT_DIR"):
                    folder = Path(os.environ["SCREENSHOT_DIR"])
                    folder.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(folder / f"{label}.png"), full_page=False)
                # Check all controls remain reachable when the sticky preview is present.
                page.locator("#center").click()
                expect(page.locator("#position")).to_contain_text("P 0°")
                assert (rig.pan, rig.tilt) == (0, 0)
                if touch:
                    # Chromium touch input exercises pointer capture and touch-action.
                    pad = page.locator("#joystick")
                    expect(pad).to_have_attribute("aria-disabled", "false")
                    pad.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                    page.wait_for_timeout(150)
                    box = pad.bounding_box()
                    x, y = box["x"] + box["width"] * .77, box["y"] + box["height"] * .5
                    hit = page.evaluate("p => document.elementFromPoint(p.x, p.y)?.closest('#joystick') !== null", {"x": x, "y": y})
                    assert hit, (label, "joystick touch point obstructed", box)
                    cdp = context.new_cdp_session(page)
                    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
                    page.wait_for_timeout(450)
                    assert "active" in pad.get_attribute("class"), (label, "touch did not activate joystick", box)
                    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                    assert rig.pan < 0, f"{label}: rotated joystick did not reverse pan"
                    stable_position(rig)
                else:
                    button = page.locator(".dir-up")
                    button.scroll_into_view_if_needed()
                    box = button.bounding_box()
                    page.mouse.move(box["x"] + box["width"]/2, box["y"] + box["height"]/2)
                    page.mouse.down()
                    page.wait_for_timeout(350)
                    page.mouse.up()
                    assert rig.tilt < 0
                    stable_position(rig)
                    pad = page.locator("#joystick")
                    pad.focus()
                    page.keyboard.down("ArrowLeft")
                    page.wait_for_timeout(350)
                    page.keyboard.up("ArrowLeft")
                    assert rig.pan > 0
                    stable_position(rig)
                if not touch:
                    # On a rotated preview, an explicit axis reversal cancels
                    # automatic orientation compensation, independently per axis.
                    page.locator("#center").click()
                    expect(page.locator("#position")).to_contain_text("P 0° · T 0°")
                    page.locator("#invert-pan").check()
                    page.locator(".dir-right").press("Enter")
                    expect(page.locator("#position")).to_contain_text("P 2° · T 0°")
                    page.locator("#invert-pan").uncheck()
                    page.locator("#invert-tilt").check()
                    page.locator(".dir-up").press("Enter")
                    expect(page.locator("#position")).to_contain_text("P 2° · T 2°")
                    page.locator("#invert-tilt").uncheck()
                    # Toggle rotation off and verify original physical directions.
                    with page.expect_response(lambda response: response.url.endswith("/api/image")):
                        page.locator("#rotate").uncheck()
                    assert rig.settings["rotate"] is False
                    page.locator(".dir-right").press("Enter")
                    expect(page.locator("#position")).to_contain_text("P 4° · T 2°")
                    page.locator(".dir-up").press("Enter")
                    expect(page.locator("#position")).to_contain_text("P 4° · T 4°")
                    with page.expect_response(lambda response: response.url.endswith("/api/image")):
                        page.locator("#rotate").check()
                    assert rig.settings["rotate"] is True
                page.locator("#manual-angles summary").click()
                page.locator("#pan").fill("10")
                page.locator("#tilt").fill("-5")
                page.locator("#move").click()
                expect(page.locator("#position")).to_contain_text("P 10°")
                assert (rig.pan, rig.tilt) == (10, -5), label
                page.locator("#release").click()
                expect(page.locator("#joystick")).to_have_attribute("aria-disabled", "true")
                assert (rig.pan, rig.tilt) == (None, None)
                if not touch:
                    with page.expect_response(lambda r: r.url.endswith("/api/image")):
                        page.locator("#resolution").select_option("1920x1080")
                    assert rig.settings["resolution"] == "1920x1080"
                    with page.expect_response(lambda r: r.url.endswith("/api/image")):
                        page.locator("#hdr").check()
                    assert rig.settings["hdr"]
                    with page.expect_response(lambda r: r.url.endswith("/api/image")):
                        page.locator("#focus_mode").select_option("Manual")
                    expect(page.locator("#lens_position")).to_be_enabled()
                    with page.expect_response(lambda r: r.url.endswith("/api/image")):
                        page.locator("#lens_position").fill("2.5")
                    assert rig.settings["lens_position"] == 2.5
                    with page.expect_response(lambda r: r.url.endswith("/api/image")):
                        page.locator("#focus_mode").select_option("Auto")
                    expect(page.locator("#focus-now")).to_be_enabled()
                    with page.expect_response(lambda r: r.url.endswith("/api/focus")):
                        page.locator("#focus-now").click()
                    assert rig.focus_pending
                    with page.expect_download() as download:
                        page.locator("#photo-download").click()
                    assert download.value.suggested_filename.endswith(".jpg")
                    page.locator("#photo-save").click()
                    expect(page.locator("#photo-status")).to_contain_text("Saved")
                    rig.save.assert_called_once_with(rig.frame, full=True)
                # Even the last exposure control remains close to the visible preview.
                page.locator("#gain").scroll_into_view_if_needed()
                page.wait_for_timeout(150)
                video = page.locator(".video").bounding_box()
                assert video and video["y"] >= -1 and video["y"] + video["height"] <= height + 1, (label, video)
                assert not errors, (label, errors)
                context.close()
                print("PASS", label, flush=True)
            browser.close()
    finally:
        rig.close()
        server.shutdown()
        server.server_close()
        thread.join()

if __name__ == "__main__":
    main()
