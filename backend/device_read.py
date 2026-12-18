"""Read-only device acquisition. Never erase or write flash."""
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from django.http import FileResponse, JsonResponse
from django.views.decorators.http import require_GET, require_POST

from backend import firmware
from backend.flow_metadata import recover

BASE = Path(__file__).resolve().parent.parent / ".backups"
ID = re.compile(r"^[0-9a-f]{32}$")


def backup(port, baud):
    BASE.mkdir(exist_ok=True)
    backup_id = uuid.uuid4().hex
    partial = BASE / (backup_id + ".part")
    final = BASE / (backup_id + ".bin")
    try:
        output = firmware.run_tool(["--chip", "esp32s3", "--port", port, "--baud", str(baud),
                                    "read_flash", "0", "ALL", str(partial)], timeout=1800)
        if not partial.is_file() or partial.stat().st_size <= 0:
            raise OSError("Read completed without a flash image.")
        if partial.stat().st_size > firmware.LIMIT:
            raise OSError("Flash exceeds supported 32 MiB backup size.")
        raw = partial.read_bytes()
        candidates = recover(raw)
        partial.replace(final)
        return {"id": backup_id, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                "filename": "esp32s3-flash-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".bin",
                "flows": candidates, "output": output}
    finally:
        partial.unlink(missing_ok=True)


@require_POST
def read(request):
    from espeditor import LOCK, DeviceError, device_port, listing, read_file, remote_path
    if not LOCK.acquire(blocking=False):
        return JsonResponse({"error": "Device or builder is busy."}, status=409)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object.")
        port = device_port(data.get("port"))
        action = data.get("action")
        if action == "backup":
            baud = data.get("baud", 460800)
            if baud not in (115200, 460800, 921600):
                raise ValueError("Unsupported read baud.")
            result = backup(port, baud)
        elif action == "list":
            result = {"files": listing(port, remote_path(data.get("path"), root=True))}
        elif action == "file":
            path = remote_path(data.get("path"))
            result = {"path": path, "text": read_file(port, path)}
        else:
            raise ValueError("Unknown read action.")
        return JsonResponse(result)
    except (ValueError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except (OSError, DeviceError) as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    finally:
        LOCK.release()


@require_GET
def download(request, backup_id):
    if not ID.fullmatch(backup_id):
        return JsonResponse({"error": "Invalid backup ID."}, status=404)
    path = BASE / (backup_id + ".bin")
    if not path.is_file():
        return JsonResponse({"error": "Backup not found."}, status=404)
    return FileResponse(path.open("rb"), as_attachment=True,
                        filename="esp32s3-flash-" + backup_id[:12] + ".bin",
                        content_type="application/octet-stream")
