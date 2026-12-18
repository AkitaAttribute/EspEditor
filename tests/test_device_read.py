from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from backend.flow_compiler import SAMPLE, compile_flow
from backend.flow_metadata import encode, embed, recover
from backend import device_read


class DeviceReadTests(SimpleTestCase):
    def test_metadata(self):
        data = encode(SAMPLE)
        self.assertEqual(recover(b"random" + data)[0]["flow"], SAMPLE)
        self.assertEqual(recover(data + data)[0]["flow"], SAMPLE)
        self.assertEqual(len(recover(data + data)), 1)
        self.assertEqual(recover(data.replace(b":END_", b":BAD_")), [])
        self.assertIn(data.decode("ascii"), embed(compile_flow(SAMPLE), SAMPLE))

    def test_multiple_candidates(self):
        second = deepcopy(SAMPLE)
        second["program"]["name"] = "Other"
        self.assertEqual(len(recover(encode(SAMPLE) + encode(second))), 2)

    def test_backup_read_only(self):
        with TemporaryDirectory() as directory, patch("backend.device_read.BASE", Path(directory)):
            def fake(args, timeout):
                self.assertEqual(args[6:9], ["read_flash", "0", "ALL"])
                Path(args[-1]).write_bytes(b"header" + encode(SAMPLE))
                return "Read complete"
            with patch("backend.firmware.run_tool", side_effect=fake):
                result = device_read.backup("COM5", 460800)
                self.assertEqual(result["flows"][0]["flow"], SAMPLE)
                response = self.client.get("/api/read/backup/" + result["id"] + "/")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), b"header" + encode(SAMPLE))
                response.close()

    @patch("espeditor.list_ports.comports", return_value=[SimpleNamespace(device="COM5")])
    @patch("espeditor.read_file", return_value="print(1)")
    def test_source_file(self, read_file, ports):
        r = self.client.post("/api/read/", {"action":"file","port":"COM5","path":"/main.py"}, content_type="application/json")
        self.assertEqual(r.json()["text"], "print(1)")
        read_file.assert_called_once_with("COM5", "/main.py")

    def test_page(self):
        self.assertContains(self.client.get("/"), "Read from Device")
        self.assertEqual(self.client.get("/api/read/backup/invalid/").status_code, 404)
