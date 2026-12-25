"""Exercise the real camera worker with simulated Picamera2 and libcamera."""
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera_pan_tilt_test import Rig


class FakeImage:
    def __init__(self, size):
        self.width, self.height = size

    def copy(self):
        return self

    def save(self, out, **kwargs):
        out.write(f"{self.width}x{self.height}".encode())


class FakeCamera:
    hdr = False
    opened = False
    events = []
    model = "imx708_wide"
    sensor_resolution = (4608, 2592)
    camera_controls = {"AfMode": (0, 2, 2), "AfTrigger": (0, 1, 0),
                       "LensPosition": (0., 32., 1.), "AwbMode": (0, 6, 0)}

    @classmethod
    def global_camera_info(cls):
        return [{"Model": cls.model}]

    def __init__(self, index):
        assert not self.__class__.opened
        self.__class__.opened = True
        self.active = False
        self.events.append(("open", self.hdr))

    @property
    def sensor_modes(self):
        return [{"size": (2304, 1296)}] if self.hdr else [
            {"size": (2304, 1296)}, {"size": self.sensor_resolution}]

    def create_preview_configuration(self, main):
        return ("preview", main["size"])

    def create_still_configuration(self, main, **kwargs):
        return ("still", main["size"])

    def configure(self, config):
        assert not self.active
        self.config = config
        self.events.append(config)

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        self.__class__.opened = False
        self.events.append(("close", self.hdr))

    def set_controls(self, values):
        self.events.append(("controls", values))

    def capture_request(self):
        assert self.active
        return SimpleNamespace(make_array=lambda _: self.config[1],
            get_metadata=lambda: {"LensPosition": 2.5, "AfState": 2, "FrameDuration": 33333},
            release=lambda: None)


class FakeSensor:
    def __init__(self, index):
        assert not FakeCamera.opened

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def set_sensor_hdr_mode(self, value):
        assert not FakeCamera.opened
        FakeCamera.hdr = value
        FakeCamera.events.append(("hdr", value))


class CameraWorkerTest(unittest.TestCase):
    def wait_for(self, predicate):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.02)
        self.fail("Camera worker did not reach expected state")

    def test_focus_modes_hdr_resolution_and_photos(self):
        FakeCamera.events = []
        modules = {
            "picamera2": SimpleNamespace(Picamera2=FakeCamera),
            "picamera2.devices": SimpleNamespace(),
            "picamera2.devices.imx708": SimpleNamespace(IMX708=FakeSensor),
            "libcamera": SimpleNamespace(controls=SimpleNamespace(
                AwbModeEnum=SimpleNamespace(Auto=0),
                AfModeEnum=SimpleNamespace(Continuous=2, Auto=1, Manual=0),
                AfTriggerEnum=SimpleNamespace(Start=0))),
            "PIL": SimpleNamespace(Image=SimpleNamespace(fromarray=FakeImage),
                                   ImageOps=SimpleNamespace(flip=lambda x: x, mirror=lambda x: x)),
        }
        with patch.dict(sys.modules, modules):
            rig = Rig()
            rig.start()
            try:
                self.wait_for(lambda: rig.status()["ready"])
                self.assertEqual(rig.status()["capabilities"]["photo_size"], [4608, 2592])
                self.assertEqual(rig.snapshot(), b"640x480")
                rig.update({"resolution": "1920x1080"})
                self.wait_for(lambda: rig.snapshot() == b"1920x1080")
                rig.update({"focus_mode": "Manual"})
                self.assertEqual(rig.settings["lens_position"], 2.5)
                self.wait_for(lambda: ("controls", {"AwbMode": 0, "AfMode": 0, "LensPosition": 2.5}) in FakeCamera.events)
                rig.update({"focus_mode": "Auto"})
                rig.trigger_focus()
                self.wait_for(lambda: any(k == "controls" and v.get("AfTrigger") == 0
                                          for k, v in FakeCamera.events))
                self.assertEqual(rig.full_photo(), b"4608x2592")
                self.wait_for(lambda: rig.snapshot() == b"1920x1080")
                rig.update({"hdr": True})
                self.wait_for(lambda: rig.status()["metadata"].get("hdr") is True)
                self.assertEqual(rig.status()["capabilities"]["photo_size"], [2304, 1296])
                self.assertEqual(rig.full_photo(), b"2304x1296")
                self.wait_for(lambda: rig.snapshot() == b"1920x1080")
                rig.update({"hdr": False})
                self.wait_for(lambda: rig.status()["metadata"].get("hdr") is False)
                self.assertEqual(rig.status()["capabilities"]["photo_size"], [4608, 2592])
                self.assertIn(("still", (4608, 2592)), FakeCamera.events)
                self.assertIn(("still", (2304, 1296)), FakeCamera.events)
                self.assertEqual([v for k, v in FakeCamera.events if k == "hdr"], [False, True, False])
            finally:
                rig.close()
            self.assertFalse(FakeCamera.opened)


if __name__ == "__main__":
    unittest.main()
