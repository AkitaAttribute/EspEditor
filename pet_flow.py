"""Virtual pet profile and validated, editable configuration."""
import json
from pathlib import Path
from native_compiler import CompileError

ROOT = Path(__file__).resolve().parent
SAMPLE = json.loads((ROOT / "examples" / "virtual_pet.espflow.json").read_text(encoding="utf-8"))
PET_KINDS = {"pet_time": ["next"], "pet_input": ["next"], "pet_render": ["next"]}

def profile(program, nodes):
    kinds = {n["type"] for n in nodes}
    if not kinds.intersection(PET_KINDS):
        if "pet" in program:
            raise CompileError("Pet configuration requires virtual pet nodes.")
        return None
    c = program.get("pet")
    if not isinstance(c, dict):
        raise CompileError("Set program.pet configuration for virtual pet nodes.")
    for key, lo, hi in (("segments",1,120),("segment_ms",100,3600000),("blank_ms",0,3600000),
                        ("blink_ms",50,3600000),("rim_px",5,10),("gap_px",0,12)):
        if type(c.get(key)) is not int or not lo <= c[key] <= hi:
            raise CompileError(f"program.pet.{key} must be an integer between {lo} and {hi}.")
    if c.get("rotation") not in (0,90,180,270) or c.get("panel") not in ("sh8601","co5300"):
        raise CompileError("Choose rotation 0/90/180/270 and panel sh8601/co5300.")
    if c["blink_ms"] > c["segment_ms"]:
        raise CompileError("Blink interval must not exceed segment duration.")
    if c["gap_px"] * c["segments"] >= 1400:
        raise CompileError("Segment gaps exceed the usable circumference.")
    if not set(PET_KINDS).issubset(kinds):
        raise CompileError("Virtual pet requires time, input and render nodes.")
    return c

def rust_parts(c):
    source = "\nmod pet_logic {\n" + (ROOT / "pet_logic.rs").read_text(encoding="utf-8") + "\n}\n"
    source += "\nmod pet_hardware {\n" + (ROOT / "pet_hardware.rs").read_text(encoding="utf-8") + "\n}\n"
    fields = ", ".join(f"{k}: {c[k]}" for k in ("segments","segment_ms","blank_ms","blink_ms","rim_px","gap_px","rotation"))
    fields += ", co5300: " + ("true" if c["panel"]=="co5300" else "false")
    init = "    let mut pet = pet_hardware::Hardware::new(_peripherals, pet_logic::Config {" + fields + "});"
    return source, init
