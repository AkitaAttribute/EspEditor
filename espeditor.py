"""Single-user, loopback-only ESP32 editor."""
import json
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import serial
from serial.tools import list_ports
from backend import device_detection
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

BASE = Path(__file__).resolve().parent
SECRET_KEY = secrets.token_urlsafe(48)
DEBUG = False
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", "testserver"]
ROOT_URLCONF = "espeditor"
MIDDLEWARE = [
    "espeditor.loopback_only",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
]
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates",
              "DIRS": [BASE / "templates"], "APP_DIRS": False}]
DATA_UPLOAD_MAX_MEMORY_SIZE = 512 * 1024
MAX_TEXT = 128 * 1024
LOCK = threading.Lock()


def loopback_only(get_response):
    def middleware(request):
        request.get_host()
        if request.META.get("REMOTE_ADDR") not in ("127.0.0.1", "::1"):
            return JsonResponse({"error": "ESPeditor is local-only."}, status=403)
        return get_response(request)
    return middleware


class DeviceError(Exception):
    pass


def remote_path(value, root=False):
    if not isinstance(value, str) or not value.startswith("/") or len(value) > 512:
        raise ValueError("Use an absolute ESP32 path.")
    if value == "/" and root:
        return value
    if any(not p or p in (".", "..") for p in value[1:].split("/")) or any(
        ord(c) < 32 or c in "\\:" for c in value
    ):
        raise ValueError("Invalid device path.")
    return value


def text_value(value):
    if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_TEXT:
        raise ValueError("Text must be UTF-8 and at most 128 KiB.")
    return value


def device_port(value):
    if value not in {p.device for p in list_ports.comports()}:
        raise ValueError("Select an available serial port.")
    return value


def mp(port, *args, timeout=20):
    command = [sys.executable, "-m", "mpremote", "connect", port, *args]
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout,
                                encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise DeviceError("Device timed out. Check firmware, port, and running code.") from exc
    if result.returncode:
        raise DeviceError((result.stderr + "\n" + result.stdout).strip()
                          or "mpremote failed.")
    return result.stdout


def listing(port, folder):
    code = ("import os, json\n"
            "print('ESPEDITOR:' + json.dumps([[x[0], bool(x[1] & 0x4000)] "
            "for x in os.ilistdir(" + repr(folder) + ")]))")
    output = mp(port, "exec", code)
    for line in reversed(output.splitlines()):
        if line.startswith("ESPEDITOR:"):
            return [{"name": name, "directory": directory}
                    for name, directory in json.loads(line[len("ESPEDITOR:"):])]
    raise DeviceError("No MicroPython directory response. Verify firmware.")


def read_file(port, filename):
    with tempfile.TemporaryDirectory() as directory:
        local = Path(directory) / "download"
        mp(port, "fs", "cp", ":" + filename, str(local))
        if local.stat().st_size > MAX_TEXT:
            raise ValueError("File exceeds 128 KiB editor limit.")
        return local.read_bytes().decode("utf-8")


def write_file(port, filename, content):
    with tempfile.TemporaryDirectory() as directory:
        local = Path(directory) / "upload"
        local.write_bytes(content.encode("utf-8"))
        mp(port, "fs", "cp", str(local), ":" + filename)
    return "Saved " + filename


def run_source(port, content):
    with tempfile.TemporaryDirectory() as directory:
        local = Path(directory) / "script.py"
        local.write_bytes(content.encode("utf-8"))
        return mp(port, "run", str(local), timeout=30)


def serial_sample(port, baud, duration=2):
    if baud not in (9600, 57600, 115200, 230400, 460800, 921600):
        raise ValueError("Unsupported baud rate.")
    with serial.Serial() as connection:
        connection.port = port
        connection.baudrate = baud
        connection.timeout = 0.15
        connection.dtr = False
        connection.rts = False
        connection.open()
        chunks = bytearray()
        end = time.monotonic() + duration
        while time.monotonic() < end and len(chunks) < 16384:
            chunks.extend(connection.read(min(1024, 16384 - len(chunks))))
    return chunks.decode("utf-8", errors="replace")


@ensure_csrf_cookie
@require_GET
def index(request):
    return render(request, "index.html")


