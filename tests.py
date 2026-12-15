from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase, Client
import espeditor


class EditorTests(SimpleTestCase):
    def setUp(self):
        self.port_patch = patch("espeditor.list_ports.comports",
                                return_value=[SimpleNamespace(device="COM5", description="ESP32")])
        self.port_patch.start()
        self.addCleanup(self.port_patch.stop)

    def post(self, action, **kwargs):
        return self.client.post("/api/device/", {"port": "COM5", "action": action, **kwargs},
                                content_type="application/json")

    def test_index_and_ports(self):
        self.assertContains(self.client.get("/"), "ESPeditor")
        self.assertEqual(self.client.get("/api/ports/").json()["ports"][0]["device"], "COM5")

    @patch("espeditor.mp", return_value='ESPEDITOR:[["main.py",false],["lib",true]]\n')
    def test_listing(self, mock):
        response = self.post("list", path="/")
        self.assertEqual(response.json()["files"][1], {"name": "lib", "directory": True})

    @patch("espeditor.write_file", return_value="Saved /main.py")
    def test_save(self, mock):
        self.assertEqual(self.post("save", path="/main.py", text="print(123)\n").status_code, 200)
        mock.assert_called_once_with("COM5", "/main.py", "print(123)\n")

    @patch("espeditor.run_source", return_value="123\n")
    def test_run(self, mock):
        self.assertEqual(self.post("run", text="print(123)").json()["output"], "123\n")

    def test_invalid_paths_and_ports(self):
        for path in ("/../main.py", "main.py", "/foo//bar", "/"):
            self.assertEqual(self.post("save", path=path, text="").status_code, 400)
        self.assertEqual(self.post("connect", port="COM6").status_code, 400)

    def test_csrf_and_loopback(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post("/api/device/", {}).status_code, 403)
        self.assertEqual(self.client.get("/", REMOTE_ADDR="192.168.1.20").status_code, 403)

    @patch("espeditor.mp", side_effect=espeditor.DeviceError("Not MicroPython"))
    def test_firmware_error(self, mock):
        self.assertEqual(self.post("connect").status_code, 502)
