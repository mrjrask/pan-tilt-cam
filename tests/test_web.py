import base64
import http.client
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera_pan_tilt_test import Rig, Server, allowed_address, DEFAULTS

class WebTests(unittest.TestCase):
    def setUp(self):
        self.rig = Rig(45)
        self.rig.servo = Mock()
        self.server = Server(("127.0.0.1", 0), self.rig, "test-password-12345678",
                             Path(__file__).resolve().parents[1] / "web")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.auth = "Basic " + base64.b64encode(b"camera:test-password-12345678").decode()

    def tearDown(self):
        self.rig.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, route, data=None, auth=True, control=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        headers = {"Authorization": self.auth} if auth else {}
        if data is not None:
            headers["Content-Type"] = "application/json"
            if control:
                headers["X-Camera-Control"] = "1"
        try:
            conn.request(method, route, json.dumps(data) if data is not None else None, headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_auth_and_static(self):
        for path in ("/", "/api/status", "/snapshot.jpg", "/stream.mjpg", "/app.js"):
            self.assertEqual(self.request("GET", path, auth=False)[0], 401)
        for path in ("/", "/app.js", "/style.css"):
            self.assertEqual(self.request("GET", path)[0], 200)
        self.assertEqual(self.request("POST", "/api/move", {"pan": 1, "tilt": 1}, control=False)[0], 403)
        self.rig.servo.pan.assert_not_called()
        self.assertFalse(allowed_address("8.8.8.8"))
        self.assertTrue(allowed_address("192.168.1.25"))

    def test_controls(self):
        self.assertEqual(self.request("POST", "/api/image", {"tint": 1.4, "awb": "Manual"})[0], 200)
        self.assertEqual(self.rig.settings["tint"], 1.4)
        self.assertEqual(self.request("POST", "/api/image", {"tint": 9})[0], 400)
        self.assertEqual(self.request("POST", "/api/image", {"rotate": 1})[0], 400)
        self.assertEqual(self.request("POST", "/api/move", {"pan": 46, "tilt": 0})[0], 400)
        self.rig.servo.pan.assert_not_called()
        self.assertEqual(self.request("POST", "/api/move", {"pan": 21, "tilt": -10})[0], 200)
        self.rig.servo.pan.assert_called_once_with(21)
        self.rig.servo.tilt.assert_called_once_with(-10)
        self.assertEqual(self.request("POST", "/api/release", {})[0], 200)
        self.assertEqual(self.rig.servo.servo_enable.call_count, 2)
        self.assertEqual((self.rig.pan, self.rig.tilt), (None, None))
        self.assertEqual(self.request("POST", "/api/jog", {"pan": 1, "tilt": 0})[0], 503)
        self.request("POST", "/api/reset", {})
        self.assertEqual(self.rig.settings, DEFAULTS)
        self.assertTrue(self.rig.settings["rotate"])

    def test_camera_features(self):
        self.assertEqual(self.request("POST", "/api/image", {"hdr": True})[0], 400)
        self.assertEqual(self.request("POST", "/api/image", {"focus_mode": "Manual"})[0], 400)
        self.rig.capabilities.update(autofocus=True, single_focus=True, lens=[0, 10, 1],
                                     hdr=True, photo_size=[4608, 2592])
        self.rig.frame = b"sample-jpeg"
        self.assertEqual(self.request("POST", "/api/image", {"resolution": "4k"})[0], 400)
        self.assertEqual(self.request("POST", "/api/image", {"resolution": "1920x1080",
                         "hdr": True, "focus_mode": "Manual", "lens_position": 15})[0], 200)
        self.assertEqual(self.rig.settings["lens_position"], 10)
        self.assertEqual(self.request("POST", "/api/focus", {})[0], 400)
        self.assertEqual(self.request("POST", "/api/image", {"focus_mode": "Auto"})[0], 200)
        self.assertEqual(self.request("POST", "/api/focus", {})[0], 200)
        self.assertTrue(self.rig.focus_pending)
        self.rig.full_photo = Mock(return_value=b"full-resolution-jpeg")
        self.rig.save = Mock(return_value="/home/pi/Pictures/photo.jpg")
        self.assertEqual(self.request("POST", "/api/photo", {"save": False}, auth=False)[0], 401)
        self.assertEqual(self.request("POST", "/api/photo", {"save": False}, control=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/photo", {"save": 1})[0], 400)
        self.rig.full_photo.assert_not_called()
        self.assertEqual(self.request("POST", "/api/photo", {"save": False}), (200, b"full-resolution-jpeg"))
        status, body = self.request("POST", "/api/photo", {"save": True})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["saved"], "/home/pi/Pictures/photo.jpg")
        self.rig.save.assert_called_once_with(b"full-resolution-jpeg", full=True)

    def test_jog(self):
        # Unknown startup position must not cause an unexpected centering move.
        self.assertEqual(self.request("POST", "/api/jog", {"pan": 1, "tilt": 0})[0], 503)
        self.rig.servo.pan.assert_not_called()
        self.assertEqual(self.request("POST", "/api/move", {"pan": 44, "tilt": -44})[0], 200)
        self.assertEqual(self.request("POST", "/api/jog", {"pan": 5, "tilt": 0})[0], 400)
        self.assertEqual(self.request("POST", "/api/jog", {"pan": True, "tilt": 0})[0], 400)
        self.assertEqual(self.request("POST", "/api/jog", {"pan": 1, "tilt": 0}, auth=False)[0], 401)
        self.assertEqual(self.request("POST", "/api/jog", {"pan": 1, "tilt": 0}, control=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/jog", {"pan": 4, "tilt": -4})[0], 200)
        self.assertEqual((self.rig.pan, self.rig.tilt), (45, -45))
        self.rig.servo.pan.assert_called_with(45)
        self.rig.servo.tilt.assert_called_with(-45)
        counts = (self.rig.servo.pan.call_count, self.rig.servo.tilt.call_count)
        self.assertEqual(self.request("POST", "/api/jog", {"pan": 4, "tilt": -4})[0], 200)
        self.assertEqual((self.rig.servo.pan.call_count, self.rig.servo.tilt.call_count), counts)
        self.assertEqual(self.request("POST", "/api/jog", {"pan": -2, "tilt": 0})[0], 200)
        self.assertEqual((self.rig.pan, self.rig.tilt), (43, -45))
        self.assertEqual(self.rig.servo.tilt.call_count, counts[1])
        self.assertEqual(self.request("POST", "/api/jog", {"pan": 0, "tilt": 0})[0], 200)
        self.assertEqual(self.rig.pan, 43)

    def test_snapshot_and_stream(self):
        self.assertEqual(self.request("GET", "/snapshot.jpg")[0], 503)
        self.rig.frame = b"\xff\xd8synthetic-test-frame\xff\xd9"
        self.rig.sequence += 1
        self.assertEqual(self.request("GET", "/snapshot.jpg"), (200, self.rig.frame))
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.request("GET", "/stream.mjpg", headers={"Authorization": self.auth})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn("multipart/x-mixed-replace", response.getheader("Content-Type"))
            self.assertEqual(response.readline(), b"--frame\r\n")
            self.assertIn(b"image/jpeg", response.readline())
            self.assertIn(b"Content-Length", response.readline())
            self.assertEqual(response.readline(), b"\r\n")
            self.assertEqual(response.read(len(self.rig.frame)), self.rig.frame)
        finally:
            conn.close()

if __name__ == "__main__":
    unittest.main()
