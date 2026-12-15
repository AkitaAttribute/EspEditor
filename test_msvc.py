from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.test import SimpleTestCase
import native
import msvc_tools
import espeditor


class MsvcTests(SimpleTestCase):
    def test_requires_sdk_and_real_linker(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            tools = root / "VC"
            binpath = tools / "bin" / "Hostx64" / "x64"
            binpath.mkdir(parents=True)
            for name in ("link.exe", "cl.exe"):
                (binpath / name).touch()
            lib = root / "lib"
            lib.mkdir()
            env = {"VCToolsInstallDir": str(tools), "LIB": str(lib)}
            self.assertFalse(msvc_tools.ready(env))
            for name in ("kernel32.lib", "libcmt.lib", "ucrt.lib"):
                (lib / name).touch()
            self.assertTrue(msvc_tools.ready(env))
            self.assertTrue(msvc_tools.ready({k.upper(): v for k, v in env.items()}))

    @patch("native.msvc_tools.host_environment", side_effect=msvc_tools.MsvcError("missing SDK"))
    @patch("native.command", return_value="installed")
    def test_missing_msvc_status(self, command, host):
        # Windows CI tests the actual Windows readiness branch.
        import os
        result = native.status()
        if os.name == "nt":
            self.assertFalse(result["ready"])
            self.assertIn("Microsoft C++ Build Tools / Windows SDK", result["missing"])
        else:
            self.assertTrue(result["ready"])

    @patch("native.msvc_tools.host_environment", side_effect=msvc_tools.MsvcError("missing SDK"))
    @patch("native.subprocess.run")
    def test_build_fails_before_cargo_when_missing(self, run, host):
        with self.assertRaisesRegex(espeditor.DeviceError, "missing SDK"):
            native.command(["rustup", "run", "esp", "cargo", "build"])
        run.assert_not_called()

    @patch("msvc_tools.host_environment", return_value={})
    @patch("msvc_tools.urllib.request.urlopen")
    def test_existing_install_skips_download(self, download, host):
        msvc_tools.install({})
        download.assert_not_called()
