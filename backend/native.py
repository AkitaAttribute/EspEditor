"""Native workspace. Compile on host, flash ELF via espflash."""
import json
import os
import shutil
import subprocess
from pathlib import Path

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from backend.native_compiler import SAMPLE, translate
from backend import operation_progress as progress
from backend import msvc_tools
from backend import device_detection

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / ".native" / "project"
TARGET = "xtensa-esp32s3-none-elf"


def windows_environment():
    """Read newly installed user/system variables without restarting Windows."""
    if os.name != "nt":
        return {}
    import winreg
    values = {}
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, r"Environment")):
        try:
            with winreg.OpenKey(hive, key) as registry:
                for name in ("Path", "CARGO_HOME", "RUSTUP_HOME"):
                    try:
                        value, _ = winreg.QueryValueEx(registry, name)
                    except OSError:
                        continue
                    if isinstance(value, str):
                        name = name.upper()
                        value = os.path.expandvars(value)
                        values[name] = os.pathsep.join(filter(None, (values.get(name), value))) if name == "PATH" else value
        except OSError:
            continue
    return values


def env():
    result = os.environ.copy()
    fresh = windows_environment()
    for name in ("CARGO_HOME", "RUSTUP_HOME"):
        if fresh.get(name) and (not result.get(name) or not Path(result[name]).exists()):
            result[name] = fresh[name]
    cargo_home = Path(result.get("CARGO_HOME", str(Path.home() / ".cargo")))
    paths = [str(ROOT / ".native" / "tools"), str(cargo_home / "bin"),
             str(Path.home() / ".cargo" / "bin")]
    if result.get("USERPROFILE"):
        paths.append(str(Path(result["USERPROFILE"]) / ".cargo" / "bin"))
    # Espup installations can also contain a bundled Xtensa GCC.
    rustup_home = Path(result.get("RUSTUP_HOME", str(Path.home() / ".rustup")))
    xtensa = rustup_home / "toolchains" / "esp" / "xtensa-esp-elf"
    for directory in sorted(xtensa.glob("*/xtensa-esp-elf/bin")):
        paths.append(str(directory))
    paths.extend([result.get("PATH", ""), fresh.get("PATH", "")])
    result["PATH"] = os.pathsep.join(dict.fromkeys(filter(None, paths)))
    return result


def resolve_tool(name, environment):
    # On Windows CreateProcess does not reliably search the PATH supplied
    # only in subprocess env. Resolve the full executable path ourselves.
    executable = shutil.which(name, path=environment.get("PATH", ""))
    if executable:
        return str(Path(executable).resolve())
    from espeditor import DeviceError
    raise DeviceError("Executable not found: " + name +
                      ". Click Install Rust setup to install the missing component.")

