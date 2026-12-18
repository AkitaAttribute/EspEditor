"""Flow editor and native build/flash API."""
import json
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from backend.flow_compiler import compile_flow, SAMPLE, KINDS, DEFAULTS
from backend import native
from backend import device_detection
from backend import operation_progress as progress
from backend.flow_metadata import embed
from backend.pet_flow import SAMPLE as PET_SAMPLE, CONFIG_FIELDS, migrate_flow


@ensure_csrf_cookie
@require_GET
def index(request):
    return render(request, "flow.html")


@require_GET
def catalog(request):
    return JsonResponse({"sample": SAMPLE, "kinds": KINDS, "defaults": DEFAULTS, "pet_sample": PET_SAMPLE, "pet_config_fields": CONFIG_FIELDS})


@require_POST
@progress.track
def operation(request):
    from espeditor import LOCK, DeviceError, device_port
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object.")
        action = data.get("action")
        if action not in ("validate", "generate", "build", "flash"):
            raise ValueError("Unknown flow action.")
        diagnostics = native.diagnostics_option(data)
        progress.report("Validating flow and generating native Rust source.", "Generating Rust")
        current = migrate_flow(data.get("flow"))
        rust = embed(compile_flow(current), current)
        if action in ("validate", "generate"):
            return JsonResponse({"rust": rust, "output": "Flow validated. Rust generated."})
        if not LOCK.acquire(blocking=False):
            return JsonResponse({"error": "Device or builder is busy."}, status=409)
        try:
            if action == "flash":
                if data.get("confirm") is not True:
                    raise ValueError("Confirm firmware replacement.")
                port = device_port(data.get("port"))
            if "board" in data:
                selected, _ = device_detection.resolve_requested(
                    data["board"], port=data.get("port") if action == "flash" else None,
                    verify=(action == "flash"))
                if any(n["type"].startswith("pet_") for n in current["nodes"]) and selected != "waveshare-amoled-143":
                    raise ValueError("Virtual pet display firmware supports only the Waveshare 1.43-inch AMOLED. "
                                     "Select and confirm that board; E6 e-paper needs a separate driver.")
                progress.report("Target hardware: " + device_detection.PROFILES[selected]["name"])
            artifact, output = native.build(rust, diagnostics=diagnostics)
            if action == "flash":
                progress.report("Opening serial port " + port + ". Keep USB connected.", "Connecting to ESP32")
                output += "\n" + native.command(["espflash", "flash", "--chip", "esp32s3",
                    "--port", port, str(artifact)], cwd=native.PROJECT, timeout=240)
                if diagnostics:
                    output += native.post_flash_serial(port)
                else:
                    progress.report("Runtime serial capture skipped (diagnostics disabled).")
            progress.report("Operation completed successfully.", "Complete")
            return JsonResponse({"rust": rust, "output": output})
        finally:
            LOCK.release()
    except (ValueError, RecursionError, TypeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except (DeviceError, OSError) as exc:
        return JsonResponse({"error": str(exc)}, status=502)
