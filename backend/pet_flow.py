"""Virtual pet profile and validated, editable configuration."""
import json
from copy import deepcopy
from pathlib import Path
from backend.native_compiler import CompileError

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = json.loads((ROOT / "examples" / "virtual_pet.espflow.json").read_text(encoding="utf-8"))
PET_KINDS = {"pet_time": ["next"], "pet_input": ["next"], "pet_render": ["next"]}
CONFIG_KIND = "pet_config"
CONFIG_DEFAULTS = {"segments":5,"segment_ms":5000,"blank_ms":5000,"blink_ms":500,"rim_px":8,"gap_px":4,"rotation":270,"face_mode":"low_poly","panel":"auto"}
CONFIG_FIELDS = [
    {"key": "segments", "label": "Segment count", "min": 1, "max": 120},
    {"key": "segment_ms", "label": "Time per segment (ms)", "min": 100, "max": 3600000},
    {"key": "blank_ms", "label": "Blank interval (ms)", "min": 0, "max": 3600000},
    {"key": "blink_ms", "label": "Blink interval (ms)", "min": 50, "max": 3600000},
    {"key": "rim_px", "label": "Rim thickness (px)", "min": 5, "max": 10},
    {"key": "gap_px", "label": "Segment gap (px)", "min": 0, "max": 12},
    {"key": "rotation", "label": "Display rotation (degrees)", "options": [0, 90, 180, 270]},
    {"key": "face_mode", "label": "Face mode", "options": ["low_poly", "low_poly_dog", "stretch_face", "classic"]},
    {"key": "panel", "label": "Display controller (auto unless forced)", "options": ["auto", "sh8601", "co5300", "force_sh8601", "force_co5300"]},
]


def migrate_flow(flow):
    """Move legacy program.pet settings to a declarative config node."""
    if not isinstance(flow, dict):
        return flow
    program, nodes = flow.get("program"), flow.get("nodes")
    if not isinstance(program, dict) or not isinstance(nodes, list) or "pet" not in program:
        return flow
    if any(not isinstance(n, dict) for n in nodes):
        return flow
    if not any(n.get("type") in PET_KINDS for n in nodes if isinstance(n.get("type"), str)):
        return flow
    if any(n.get("type") == CONFIG_KIND for n in nodes):
        raise CompileError("Use only the configuration node; remove legacy program.pet.")
    flow = deepcopy(flow)
    ids = {n["id"] for n in nodes if isinstance(n.get("id"), str)}
    nid = "config"
    while nid in ids:
        nid += "_"
    flow["nodes"].append({"id": nid, "type": CONFIG_KIND, "label": "Pet configuration",
                          "position": {"x": 330, "y": 40}, "data": flow["program"].pop("pet")})
    return flow


def profile(program, nodes):
    kinds = {n["type"] for n in nodes}
    configs = [n for n in nodes if n["type"] == CONFIG_KIND]
    if not kinds.intersection(PET_KINDS):
        if configs or "pet" in program:
            raise CompileError("Pet configuration requires virtual pet nodes.")
        return None
    if len(configs) != 1:
        raise CompileError("Virtual pet requires exactly one configuration node.")
    c = configs[0].get("data")
    if not isinstance(c, dict):
        raise CompileError("Configuration node data must be an object.")
    for key, lo, hi in (("segments",1,120),("segment_ms",100,3600000),("blank_ms",0,3600000),
                        ("blink_ms",50,3600000),("rim_px",5,10),("gap_px",0,12)):
        if type(c.get(key)) is not int or not lo <= c[key] <= hi:
            raise CompileError(f"Pet configuration: {key} must be an integer between {lo} and {hi}.")
    if c.get("rotation") not in (0,90,180,270) or c.get("panel") not in ("auto","sh8601","co5300","force_sh8601","force_co5300"):
        raise CompileError("Choose rotation 0/90/180/270 and a valid display controller mode.")
    if c.get("face_mode", CONFIG_DEFAULTS["face_mode"]) not in ("low_poly", "low_poly_dog", "stretch_face", "classic"):
        raise CompileError("Choose low_poly, low_poly_dog, stretch_face or classic face mode.")
    if c["blink_ms"] > c["segment_ms"]:
        raise CompileError("Blink interval must not exceed segment duration.")
    if c["gap_px"] * c["segments"] >= 1400:
        raise CompileError("Segment gaps exceed the usable circumference.")
    if not set(PET_KINDS).issubset(kinds):
        raise CompileError("Virtual pet requires time, input and render nodes.")
    return c

def rust_parts(c):
    source = "\nmod pet_logic {\n" + (ROOT / "hardware" / "pet_logic.rs").read_text(encoding="utf-8") + "\n}\n"
    source += "\nmod pet_head {\n" + (ROOT / "hardware" / "pet_head.rs").read_text(encoding="utf-8") + "\n}\n"
    source += "\nmod pet_hardware {\n" + (ROOT / "hardware" / "pet_hardware.rs").read_text(encoding="utf-8") + "\n}\n"
    fields = ", ".join(f"{k}: {c[k]}" for k in ("segments","segment_ms","blank_ms","blink_ms","rim_px","gap_px","rotation"))
    mode = c.get("face_mode", CONFIG_DEFAULTS["face_mode"])
    fields += ", face_3d: " + ("true" if mode != "classic" else "false")
    fields += ", dog_face: " + ("true" if mode == "low_poly_dog" else "false")
    fields += ", stretch_face: " + ("true" if mode == "stretch_face" else "false")
    fields += ", co5300: " + ("true" if c["panel"] in ("auto","co5300","force_co5300") else "false")
    force = "true" if c["panel"].startswith("force_") else "false"
    init = "    let mut pet = pet_hardware::Hardware::new(_peripherals, pet_logic::Config {" + fields + "}, " + force + ");"
    return source, init
