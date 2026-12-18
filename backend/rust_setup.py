"""One-click, local Windows toolchain setup, with pollable output."""
import os
import subprocess
import threading
from pathlib import Path

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from backend import native

ROOT = native.ROOT
LOG = ROOT / ".native" / "setup.log"
STATE_LOCK = threading.Lock()
STATE = {"state": "idle", "message": ""}
PROCESS = None


def snapshot():
    with STATE_LOCK:
        result = STATE.copy()
    try:
        with LOG.open("rb") as stream:
            stream.seek(max(0, LOG.stat().st_size - 48000))
            result["output"] = stream.read().decode("utf-8", errors="replace")
    except OSError:
        result["output"] = ""
    return result


def worker():
    from espeditor import LOCK
    global PROCESS
    try:
        existing = native.status()
        if existing["ready"]:
            with STATE_LOCK:
                STATE.update(state="success", message="Existing Rust and host build tools reused.\n" + existing["output"])
            return
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("wb") as output:
            command = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c",
                       "setup_rust.bat", "--noninteractive"]
            PROCESS = subprocess.Popen(command, cwd=ROOT, env=native.env(),
                                       stdin=subprocess.DEVNULL, stdout=output,
                                       stderr=subprocess.STDOUT)
            rc = PROCESS.wait()
        result = native.status()
        if rc != 0:
            result["output"] = f"Installer exited with code {rc}.\n" + result["output"]
        with STATE_LOCK:
            STATE.update(state="success" if result["ready"] else "failed",
                         message=result["output"])
    except Exception as exc:
        with STATE_LOCK:
            STATE.update(state="failed", message=str(exc))
    finally:
        PROCESS = None
        LOCK.release()


@require_POST
def start(request):
    from espeditor import LOCK
    if os.name != "nt":
        return JsonResponse({"error": "Automatic Rust setup is supported on Windows."}, status=400)
    if not LOCK.acquire(blocking=False):
        return JsonResponse({"error": "A setup, build, or device operation is already running."}, status=409)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        LOG.write_text("", encoding="utf-8")
        with STATE_LOCK:
            STATE.update(state="running", message="Checking/installing the ESP32-S3 Rust toolchain and Windows C++ build prerequisites.")
        threading.Thread(target=worker, daemon=True).start()
    except Exception as exc:
        with STATE_LOCK:
            STATE.update(state="failed", message=str(exc))
        LOCK.release()
        return JsonResponse({"error": str(exc)}, status=502)
    return JsonResponse(snapshot(), status=202)


@require_GET
def progress(request):
    return JsonResponse(snapshot())