def command(args, cwd=None, timeout=900):
    from espeditor import DeviceError
    try:
        environment = env()
        if args[0] == "rustup" and "cargo" in args and "build" in args:
            try:
                environment = msvc_tools.host_environment(environment)
            except msvc_tools.MsvcError as exc:
                raise DeviceError(str(exc)) from exc
            if os.name == "nt":
                progress.report("Microsoft C++ host linker and Windows SDK detected.")
        executable = resolve_tool(args[0], environment)
        if progress.active():
            kind = "cargo" if "cargo" in args else "flash" if args[0] == "espflash" else ""
            progress.report("Executing: " + " ".join(args))
            result = progress.run_live([executable, *args[1:]], cwd=cwd, env=environment, timeout=timeout, kind=kind)
        else:
            result = subprocess.run([executable, *args[1:]], cwd=cwd, env=environment, capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise DeviceError("Native command timed out: " + args[0]) from exc
    except FileNotFoundError as exc:
        raise DeviceError("Tool not installed: " + args[0] + ". Use Install Rust setup in ESPeditor first.") from exc
    output = (result.stdout + "\n" + result.stderr).strip()
    if result.returncode:
        raise DeviceError(output[-24000:] or "Native command failed.")
    return output[-24000:]


def status():
    from espeditor import DeviceError
    checks = [
        ("Rustup", ["rustup", "--version"]),
        ("ESP32 Rust compiler", ["rustup", "run", "esp", "rustc", "--version"]),
        ("ESP32 Cargo", ["rustup", "run", "esp", "cargo", "--version"]),
        ("ESPflash", ["espflash", "--version"]),
    ]
    components, output = {}, []
    for label, args in checks:
        try:
            value = command(args, timeout=15)
            components[label] = True
            output.append(label + ": " + value)
        except (DeviceError, OSError) as exc:
            components[label] = False
            output.append(label + ": " + str(exc))
    if os.name == "nt":
        label = "Microsoft C++ Build Tools / Windows SDK"
        try:
            host = msvc_tools.host_environment(env())
            components[label] = True
            linker = msvc_tools.linker_path(host) if host.get("VCTOOLSINSTALLDIR") else None
            output.append(label + ": ready" + (f" ({linker})" if linker else ""))
        except (msvc_tools.MsvcError, OSError, subprocess.TimeoutExpired) as exc:
            components[label] = False
            output.append(label + ": " + str(exc))
    missing = [label for label, ok in components.items() if not ok]
    return {"ready": not missing, "components": components, "missing": missing,
            "output": "\n".join(output)}


def diagnostics_option(data):
    value = data.get("diagnostics", False)
    if type(value) is not bool:
        raise ValueError("Diagnostics must be a boolean.")
    return value


def build(source, diagnostics=False, e6_hold=False):
    progress.report("Preparing Cargo project for ESP32-S3.", "Preparing source")
    PROJECT.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / "native_project", PROJECT, dirs_exist_ok=True)
    (PROJECT / "src").mkdir(exist_ok=True)
    (PROJECT / "src" / "main.rs").write_text(source, encoding="utf-8")
    progress.report("Starting release build. Cargo may fetch dependencies on the first build.", "Compiling Rust")
    args = ["rustup", "run", "esp", "cargo", "build", "--release", "--target", TARGET]
    features = []
    if diagnostics:
        features.append("pet-diagnostics")
    if e6_hold:
        features.append("e6-experimental-hold")
    if features:
        args += ["--features", ",".join(features)]
    progress.report("Firmware diagnostics: " + ("enabled" if diagnostics else "disabled") + ".")
    output = command(args, cwd=PROJECT)
    artifact = PROJECT / "target" / TARGET / "release" / "espeditor-native"
    if not artifact.is_file():
        raise OSError("Cargo completed without producing the expected firmware ELF.")
    progress.report(f"Build complete. ELF size: {artifact.stat().st_size:,} bytes.", "Build complete")
    return artifact, output


def post_flash_serial(port):
    """Best-effort runtime diagnostic; a missing console is not a flash failure."""
    import time
    import serial
    from espeditor import serial_sample
    progress.report("Reading post-flash runtime serial output (115200 baud, 6 seconds).", "Checking runtime")
    # USB CDC/JTAG can briefly disappear during reset.
    for attempt in range(3):
        try:
            output = serial_sample(port, 115200, duration=6)
            if output.strip():
                progress.report(output)
                if "[pet]" in output and "[pet] Alive:" not in output:
                    progress.report("Pet startup heartbeat not observed; flash succeeded, but runtime operation is unverified.")
                return "\nRuntime serial output:\n" + output
        except (OSError, serial.SerialException) as exc:
            progress.report("Serial not yet available: " + str(exc))
        if attempt < 2:
            time.sleep(0.5)
    message = "No runtime serial output received. Flash completed, but firmware startup was not verified."
    progress.report(message)
    return "\n" + message


@ensure_csrf_cookie
@require_GET
def index(request):
    return render(request, "native.html")


