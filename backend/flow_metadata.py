"""Portable source metadata retained in ESPeditor native firmware."""
import base64
import hashlib
import json
import re

MAGIC = b"ESPEDITOR_FLOW_V1:"
MAX_JSON = 450000
RECORD = re.compile(rb"ESPEDITOR_FLOW_V1:([0-9a-f]{64}):([A-Za-z0-9+/=]{4,600000}):END_ESPEDITOR_FLOW")


def encode(flow):
    raw = json.dumps(flow, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if len(raw) > MAX_JSON:
        raise ValueError("Flow exceeds embedded source size limit.")
    return MAGIC + hashlib.sha256(raw).hexdigest().encode("ascii") + b":" + base64.b64encode(raw) + b":END_ESPEDITOR_FLOW"


def embed(rust, flow):
    record = encode(flow).decode("ascii")
    declaration = f'#[used]\nstatic ESPEDITOR_FLOW: [u8; {len(record)}] = *b"{record}";\n\n'
    marker = "#[esp_hal::main]"
    if marker not in rust:
        raise ValueError("Cannot embed metadata in this Rust template.")
    rust = rust.replace(marker, declaration + marker, 1)
    entry = "fn main() -> ! {"
    return rust.replace(entry, entry + "\n    // Retain the complete source record in the linked firmware.\n    core::hint::black_box(&ESPEDITOR_FLOW);", 1)


def recover(image):
    """Return distinct valid candidates. Raw flash can contain stale OTA images."""
    result = {}
    for match in RECORD.finditer(image):
        try:
            raw = base64.b64decode(match.group(2), validate=True)
            if len(raw) > MAX_JSON or hashlib.sha256(raw).hexdigest().encode("ascii") != match.group(1):
                continue
            flow = json.loads(raw)
            from backend.flow_compiler import compile_flow
            compile_flow(flow)
            result[match.group(1)] = {"offset": match.start(), "flow": flow}
        except (ValueError, TypeError, RecursionError):
            continue
    return list(result.values())
