from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.test import SimpleTestCase
from backend import native
from backend import msvc_tools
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

    @patch("backend.native.msvc_tools.host_environment", side_effect=msvc_tools.MsvcError("missing SDK"))
    @patch("backend.native.command", return_value="installed")
    def test_missing_msvc_status(self, command, host):
        # Windows CI tests the actual Windows readiness branch.
        import os
        result = native.status()
        if os.name == "nt":
            self.assertFalse(result["ready"])
            self.assertIn("Microsoft C++ Build Tools / Windows SDK", result["missing"])
        else:
            self.assertTrue(result["ready"])

    @patch("backend.native.msvc_tools.host_environment", side_effect=msvc_tools.MsvcError("missing SDK"))
    @patch("backend.native.subprocess.run")
    def test_build_fails_before_cargo_when_missing(self, run, host):
        with self.assertRaisesRegex(espeditor.DeviceError, "missing SDK"):
            native.command(["rustup", "run", "esp", "cargo", "build"])
        run.assert_not_called()

    @patch("backend.msvc_tools.host_environment", return_value={})
    @patch("backend.msvc_tools.urllib.request.urlopen")
    def test_existing_install_skips_download(self, download, host):
        msvc_tools.install({})
        download.assert_not_called()


    def test_vswhere_with_uppercase_windows_environment(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            exe = root / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
            exe.parent.mkdir(parents=True)
            exe.touch()
            with patch("backend.msvc_tools.shutil.which", return_value=None):
                self.assertEqual(msvc_tools.vswhere({"PROGRAMFILES(X86)": folder, "PATH": ""}), exe)

    @patch("backend.msvc_tools.installations", return_value=[])
    def test_fallback_discovers_installed_tools(self, installations):
        with TemporaryDirectory() as folder:
            root = Path(folder) / "Microsoft Visual Studio" / "2022" / "BuildTools"
            script = root / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
            script.parent.mkdir(parents=True)
            script.touch()
            self.assertIn(root, msvc_tools.discover({"PROGRAMFILES": folder}))

    def test_real_windows_host_environment(self):
        import os
        if os.name != "nt":
            self.skipTest("Windows host check")
        # GitHub's Windows runner has MSVC and SDK installed. This checks real
        # discovery and activation, not just mocked file existence.
        env = msvc_tools.host_environment(os.environ.copy())
        self.assertTrue(msvc_tools.ready(env))
        self.assertTrue(msvc_tools.linker_path(env).is_file())
        # Prove the activated tools can link an actual native Rust executable.
        import shutil
        import subprocess
        rustc = shutil.which("rustc", path=env["PATH"])
        self.assertIsNotNone(rustc)
        with TemporaryDirectory() as folder:
            src = Path(folder) / "probe.rs"
            exe = Path(folder) / "probe.exe"
            src.write_text("fn main() {}", encoding="utf-8")
            result = subprocess.run([rustc, str(src), "-o", str(exe)], env=env,
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(exe.is_file())
