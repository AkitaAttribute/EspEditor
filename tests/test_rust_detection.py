from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace

from django.test import SimpleTestCase
from backend import native
import espeditor


class RustDetectionTests(SimpleTestCase):
    def test_command_resolves_executable_using_child_path(self):
        with TemporaryDirectory() as folder:
            exe = str(Path(folder) / "rustup.exe")
            environment = {"PATH": folder}
            with patch("backend.native.env", return_value=environment), \
                 patch("backend.native.shutil.which", return_value=exe) as which, \
                 patch("backend.native.subprocess.run", return_value=SimpleNamespace(
                     returncode=0, stdout="rustc 1.100", stderr="")) as run:
                self.assertEqual(native.command(["rustup", "run", "esp", "rustc", "--version"]), "rustc 1.100")
                which.assert_called_once_with("rustup", path=folder)
                self.assertEqual(run.call_args.args[0][0], str(Path(exe).resolve()))
                self.assertEqual(run.call_args.kwargs["env"], environment)

    @patch("backend.native.msvc_tools.host_environment", return_value={})
    @patch("backend.native.command", return_value="installed")
    def test_existing_setup(self, command, host):
        result = native.status()
        self.assertTrue(result["ready"])
        self.assertEqual(result["missing"], [])
        self.assertEqual(command.call_count, 4)

    @patch("backend.native.msvc_tools.host_environment", return_value={})
    @patch("backend.native.command")
    def test_missing_flasher_is_not_missing_rust(self, command, host):
        def check(args, **kwargs):
            if args[0] == "espflash":
                raise espeditor.DeviceError("not found")
            return "installed"
        command.side_effect = check
        result = native.status()
        self.assertFalse(result["ready"])
        self.assertEqual(result["missing"], ["ESPflash"])
        self.assertTrue(result["components"]["ESP32 Rust compiler"])
