"""Firmware catalog and ESP32-S3 flashing; no MicroPython REPL needed."""
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from backend import operation_progress as progress
from backend import device_detection

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

BASE = Path(__file__).resolve().parent.parent / ".firmware"
LIMIT = 32 * 1024 * 1024
CATALOG = {
    "micropython": {
        "name": "MicroPython 1.29.0 (Octal PSRAM)",
        "description": "Recommended for Python editing on ESP32-S3 with octal PSRAM. Display drivers are not bundled.",
        "url": "https://micropython.org/resources/firmware/ESP32_GENERIC_S3-SPIRAM_OCT-20260824-v1.29.0.bin",
        "source": "https://micropython.org/download/ESP32_GENERIC_S3/",
        "erase": True,
    },
    "micropython-previous": {
        "name": "MicroPython 1.28.0 (Octal PSRAM)",
        "description": "Previous stable Python firmware, useful for compatibility testing.",
        "url": "https://micropython.org/resources/firmware/ESP32_GENERIC_S3-SPIRAM_OCT-20260406-v1.28.0.bin",
        "source": "https://micropython.org/download/ESP32_GENERIC_S3/",
        "erase": True,
    },
    "waveshare-epaper-169-e6-factory": {
        "name": "Waveshare 1.69 E6 e-paper factory demo",
        "description": "Official XiaoZhi AI voice/display demo for ESP32-S3-ePaper-1.69-ER2 and ER2-EN. Not MicroPython.",
        "url": "https://raw.githubusercontent.com/waveshareteam/ESP32-S3-ePaper-1.69-ER2/d4b22e44d9eabe4c4291299a399ba8fdb9410d6b/firmware/ESP32-S3-ePaper-1.69-ER2_FactoryOnly_20261118.bin",
        "source": "https://github.com/waveshareteam/ESP32-S3-ePaper-1.69-ER2/tree/d4b22e44d9eabe4c4291299a399ba8fdb9410d6b/firmware",
        "erase": True,
    },
    "waveshare-factory": {
        "name": "Waveshare 1.43 / 1.43-B factory demo",
        "description": "Original display and touch demo. Only for standard 1.43 / 1.43-B, NOT 1.43C. Not MicroPython.",
        "url": "https://raw.githubusercontent.com/waveshareteam/ESP32-S3-Touch-AMOLED-1.43/main/firmware/ESP32-S3-Touch-AMOLED-1.43_FactoryOnly_20250305.bin",
        "source": "https://github.com/waveshareteam/ESP32-S3-Touch-AMOLED-1.43/tree/main/firmware",
        "erase": True,
    },
}


def validate_image(filename):
    with open(filename, "rb") as stream:
        header = stream.read(24)
    if len(header) != 24 or header[0] != 0xE9:
        raise ValueError("Expected a raw or merged ESP boot image (.bin). ZIP, UF2 and HTML are not supported.")
    if int.from_bytes(header[12:14], "little") != 9:
        raise ValueError("This image is not for ESP32-S3.")


def copy_limited(chunks, destination):
    size = 0
    with open(destination, "wb") as stream:
        for chunk in chunks:
            size += len(chunk)
            if size > LIMIT:
                raise ValueError("Firmware exceeds 32 MiB.")
            stream.write(chunk)
    validate_image(destination)


def download(key):
    item = CATALOG[key]
    BASE.mkdir(exist_ok=True)
    destination = BASE / (key + ".bin")
    if destination.exists():
        validate_image(destination)
        progress.report("Using cached firmware: " + destination.name, "Firmware ready")
        return destination
    fd, tmp = tempfile.mkstemp(dir=BASE, suffix=".part")
    os.close(fd)
    try:
        request = urllib.request.Request(item["url"], headers={"User-Agent": "ESPeditor/1.0"})
        progress.report("Downloading " + item["name"], "Downloading firmware")
        with urllib.request.urlopen(request, timeout=30) as response:
            total = response.headers.get("Content-Length")
            total = int(total) if total and total.isdigit() else None
            def chunks():
                received = 0
                last = 0
                for chunk in iter(lambda: response.read(65536), b""):
                    received += len(chunk)
                    if received - last >= 512 * 1024 or (total and received == total):
                        detail = f"{received:,} bytes downloaded"
                        if total:
                            detail += f" / {total:,} ({received * 100 // total}%)"
                        progress.report(detail)
                        last = received
                    yield chunk
            copy_limited(chunks(), tmp)
        os.replace(tmp, destination)
        progress.report("Firmware downloaded and header validated.", "Firmware ready")
    finally:
        Path(tmp).unlink(missing_ok=True)
    return destination