@require_GET
def ports(request):
    return JsonResponse({"ports": device_detection.list_candidates(list_ports.comports())})


@require_GET
def device_picker_script(request):
    return HttpResponse((BASE / "static" / "device_picker.js").read_text(encoding="utf-8"),
                        content_type="text/javascript; charset=utf-8")


@require_GET
def hardware_profiles(request):
    return JsonResponse({"profiles": [{"id": key, **profile}
                                     for key, profile in device_detection.PROFILES.items()]})


@require_POST
def detect_devices(request):
    if not LOCK.acquire(blocking=False):
        return JsonResponse({"error": "Device or builder is busy."}, status=409)
    try:
        data = json.loads(request.body or b"{}")
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        selected = data.get("port")
        if selected is not None:
            device_port(selected)
        return JsonResponse({"ports": device_detection.detect(list_ports.comports(), selected)})
    except (ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    finally:
        LOCK.release()


@require_POST
def remember_device(request):
    if not LOCK.acquire(blocking=False):
        return JsonResponse({"error": "Device or builder is busy."}, status=409)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        port = device_port(data.get("port"))
        profile = data.get("profile")
        if not isinstance(profile, str) or profile not in device_detection.PROFILES or profile == "esp32s3-generic":
            raise ValueError("Choose a specific Waveshare board.")
        found = device_detection.probe(port)
        if not found.get("confirmed") or found["chip"] != "ESP32-S3":
            raise ValueError("An ESP32-S3 ROM response with MAC address is required.")
        device_detection.remember(found["mac"], profile)
        return JsonResponse({"device": port, "mac": found["mac"], "profile": profile})
    except (ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except OSError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    finally:
        LOCK.release()


@require_POST
def operation(request):
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        port = device_port(data.get("port"))
        action = data.get("action")
        if not LOCK.acquire(blocking=False):
            return JsonResponse({"error": "Device is busy."}, status=409)
        try:
            if action == "connect":
                output = mp(port, "exec", "import sys; print(sys.implementation); print(sys.version)")
                result = {"output": output, "files": listing(port, "/")}
            elif action == "list":
                result = {"files": listing(port, remote_path(data.get("path"), root=True))}
            elif action == "read":
                result = {"text": read_file(port, remote_path(data.get("path")))}
            elif action == "save":
                result = {"output": write_file(port, remote_path(data.get("path")),
                                               text_value(data.get("text")))}
            elif action == "run":
                result = {"output": run_source(port, text_value(data.get("text")))}
            elif action == "exec":
                result = {"output": mp(port, "resume", "exec",
                                       text_value(data.get("text")))}
            elif action == "mkdir":
                result = {"output": mp(port, "fs", "mkdir", remote_path(data.get("path")))}
            elif action == "serial":
                result = {"output": serial_sample(port, data.get("baud", 115200))}
            else:
                raise ValueError("Unknown action.")
        finally:
            LOCK.release()
        return JsonResponse(result)
    except (ValueError, UnicodeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except (DeviceError, OSError, serial.SerialException) as exc:
        return JsonResponse({"error": str(exc)}, status=502)


from backend import firmware
from backend import native
from backend import flow
from backend import rust_setup
from backend import git_update
from backend import device_read
from backend import operation_progress

urlpatterns = [path("", flow.index),
               path("api/update/info/", git_update.info),
               path("api/progress/<str:ident>/", operation_progress.status),
               path("api/read/", device_read.read),
               path("api/read/backup/<str:backup_id>/", device_read.download),
               path("api/update/", git_update.update),
               path("api/flow/catalog/", flow.catalog),
               path("api/flow/operation/", flow.operation),
               path("micropython/", index),
               path("native/", native.index),
               path("api/native/info/", native.information),
               path("api/native/watch/", native.watch_example),
               path("api/native/setup/", rust_setup.start),
               path("api/native/setup/status/", rust_setup.progress),
               path("api/native/operation/", native.operation),
               path("api/firmware/", firmware.catalog),
               path("api/firmware/operation/", firmware.operation),
               path("api/ports/", ports),
               path("api/devices/picker.js", device_picker_script),
               path("api/devices/profiles/", hardware_profiles),
               path("api/devices/detect/", detect_devices),
               path("api/devices/remember/", remember_device),
               path("api/device/", operation)]
