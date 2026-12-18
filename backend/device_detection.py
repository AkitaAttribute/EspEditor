"""ESP serial discovery and explicitly confirmed Waveshare board profiles.

ROM communication identifies the ESP chip, not the carrier/display board.
A board association becomes authoritative only after a user confirms a MAC.
Passive discovery never opens a port; active discovery may reset its firmware.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / ".native" / "devices.json"
PROFILES = {
    "esp32s3-generic": {
        "name": "Generic ESP32-S3 (no display driver)",
        "chip": "ESP32-S3",
        "display": None,
        "pet_supported": False,
    },
    "waveshare-amoled-143": {
        "name": "Waveshare ESP32-S3 Touch AMOLED 1.43 / 1.43-B",
        "chip": "ESP32-S3",
        "display": {"kind": "amoled", "width": 466, "height": 466},
        "pet_supported": True,
    },
    "waveshare-epaper-169-e6": {
        "name": "Waveshare ESP32-S3 ePaper 1.69 E6 (EN / no battery)",
        "chip": "ESP32-S3",
        "display": {"kind": "spectra6", "width": 400, "height": 400},
        "pet_supported": False,
    },
}
# A bridge is only a candidate: CP210x/CH34x/FTDI can connect to other devices.
ESPRESSIF_VID = 0x303A
BRIDGE_VIDS = {0x10C4, 0x1A86, 0x0403}
MAC_RE = re.compile(r"\b(?:Base\s+)?MAC(?:\s+address)?\s*:\s*([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b", re.I)
CHIP_RE = re.compile(r"\bChip is (ESP32(?:-[A-Z0-9]+)?)\b", re.I)


def registered():
    try:
        data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(mac).lower(): profile for mac, profile in data.items()
            if isinstance(mac, str) and re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", mac)
            and isinstance(profile, str) and profile in PROFILES}


def remember(mac, profile):
    if not isinstance(profile, str) or profile not in PROFILES or profile == "esp32s3-generic":
        raise ValueError("Choose a specific Waveshare board to remember.")
    mac = mac.lower()
    if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
        raise ValueError("An ESP MAC address is required.")
    data = registered()
    data[mac] = profile
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="devices-", suffix=".tmp", dir=REGISTRY.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
        os.replace(temporary, REGISTRY)
    finally:
        Path(temporary).unlink(missing_ok=True)


def passive(port):
    description = str(getattr(port, "description", "") or "Serial device")
    vid = getattr(port, "vid", None)
    hwid = str(getattr(port, "hwid", "") or "")
    score = (3 if vid == ESPRESSIF_VID else
             2 if "espressif" in description.lower() or "esp32" in description.lower() else
             1 if vid in BRIDGE_VIDS or "USB" in description.upper() or "USB" in hwid.upper() else 0)
    return {
        "device": port.device, "description": description,
        "vid": vid, "pid": getattr(port, "pid", None),
        "esp_candidate": score > 0, "confidence": "likely" if score >= 2 else "possible" if score else "unknown",
        "chip": None, "mac": None, "profile": None,
        "_score": score,
    }


def list_candidates(ports):
    results = [passive(p) for p in ports]
    results.sort(key=lambda p: (-p["_score"], p["device"]))
    for item in results:
        item.pop("_score")
    return results


def probe(port, timeout=12, manual=False):
    """Read ROM chip type/MAC without writing flash. Esptool resets the target."""
    args = [sys.executable, "-m", "esptool", "--chip", "auto", "--port", port,
            "--baud", "115200", "--before", "no_reset" if manual else "default_reset",
            "--after", "no_reset" if manual else "hard_reset", "read_mac"]
    try:
        run = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"device": port, "confirmed": False, "error": str(exc)[:250]}
    output = (run.stdout or "") + "\n" + (run.stderr or "")
    chip = CHIP_RE.search(output)
    mac = MAC_RE.search(output)
    if run.returncode or not chip or not mac:
        # Do not claim a chip match from a USB bridge or an unsuccessful probe.
        detail = next((line.strip() for line in reversed(output.splitlines()) if line.strip()), "")
        return {"device": port, "confirmed": False, "error": detail[:250] or "No ESP ROM response."}
    chip_name = chip.group(1).upper()
    mac_address = mac.group(1).lower()
    selected = registered().get(mac_address)
    return {"device": port, "confirmed": True, "chip": chip_name,
            "mac": mac_address, "profile": selected,
            "profile_source": "remembered" if selected else "unidentified"}


def detect(ports, selected=None):
    """Actively inspect unknown USB/serial devices; never invent board identity."""
    available = {p.device: p for p in ports}
    if selected:
        if selected not in available:
            raise ValueError("Select an available serial port.")
        names = [selected]
    else:
        if len(available) > 24:
            raise ValueError("Too many ports to probe automatically; choose one port.")
        names = [name for name, p in available.items()
                 if "bluetooth" not in str(getattr(p, "description", "")).lower()]
    # Parallel probes keep a generic multi-COM Windows configuration responsive.
    with ThreadPoolExecutor(max_workers=4) as pool:
        found = list(pool.map(probe, names))
    by_name = {entry["device"]: entry for entry in found}
    results = list_candidates(ports)
    for item in results:
        if item["device"] in by_name:
            item.update(by_name[item["device"]])
            if item.get("confirmed"):
                item["confidence"] = "confirmed"
    results.sort(key=lambda p: (not p.get("confirmed"), not bool(p.get("profile")),
                                not p["esp_candidate"], p["device"]))
    return results


def wait_download_port(port, timeout=60):
    """Wait for the selected port, or a single newly appearing native ESP USB port."""
    from serial.tools import list_ports
    from backend import operation_progress as progress
    progress.report("Waiting for native ESP USB. If off, tap PWR while holding BOOT; release PWR promptly.", "Connecting to ESP32")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ports = list(list_ports.comports())
        candidates = [p.device for p in ports if getattr(p, "vid", None) == ESPRESSIF_VID]
        if port in candidates:
            return port
        if len(candidates) == 1 and not any(p.device == port for p in ports):
            return candidates[0]
        time.sleep(0.25)
    raise ValueError("Download port not found. Hold BOOT during power-on, refresh ports and retry.")


def flash_download(port, writer, timeout=60):
    """Retry known pre-write connection failures, not interrupted writes."""
    from espeditor import DeviceError
    from backend import operation_progress as progress
    deadline = time.monotonic() + timeout
    last_error = None
    attempt = 0
    while time.monotonic() < deadline:
        try:
            candidate = wait_download_port(port, timeout=max(0.25, deadline - time.monotonic()))
        except ValueError as exc:
            if last_error is not None:
                raise DeviceError(str(exc) + "\\nLast connection error: " + str(last_error)) from exc
            raise
        reset = "usb-reset" if attempt % 2 == 0 else "no-reset"
        attempt += 1
        progress.report("Attempting ROM connection on " + candidate + " using " + reset, "Connecting to ESP32")
        try:
            return candidate, writer(candidate, reset)
        except DeviceError as exc:
            detail = str(exc)
            progress.report(detail)
            lower = detail.lower()
            if not any(marker in lower for marker in (
                "failed to connect", "connection failed", "no serial data received",
                "failed to open serial port", "could not open port", "failed to open port",
                "failed to establish connection", "wrong boot mode", "no sync reply"
            )) or any(marker in lower for marker in (
                "writing at", "writing flash", "erasing", "verification failed", "flash write"
            )):
                raise
            last_error = exc
            time.sleep(0.15)
    raise DeviceError("Download connection retry window expired: " + str(last_error))


def resolve_requested(requested, port=None, verify=False, manual=False):
    """Resolve user selection; verify an actual ESP32-S3 before destructive writes."""
    if not isinstance(requested, str) or requested not in PROFILES and requested != "auto":
        raise ValueError("Unknown target board profile.")
    found = None
    if verify:
        found = probe(port, manual=True) if manual else probe(port)
        if not found.get("confirmed"):
            raise ValueError("ESP ROM detection failed on " + port + ": " + found.get("error", "Unknown error"))
        if found["chip"] != "ESP32-S3":
            raise ValueError("Connected chip is " + found["chip"] + ", not ESP32-S3.")
        saved = found.get("profile")
        if saved and requested not in ("auto", saved):
            raise ValueError("This ESP MAC is registered as " + PROFILES[saved]["name"] +
                             ". Confirm a different board using Remember board first.")
    selected = found.get("profile") if requested == "auto" and found else None
    return selected or (requested if requested != "auto" else "esp32s3-generic"), found