def run_tool(args, timeout=240):
    from espeditor import DeviceError
    try:
        if progress.active():
            result = progress.run_live([sys.executable, "-u", "-m", "esptool", *args],
                                       timeout=timeout, kind="flash")
        else:
            result = subprocess.run([sys.executable, "-m", "esptool", *args],
                                    capture_output=True, encoding="utf-8", errors="replace",
                                    timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise DeviceError("Flashing timed out. Re-enter download mode and retry.") from exc
    output = (result.stdout + "\n" + result.stderr).strip()
    if result.returncode:
        raise DeviceError(output or "esptool failed.")
    return output


def flash(port, filename, address, baud, erase, manual=False):
    validate_image(filename)
    progress.report(f"Firmware image: {Path(filename).stat().st_size:,} bytes. Port {port}, baud {baud}, offset {hex(address)}.", "Connecting to ESP32")
    # esptool checks image compatibility and verifies the write. Do not use --force.
    args = ["--chip", "esp32s3", "--port", port, "--baud", str(baud), *(["--before", "no_reset"] if manual else []), "write_flash"]
    if erase:
        args.append("--erase-all")
    args += ["--flash_size", "detect", hex(address), str(filename)]
    return run_tool(args)


@require_GET
def catalog(request):
    return JsonResponse({"firmwares": [
        {"id": key, **item, "cached": (BASE / (key + ".bin")).is_file()}
        for key, item in CATALOG.items()
    ]})


@require_POST
@progress.track
def operation(request):
    from espeditor import LOCK, device_port, DeviceError
    if not LOCK.acquire(blocking=False):
        return JsonResponse({"error": "Device is busy."}, status=409)
    try:
        data = request.POST
        action = data.get("action")
        key = data.get("firmware")
        if action not in ("download", "flash"):
            raise ValueError("Unknown firmware action.")
        if action == "download":
            if key not in CATALOG:
                raise ValueError("Select catalog firmware.")
            download(key)
            return JsonResponse({"output": "Firmware downloaded to local cache.", "cached": True})
        manual = data.get("board") == "waveshare-epaper-169-e6"
        port = data.get("port") if manual else device_port(data.get("port"))
        if data.get("confirm") != "yes":
            raise ValueError("Confirm the flash operation.")
        baud = int(data.get("baud", "460800"))
        if baud not in (115200, 460800, 921600):
            raise ValueError("Unsupported flashing baud.")
        erase = data.get("erase") == "yes"
        if "board" in data:
            selected, _ = device_detection.resolve_requested(data["board"], port=port, verify=not manual)
            if key == "waveshare-factory" and selected != "waveshare-amoled-143":
                raise ValueError("The 1.43 AMOLED factory image cannot be flashed to the E6 "
                                 "or an unregistered board. Confirm the correct 1.43 board first.")
            if key == "waveshare-epaper-169-e6-factory" and selected != "waveshare-epaper-169-e6":
                raise ValueError("The 1.69 E6 factory image requires a selected or remembered E6 board.")
        if key in CATALOG:
            if key == "waveshare-factory" and data.get("model") != "1.43":
                raise ValueError("Confirm the standard 1.43 / 1.43-B model, not 1.43C.")
            filename = download(key)
            if manual:
                port = device_detection.wait_download_port(port)
                device_detection.resolve_requested(data["board"], port=port, verify=True, manual=True)
            output = flash(port, filename, 0, baud, erase, manual=True) if manual else flash(port, filename, 0, baud, erase)
        elif key == "custom":
            upload = request.FILES.get("image")
            if not upload or not upload.name.lower().endswith(".bin") or upload.size > LIMIT:
                raise ValueError("Choose a .bin file up to 32 MiB.")
            address = int(data.get("address", "0x0"), 0)
            if not 0 <= address < LIMIT or address % 4096:
                raise ValueError("Address must be a nonnegative 4 KiB-aligned flash offset.")
            with tempfile.TemporaryDirectory() as folder:
                filename = Path(folder) / "firmware.bin"
                copy_limited(upload.chunks(), filename)
                if manual:
                    port = device_detection.wait_download_port(port)
                    device_detection.resolve_requested(data["board"], port=port, verify=True, manual=True)
                output = flash(port, filename, address, baud, erase, manual=True) if manual else flash(port, filename, address, baud, erase)
        else:
            raise ValueError("Select firmware.")
        progress.report("Flash command completed successfully.", "Complete")
        return JsonResponse({"output": output})
    except (ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except (OSError, DeviceError) as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    finally:
        LOCK.release()
