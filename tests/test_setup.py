from unittest.mock import patch
from django.test import SimpleTestCase, Client
from backend import rust_setup


class SetupTests(SimpleTestCase):
    def test_main_controls(self):
        response = self.client.get("/")
        for label in ("Firmware to flash", "Flash selected firmware", "Install Rust setup", "Current flow (native Rust)"):
            self.assertContains(response, label)

    def test_setup_csrf(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post("/api/native/setup/", {}).status_code, 403)

    def test_status(self):
        response = self.client.get("/api/native/setup/status/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("state", response.json())

    @patch("backend.rust_setup.os.name", "posix")
    def test_unsupported_platform(self):
        self.assertEqual(self.client.post("/api/native/setup/", {}).status_code, 400)

    @patch("backend.rust_setup.os.name", "nt")
    @patch("espeditor.LOCK")
    def test_busy(self, lock):
        lock.acquire.return_value = False
        self.assertEqual(self.client.post("/api/native/setup/", {}).status_code, 409)