@require_GET
def watch_example(request):
    """Bundled E6-only Rust example. The image stays in native_project/assets."""
    return JsonResponse({"rust": (ROOT / "examples" / "e6_watch.rs").read_text(encoding="utf-8"),
                         "board": "waveshare-epaper-169-e6",
                         "asset": "waveshare_e6_scene.bin"})


@require_GET
def information(request):
    return JsonResponse({"sample": SAMPLE, **status()})


@require_POST
@progress.track
def operation(request):
    from espeditor import LOCK, DeviceError, device_port, text_value
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object.")
        action = data.get("action")
        if action not in ("translate", "build", "flash"):
            raise ValueError("Unknown native action.")
        diagnostics = diagnostics_option(data)
        e6_hold = data.get("experimental_hold", data.get("example") == "e6-watch")
        if type(e6_hold) is not bool:
            raise ValueError("Experimental HOLD must be a boolean.")
        mode = data.get("mode", "friendly")
        if mode not in ("friendly", "rust"):
            raise ValueError("Unknown source mode.")
        source = ((ROOT / "examples" / "e6_watch.rs").read_text(encoding="utf-8")
                  if data.get("example") == "e6-watch" else text_value(data.get("text")))
        if data.get("example") == "e6-watch":
            mode = "rust"
            data["board"] = "waveshare-epaper-169-e6"
        rust = translate(source) if mode == "friendly" else source
        if action == "translate":
            return JsonResponse({"rust": rust})
        if not LOCK.acquire(blocking=False):
            return JsonResponse({"error": "Device or builder is busy."}, status=409)
        try:
            if action == "flash":
                port = data.get("port")
                if data.get("board") != "waveshare-epaper-169-e6":
                    port = device_port(port)
                if data.get("confirm") is not True:
                    raise ValueError("Confirm firmware replacement.")
            if "board" in data:
                selected, _ = device_detection.resolve_requested(
                    data["board"], port=data.get("port") if action == "flash" else None,
                    verify=(action == "flash" and data["board"] != "waveshare-epaper-169-e6"))
                progress.report("Target hardware: " + device_detection.PROFILES[selected]["name"])
                if selected == "waveshare-epaper-169-e6" and "WAVESHARE_E6_WATCH_V1" not in rust:
                    progress.report("E6 selected; generic Rust has no automatic E6 display driver.")
                if e6_hold:
                    progress.report("EXPERIMENTAL HOLD enabled (unvalidated on the 1.69 E6).")
            watch_source = "WAVESHARE_E6_WATCH_V1" in rust
            if watch_source and ("board" not in data or selected != "waveshare-epaper-169-e6"):
                raise ValueError("The E6 watch must be built for the Waveshare 1.69 E6 profile.")
            if e6_hold and not watch_source:
                raise ValueError("Experimental HOLD is available only for the E6 watch example.")
            artifact, output = build(rust, diagnostics=diagnostics,
                                     **({"e6_hold": True} if e6_hold else {}))
            if action == "flash":
                manual = data.get("board") == "waveshare-epaper-169-e6"
                if manual:
                    port, flashed = device_detection.flash_download(port, lambda candidate, reset: command(
                        ["espflash", "flash", "--chip", "esp32s3", "--port", candidate,
                         "--before", reset, str(artifact)], cwd=PROJECT, timeout=240))
                    output += "\n" + flashed
                else:
                    progress.report("Opening serial port " + port + ". Keep USB connected.", "Connecting to ESP32")
                    output += "\n" + command(["espflash", "flash", "--chip", "esp32s3",
                                              "--port", port, str(artifact)], cwd=PROJECT, timeout=240)
                if diagnostics:
                    output += post_flash_serial(port)
                else:
                    progress.report("Runtime serial capture skipped (diagnostics disabled).")
            progress.report("Operation completed successfully.", "Complete")
            return JsonResponse({"rust": rust, "output": output})
        finally:
            LOCK.release()
    except (ValueError, RecursionError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except (DeviceError, OSError) as exc:
        return JsonResponse({"error": str(exc)}, status=502)
