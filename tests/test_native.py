from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from backend.native_compiler import SAMPLE, translate, CompileError


class NativeCompilerTests(SimpleTestCase):
    def test_sample(self):
        code = translate(SAMPLE)
        self.assertIn("let mut v_counter: i32 = 0i32;", code)
        self.assertIn("while true", code)
        self.assertIn("wrapping_add", code)
        self.assertIn("delay.delay_millis", code)
        self.assertIn("#![no_std]", code)

    def test_scope_and_types(self):
        code = translate("x = 1\nfor i in range(3):\n    x += i\nif x > 0:\n    print(x)\n")
        self.assertIn("for mut v_i in (0i32)..(3i32)", code)
        for source in ("import os", "x = 1\nx = True", "if 1:\n    pass",
                       "if True:\n    x = 1\nprint(x)", "x = [1]",
                       "for x in range(2):\n    pass\nprint(x)"):
            with self.assertRaises(CompileError):
                translate(source)

    def test_string_escaping(self):
        self.assertIn(r'\u{e9}', translate('print("é")'))
        self.assertIn('println!("{}",', translate('print("{hello}")'))

    def test_translate_endpoint(self):
        result = self.client.post("/api/native/operation/",
                                  {"action":"translate","text":SAMPLE}, content_type="application/json")
        self.assertEqual(result.status_code, 200)
        self.assertIn("fn main()", result.json()["rust"])

    @patch("backend.native.build")
    @patch("espeditor.list_ports.comports", return_value=[SimpleNamespace(device="COM5")])
    def test_confirmation(self, ports, build):
        response = self.client.post("/api/native/operation/",
                                    {"action":"flash","port":"COM5","text":SAMPLE},
                                    content_type="application/json")
        self.assertEqual(response.status_code, 400)
        build.assert_not_called()

    def test_native_page(self):
        self.assertContains(self.client.get("/native/"), "Build &amp; flash")

    @patch("backend.native.post_flash_serial",return_value="runtime")
    @patch("backend.native.command",return_value="flashed")
    @patch("backend.native.build",return_value=("backend.firmware.elf","built"))
    @patch("espeditor.list_ports.comports",return_value=[SimpleNamespace(device="COM5")])
    def test_native_flash_diagnostics_option(self,ports,build,command,serial):
        for enabled in (False,True):
            r=self.client.post("/api/native/operation/",{"action":"flash","port":"COM5",
                "text":SAMPLE,"confirm":True,"diagnostics":enabled},content_type="application/json")
            self.assertEqual(r.status_code,200)
            self.assertEqual(build.call_args.kwargs["diagnostics"],enabled)
        serial.assert_called_once_with("COM5")
        self.assertContains(self.client.get("/native/"),'id="diagnostics"')

    def test_diagnostics_requires_boolean(self):
        r=self.client.post("/api/native/operation/",{"action":"build","text":SAMPLE,
            "diagnostics":"false"},content_type="application/json")
        self.assertEqual(r.status_code,400)

    @patch("backend.device_detection.resolve_requested")
    @patch("backend.device_detection.wait_download_port", return_value="COM9")
    @patch("backend.native.command", return_value="flashed")
    @patch("backend.native.build", return_value=("watch.elf", "built"))
    def test_e6_watch_manual_flash(self, build, command, wait, resolve):
        from unittest.mock import Mock
        order = Mock()
        for name, mock in (("build", build), ("wait", wait), ("resolve", resolve), ("command", command)):
            order.attach_mock(mock, name)
        resolve.return_value = ("waveshare-epaper-169-e6", None)
        r = self.client.post("/api/native/operation/", {"action":"flash", "example":"e6-watch",
            "port":"COM3", "confirm":True}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([c[0] for c in order.mock_calls], ["resolve", "build", "wait", "command"])
        self.assertFalse(resolve.call_args.kwargs["verify"])
        self.assertIn("usb-reset", command.call_args.args[0])
        self.assertIn("COM9", command.call_args.args[0])

    @patch("backend.device_detection.time.sleep")
    @patch("backend.device_detection.wait_download_port", side_effect=["COM3", "COM9"])
    def test_e6_reset_fallback(self, wait, sleep):
        from backend.device_detection import flash_download
        from espeditor import DeviceError
        from unittest.mock import Mock, call
        writer = Mock(side_effect=[DeviceError("Failed to connect to the device"), "flashed"])
        self.assertEqual(flash_download("COM3", writer), ("COM9", "flashed"))
        self.assertEqual(writer.call_args_list, [call("COM3", "usb-reset"), call("COM9", "no-reset")])

    @patch("backend.device_detection.wait_download_port", return_value="COM3")
    def test_e6_write_failure_not_retried(self, wait):
        from backend.device_detection import flash_download
        from espeditor import DeviceError
        from unittest.mock import Mock
        writer = Mock(side_effect=DeviceError("Writing flash: failed to connect"))
        with self.assertRaises(DeviceError):
            flash_download("COM3", writer)
        writer.assert_called_once()
