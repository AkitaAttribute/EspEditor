"""ESP ROM identification and hardware-profile safety tests."""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from backend import device_detection as d
from backend.pet_flow import SAMPLE as PET_SAMPLE


def port(device, description="USB Serial Device", vid=None):
    return SimpleNamespace(device=device, description=description, vid=vid, pid=0x1001, hwid="")


def esp(mac="aa:bb:cc:dd:ee:01", board=None):
    return {"device": "COM8", "confirmed": True, "chip": "ESP32-S3",
            "mac": mac, "profile": board}


class DiscoveryTests(SimpleTestCase):
    def test_passive_ranking_does_not_claim_exact_board(self):
        ports = d.list_candidates([port("COM1", "Communications Port"),
                                   port("COM8", vid=0x303A),
                                   port("COM6", vid=0x10C4)])
        self.assertEqual([p["device"] for p in ports], ["COM8", "COM6", "COM1"])
        self.assertEqual(ports[0]["confidence"], "likely")
        self.assertIsNone(ports[0]["profile"])
        self.assertIsNone(ports[0]["chip"])
        self.assertFalse(ports[-1]["esp_candidate"])

    @patch("backend.device_detection.subprocess.run")
    @patch("backend.device_detection.registered", return_value={})
    def test_rom_read_mac(self, registry, run):
        run.return_value = SimpleNamespace(returncode=0,
            stdout="esptool.py v4.9\nChip is ESP32-S3 (revision v0.2)\nMAC: AA:BB:CC:DD:EE:01\n",
            stderr="")
        found = d.probe("COM8")
        self.assertTrue(found["confirmed"])
        self.assertEqual(found["chip"], "ESP32-S3")
        self.assertEqual(found["mac"], "aa:bb:cc:dd:ee:01")
        args = run.call_args.args[0]
        self.assertIn("read_mac", args)
        self.assertNotIn("write_flash", args)

    @patch("backend.device_detection.subprocess.run")
    def test_failed_probe_never_claims_a_chip(self, run):
        run.return_value = SimpleNamespace(returncode=2,
            stdout="Chip is ESP32-S3\nMAC: aa:bb:cc:dd:ee:01", stderr="Failed to connect")
        self.assertFalse(d.probe("COM9")["confirmed"])

    @patch("backend.device_detection.probe")
    def test_detects_generic_port_without_usb_identifiers(self, probe):
        probe.side_effect = lambda name: esp() if name == "COM8" else {"device":name,"confirmed":False,"error":"not an ESP"}
        found = d.detect([port("COM1", "Communications Port"),port("COM8", "Serial Device")])
        self.assertEqual(found[0]["device"], "COM8")
        self.assertEqual(found[0]["confidence"], "confirmed")

    def test_persisted_mac_not_port_number(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(d, "REGISTRY", Path(folder) / "devices.json"):
                d.remember("AA:BB:CC:DD:EE:01", "waveshare-epaper-169-e6")
                self.assertEqual(d.registered()["aa:bb:cc:dd:ee:01"], "waveshare-epaper-169-e6")
                self.assertEqual(json.loads(d.REGISTRY.read_text())["aa:bb:cc:dd:ee:01"],
                                 "waveshare-epaper-169-e6")

    @patch("backend.device_detection.probe", return_value=esp(board="waveshare-epaper-169-e6"))
    def test_auto_resolves_registered_board(self, probe):
        self.assertEqual(d.resolve_requested("auto", "COM8", verify=True)[0],
                         "waveshare-epaper-169-e6")
        with self.assertRaisesRegex(ValueError, "registered as"):
            d.resolve_requested("waveshare-amoled-143", "COM8", verify=True)

    @patch("backend.device_detection.probe", return_value={**esp(), "chip":"ESP32-C3"})
    def test_rejects_wrong_chip(self, probe):
        with self.assertRaisesRegex(ValueError, "not ESP32-S3"):
            d.resolve_requested("auto", "COM8", verify=True)


class DetectionApiTests(SimpleTestCase):
    @patch("espeditor.list_ports.comports", return_value=[port("COM8", vid=0x303A)])
    @patch("backend.device_detection.probe", return_value=esp())
    def test_probe_api(self, probe, ports):
        r = self.client.post("/api/devices/detect/", {},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ports"][0]["confirmed"])
        self.assertIsNone(r.json()["ports"][0]["profile"])

    @patch("espeditor.list_ports.comports", return_value=[port("COM8")])
    @patch("backend.device_detection.probe", return_value=esp())
    def test_remember_api(self, probe, ports):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(d, "REGISTRY", Path(folder) / "devices.json"):
                r = self.client.post("/api/devices/remember/",
                    {"port":"COM8", "profile":"waveshare-epaper-169-e6"},
                    content_type="application/json")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(d.registered()["aa:bb:cc:dd:ee:01"], "waveshare-epaper-169-e6")

    @patch("backend.native.build")
    def test_pet_flow_rejected_for_e6_before_build(self, build):
        r = self.client.post("/api/flow/operation/",
            {"action":"build","flow":PET_SAMPLE,"board":"waveshare-epaper-169-e6"},
            content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Virtual pet display firmware supports only", r.json()["error"])
        build.assert_not_called()

    @patch("espeditor.list_ports.comports", return_value=[port("COM8")])
    @patch("backend.device_detection.probe", return_value=esp(board="waveshare-epaper-169-e6"))
    @patch("backend.firmware.download")
    def test_wrong_factory_firmware_rejected(self, download, probe, ports):
        r = self.client.post("/api/firmware/operation/", {
            "action":"flash", "firmware":"waveshare-factory",
            "port":"COM8", "board":"auto", "confirm":"yes", "model":"1.43"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("cannot be flashed", r.json()["error"])
        download.assert_not_called()

    def test_hardware_profiles_endpoint(self):
        dct = self.client.get("/api/devices/profiles/").json()
        self.assertIn("waveshare-epaper-169-e6", [x["id"] for x in dct["profiles"]])
        self.assertEqual(self.client.get("/api/devices/picker.js").status_code, 200)
