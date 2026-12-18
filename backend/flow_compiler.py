"""Versioned control-flow graph to bare-metal Rust. Layout never affects execution."""
import ast
import re
from collections import defaultdict
from backend.native_compiler import HEADER, Compiler, CompileError, rust_string
from backend.pet_flow import PET_KINDS, CONFIG_KIND, CONFIG_DEFAULTS, migrate_flow, profile, rust_parts

KINDS = {
    "start": ["next"], "set_variable": ["next"], "print": ["next"],
    "delay_ms": ["next"], "decision": ["true", "false"], "loop_forever": ["next"],
    "action": ["next"], "stop": [], CONFIG_KIND: [], **PET_KINDS,
}
DEFAULTS = {
    "start": {}, "set_variable": {"name": "counter", "value": "counter + 1"},
    "print": {"expression": "counter"}, "delay_ms": {"duration": "1000"},
    "decision": {"condition": "counter > 10"}, "loop_forever": {},
    "action": {"description": "Describe the intended operation", "code": ""},
    "stop": {}, CONFIG_KIND: CONFIG_DEFAULTS, **{k: {} for k in PET_KINDS},
}
SAMPLE = {
    "version": 1, "program": {"name": "Counter demo", "target": "esp32s3"},
    "variables": [{"name": "counter", "type": "i32", "initial": 0}],
    "nodes": [
        {"id": "start", "type": "start", "label": "Start", "position": {"x": 60, "y": 40}, "data": {}},
        {"id": "loop", "type": "loop_forever", "label": "Main loop", "position": {"x": 60, "y": 165}, "data": {}},
        {"id": "print", "type": "print", "label": "Print counter", "position": {"x": 60, "y": 290}, "data": {"expression": "counter"}},
        {"id": "increment", "type": "set_variable", "label": "Increment counter", "position": {"x": 60, "y": 415}, "data": {"name": "counter", "value": "counter + 1"}},
        {"id": "delay", "type": "delay_ms", "label": "Wait one second", "position": {"x": 330, "y": 415}, "data": {"duration": 1000}},
    ],
    "edges": [{"from": a, "to": b, "port": "next"} for a,b in
              [("start","loop"),("loop","print"),("print","increment"),("increment","delay"),("delay","loop")]],
}
OPS = {"add": ast.Add, "sub": ast.Sub, "mul": ast.Mult, "and": ast.BitAnd,
       "or": ast.BitOr, "xor": ast.BitXor, "shl": ast.LShift, "shr": ast.RShift,
       "eq": ast.Eq, "ne": ast.NotEq, "lt": ast.Lt, "le": ast.LtE,
       "gt": ast.Gt, "ge": ast.GtE}
TYPES = {"i32": "i32", "bool": "bool", "string": "&'static str"}


def error(message):
    raise CompileError(message)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", value):
        error("Variable names must be ASCII identifiers (1–64 characters).")
    return "v_" + value


def items(value, name, limit):
    if not isinstance(value, list) or len(value) > limit:
        error(f"{name} must be a list of at most {limit} items.")
    if any(not isinstance(x, dict) for x in value):
        error(f"{name} must contain objects.")
    return value


def expression_ast(value):
    if isinstance(value, dict):
        kind = value.get("kind")
        if kind == "literal" and type(value.get("value")) in (str, int, bool):
            return ast.Constant(value=value["value"])
        if kind == "var":
            identifier(value.get("name"))
            return ast.Name(id=value["name"], ctx=ast.Load())
        if kind == "binary_op" and isinstance(value.get("op"), str) and value["op"] in OPS:
            op = OPS[value["op"]]()
            left, right = expression_ast(value.get("left")), expression_ast(value.get("right"))
            if isinstance(op, ast.cmpop):
                return ast.Compare(left=left, ops=[op], comparators=[right])
            return ast.BinOp(left=left, op=op, right=right)
        error("Invalid structured expression.")
    if type(value) in (int, bool):
        return ast.Constant(value=value)
    if isinstance(value, str) and len(value) <= 4096:
        try:
            return ast.parse(value, mode="eval").body
        except SyntaxError as exc:
            error("Invalid expression: " + exc.msg)
    error("Expected an integer, boolean, expression string, or expression object.")


