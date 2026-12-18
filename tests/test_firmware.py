import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from backend import firmware

class FirmwareTests(SimpleTestCase):
    def test_catalog(self):
        response = self.client.get("/api/firmware/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["firmwares"]), 4)

    def test_image_validation(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "image.bin"
            header = bytearray(24)
            header[0] = 0xE9
            header[12] = 9
            p.write_bytes(header)
            firmware.validate_image(p)
            p.write_bytes(b"not a firmware")
            with self.assertRaises(ValueError):
                firmware.validate_image(p)

    @patch("espeditor.list_ports.comports", return_value=[SimpleNamespace(device="COM5")])
    @patch("backend.firmware.download")
    @patch("backend.firmware.flash", return_value="verified")
    def test_flash_requires_confirmation(self, flash, download, ports):
        data = {"action":"flash", "firmware":"micropython", "port":"COM5", "erase":"yes"}
        self.assertEqual(self.client.post("/api/firmware/operation/", data).status_code, 400)
        flash.assert_not_called()
        data["confirm"] = "yes"
        self.assertEqual(self.client.post("/api/firmware/operation/", data).json()["output"], "verified")
        flash.assert_called_once_with("COM5", download.return_value, 0, 460800, True)

    @patch("espeditor.list_ports.comports", return_value=[SimpleNamespace(device="COM5")])
    def test_factory_model_guard(self, ports):
        response = self.client.post("/api/firmware/operation/", {
            "action":"flash","firmware":"waveshare-factory","port":"COM5","confirm":"yes"})
        self.assertEqual(response.status_code, 400)
