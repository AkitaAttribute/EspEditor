"""Live output for local build/flash requests, isolated by operation ID."""
import codecs
import functools
import json
import os
import queue
import re
import subprocess
import threading
import time
from collections import OrderedDict

from django.http import JsonResponse
from django.views.decorators.http import require_GET

LOCAL = threading.local()
LOCK = threading.Lock()
JOBS = OrderedDict()
MAX_JOBS = 24
MAX_LOG = 160000
ID = re.compile(r"^[0-9a-f]{32}$")
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def active():
    return getattr(LOCAL, "job", None)


def report(message, stage=None):
    job = active()
    if job is None:
        return
    with LOCK:
        if stage is not None:
            job["stage"] = stage
        if message:
            text = ANSI.sub("", str(message)).replace("\x08", "")
            job["output"] = (job["output"] + text.rstrip("\r\n") + "\n")[-MAX_LOG:]
        job["updated"] = time.monotonic()


def track(view):
    """Keep old synchronous API behavior; optional polling is additive."""
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        ident = request.headers.get("X-Operation-ID")
        if not ident:
            return view(request, *args, **kwargs)
        if not ID.fullmatch(ident):
            return JsonResponse({"error": "Invalid operation ID."}, status=400)
        now = time.monotonic()
        with LOCK:
            if ident in JOBS:
                return JsonResponse({"error": "Operation ID already used."}, status=409)
            while len(JOBS) >= MAX_JOBS:
                old = next((key for key, value in JOBS.items() if value["state"] != "running"), None)
                if old is None:
                    return JsonResponse({"error": "Too many active operations."}, status=409)
                del JOBS[old]
            job = {"state": "running", "stage": "Preparing", "output": "",
                   "started": now, "updated": now}
            JOBS[ident] = job
        LOCAL.job = job
        try:
            response = view(request, *args, **kwargs)
            if response.status_code >= 400:
                try:
                    report("ERROR: " + str(json.loads(response.content).get("error", "Operation failed.")))
                except (ValueError, AttributeError, TypeError):
                    report("ERROR: HTTP " + str(response.status_code))
            with LOCK:
                job["state"] = "failed" if response.status_code >= 400 else "success"
            return response
        except Exception as exc:
            report("ERROR: " + str(exc))
            with LOCK:
                job["state"] = "failed"
            raise
        finally:
            with LOCK:
                job["finished"] = time.monotonic()
            LOCAL.job = None
    return wrapped


@require_GET
def status(request, ident):
    with LOCK:
        job = JOBS.get(ident)
        if job is None:
            return JsonResponse({"state": "pending", "stage": "Waiting for server", "output": ""}, status=404)
        now = job.get("finished", time.monotonic())
        result = {"state": job["state"], "stage": job["stage"], "output": job["output"],
                  "elapsed_seconds": round(now - job["started"], 1),
                  "idle_seconds": round(max(0, now - job["updated"]), 1)}
    response = JsonResponse(result)
    response["Cache-Control"] = "no-store"
    return response


def classify(line, kind):
    s = ANSI.sub("", line).strip().lower()
    if kind == "cargo":
        if "updating crates.io" in s or "downloading" in s or "downloaded" in s or "fetching" in s:
            return "Downloading / resolving dependencies"
        if s.startswith(("compiling ", "checking ")):
            return "Compiling Rust: " + s.split(maxsplit=1)[1][:100]
        if "linking" in s:
            return "Linking firmware"
    if kind == "flash":
        if "verif" in s or "hash of data" in s or "checksum" in s:
            return "Verifying flash"
        if "reset" in s or "reboot" in s:
            return "Resetting device"
        if "eras" in s:
            return "Erasing flash"
        if "writing" in s or "flashing" in s or "wrote " in s:
            return "Writing firmware"
        if "connect" in s or "serial port" in s or "chip type" in s:
            return "Connecting to ESP32"
    return None


def run_live(args, *, cwd=None, env=None, timeout=900, kind=""):
    """Drain combined stdout/stderr as emitted, including CR progress updates."""
    environment = (env or os.environ).copy()
    environment["CARGO_TERM_COLOR"] = "never"
    environment["PYTHONUNBUFFERED"] = "1"
    proc = subprocess.Popen(args, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    chunks = queue.Queue(maxsize=128)

    def reader():
        try:
            while True:
                data = proc.stdout.read1(4096)
                if not data:
                    break
                chunks.put(data)
        finally:
            chunks.put(None)

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    output, pending = "", ""
    deadline = time.monotonic() + timeout

    def emit(line):
        nonlocal output
        if line.strip():
            report(line, classify(line, kind))
            output = (output + line + "\n")[-MAX_LOG:]

    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(args, timeout)
            try:
                chunk = chunks.get(timeout=min(remaining, 0.25))
            except queue.Empty:
                continue
            if chunk is None:
                pending += decoder.decode(b"", final=True)
                emit(pending)
                break
            pending += decoder.decode(chunk)
            lines = re.split(r"[\r\n]", pending)
            pending = lines.pop()
            for line in lines:
                emit(line)
            if len(pending) > 8192:
                emit(pending)
                pending = ""
        rc = proc.wait(timeout=max(0.01, deadline - time.monotonic()))
        return subprocess.CompletedProcess(args, rc, output, "")
    finally:
        if proc.poll() is None:
            if os.name == "nt":
                try:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True, timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        # Drain the queue on timeout so the reader can finish.
        until = time.monotonic() + 2
        while thread.is_alive() and time.monotonic() < until:
            try:
                chunks.get(timeout=0.05)
            except queue.Empty:
                pass
        if not thread.is_alive():
            proc.stdout.close()