def compile_flow(flow):
    flow = migrate_flow(flow)
    if not isinstance(flow, dict) or type(flow.get("version")) is not int or flow["version"] != 1:
        error("Expected a version 1 flow object.")
    program = flow.get("program")
    if not isinstance(program, dict) or program.get("target") != "esp32s3":
        error("Target must be esp32s3.")
    nodes = items(flow.get("nodes"), "nodes", 300)
    edges = items(flow.get("edges"), "edges", 600)
    variables = items(flow.get("variables", []), "variables", 128)
    by_id = {}
    for node in nodes:
        nid, kind = node.get("id"), node.get("type")
        if not isinstance(nid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", nid) or nid in by_id:
            error("Node IDs must be unique ASCII identifiers.")
        if not isinstance(kind, str) or kind not in KINDS:
            error(f"{nid}: unknown node type.")
        if not isinstance(node.get("data", {}), dict):
            error(f"{nid}: data must be an object.")
        by_id[nid] = node
    starts = [n["id"] for n in nodes if n["type"] == "start"]
    if len(starts) != 1:
        error("A flow must have exactly one Start node.")
    outgoing = defaultdict(dict)
    for edge in edges:
        a,b,p = edge.get("from"),edge.get("to"),edge.get("port","next")
        if not isinstance(a,str) or not isinstance(b,str) or a not in by_id or b not in by_id:
            error("Edge references a missing node.")
        if by_id[a]["type"] == CONFIG_KIND or by_id[b]["type"] == CONFIG_KIND:
            error("Configuration nodes are declarative; do not connect them to execution edges.")
        if b == starts[0]:
            error("Start cannot have incoming edges.")
        if not isinstance(p,str) or p not in KINDS[by_id[a]["type"]] or p in outgoing[a]:
            error(f"{a}: invalid or duplicate output port.")
        outgoing[a][p] = b
    for nid,node in by_id.items():
        if set(outgoing[nid]) != set(KINDS[node["type"]]):
            error(f"{nid}: connect all output ports ({', '.join(KINDS[node['type']])}).")
    visited, todo = set(), starts.copy()
    while todo:
        nid = todo.pop()
        if nid not in visited:
            visited.add(nid)
            todo.extend(outgoing[nid].values())
    execution_ids = {nid for nid, node in by_id.items() if node["type"] != CONFIG_KIND}
    if visited != execution_ids:
        error("Unreachable nodes: " + ", ".join(sorted(execution_ids-visited)))
    compiler = Compiler()
    pet = profile(program, nodes)
    # Emit only the helpers required by the generated main function.
    # Raw Rust action nodes may refer to the original helpers directly,
    # so preserve their scope and allow only those optional declarations.
    kinds = {n["type"] for n in nodes}
    header = HEADER
    if "print" not in kinds:
        if "action" in kinds:
            header = header.replace("use esp_println::println;", "#[allow(unused_imports)]\nuse esp_println::println;")
        else:
            header = header.replace("use esp_println::println;\n", "")
    needs_delay = "stop" in kinds or ("delay_ms" in kinds and not pet)
    if not needs_delay:
        if "action" in kinds:
            header = header.replace("    let delay = Delay::new();", "    #[allow(unused_variables)]\n    let delay = Delay::new();")
        else:
            header = header.replace("use esp_hal::delay::Delay;\n", "")
            header = header.replace("    let delay = Delay::new();\n", "")
    lines = [header.rstrip()]
    if pet:
        modules, init = rust_parts(pet)
        lines = [header.replace('#[esp_hal::main]', modules + '\n#[esp_hal::main]', 1).rstrip(), init]
    for variable in variables:
        name = identifier(variable.get("name"))
        typ = variable.get("type")
        if not isinstance(typ,str) or typ not in TYPES or name in compiler.vars:
            error("Invalid or duplicate variable declaration: " + name)
        initial = variable.get("initial")
        if (typ == "i32" and type(initial) is not int or
            typ == "bool" and type(initial) is not bool or
            typ == "string" and not isinstance(initial,str)):
            error("Initial value does not match type: " + name)
        value, value_type = compiler.expression(ast.Constant(value=initial))
        compiler.vars[name] = TYPES[typ]
        lines.append(f"    let mut {name}: {value_type} = {value};")
    nodes = [n for n in nodes if n["type"] != CONFIG_KIND]
    indexes = {n["id"]: i for i,n in enumerate(nodes)}
    lines += [f"    let mut state: u16 = {indexes[starts[0]]};", "    loop {", "        match state {"]
    def expr(value, expected=None):
        code, typ = compiler.expression(expression_ast(value))
        if expected is not None and typ != expected:
            error(f"Expected {expected}, got {typ}.")
        return code
    for node in nodes:
        nid,kind,data = node["id"],node["type"],node.get("data",{})
        links = outgoing[nid]
        lines.append(f"            {indexes[nid]} => {{ // {nid}")
        try:
            if kind == "set_variable":
                name = identifier(data.get("name"))
                if name not in compiler.vars:
                    error("Declare variable first: " + name)
                lines.append(f"                {name} = {expr(data.get('value'),compiler.vars[name])};")
            elif kind == "print":
                lines.append('                println!("{}", ' + expr(data.get("expression")) + ');')
            elif kind == "delay_ms":
                wait = "pet.wait_ms" if pet else "delay.delay_millis"
                lines.append("                " + wait + "((" + expr(data.get("duration"),"i32") + ").max(0) as u32);")
            elif kind == "decision":
                condition = expr(data.get("condition"),"bool")
                lines.append(f"                state = if {condition} {{ {indexes[links['true']]} }} else {{ {indexes[links['false']]} }};")
            elif kind == "action":
                code = data.get("code")
                if not isinstance(code,str) or not code.strip() or len(code)>24000:
                    error("Action needs real Rust statements. A description alone cannot be built.")
                lines.extend("                " + line for line in code.splitlines())
            elif kind in PET_KINDS:
                method = {"pet_time": "tick", "pet_input": "input", "pet_render": "render"}[kind]
                lines.append(f"                pet.{method}();")
            elif kind == "stop":
                lines.append("                loop { delay.delay_millis(1000); }")
            if "next" in links:
                lines.append(f"                state = {indexes[links['next']]};")
        except CompileError as exc:
            error(f"{nid}: {exc}")
        lines.append("            }")
    lines += ["            _ => unreachable!(),", "        }", "    }", "}"]
    return "\n".join(lines) + "\n"
