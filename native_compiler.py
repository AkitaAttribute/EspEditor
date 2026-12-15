"""Deliberately restricted, statically typed Python-like language for bare-metal Rust.
No Python execution, heap, dynamic imports, or silent unsupported constructs.
"""
import ast
import re

SAMPLE = """# Native ESP32-S3 program
counter = 0
while True:
    print(counter)
    counter += 1
    sleep_ms(1000)
"""
HEADER = """#![no_std]
#![no_main]

use esp_backtrace as _;
use esp_hal::delay::Delay;
use esp_println::println;

esp_bootloader_esp_idf::esp_app_desc!();

#[esp_hal::main]
fn main() -> ! {
    let _peripherals = esp_hal::init(esp_hal::Config::default());
    let delay = Delay::new();
"""
BIN = {ast.Add: "wrapping_add", ast.Sub: "wrapping_sub", ast.Mult: "wrapping_mul",
       ast.LShift: "wrapping_shl", ast.RShift: "wrapping_shr"}
BITS = {ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^"}
COMPARE = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=",
           ast.Gt: ">", ast.GtE: ">="}


class CompileError(ValueError):
    pass


def fail(node, message):
    raise CompileError(f"Line {getattr(node, 'lineno', 1)}: {message}")


def rust_string(value):
    # Rust Unicode escapes differ from JSON/Python.
    return '"' + ''.join(
        {'"': '\\"', '\\': '\\\\', '\n': '\\n', '\r': '\\r', '\t': '\\t'}.get(
            c, c if 32 <= ord(c) < 127 else "\\u{" + format(ord(c), "x") + "}")
        for c in value) + '"'


class Compiler:
    def __init__(self):
        self.vars = {}
        self.lines = []
        self.indent = 1
        self.loops = 0

    def emit(self, line):
        self.lines.append("    " * self.indent + line)

    def name(self, node):
        if not isinstance(node, ast.Name) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", node.id):
            fail(node, "Use a simple ASCII variable name.")
        return "v_" + node.id

    def expression(self, node):
        if isinstance(node, ast.Constant):
            v = node.value
            if type(v) is bool:
                return ("true" if v else "false"), "bool"
            if type(v) is int and -2147483648 <= v <= 2147483647:
                return str(v) + "i32", "i32"
            if isinstance(v, str):
                return rust_string(v), "&'static str"
            fail(node, "Only signed 32-bit integers, booleans and string literals are supported.")
        if isinstance(node, ast.Name):
            name = self.name(node)
            if name not in self.vars:
                fail(node, "Unknown variable: " + node.id)
            return name, self.vars[name]
        if isinstance(node, ast.BinOp):
            a, ta = self.expression(node.left)
            b, tb = self.expression(node.right)
            if ta != "i32" or tb != "i32":
                fail(node, "Arithmetic requires integers.")
            kind = type(node.op)
            if kind in BIN:
                if kind in (ast.LShift, ast.RShift):
                    b = f"({b}) as u32"
                return f"({a}).{BIN[kind]}({b})", "i32"
            if kind in BITS:
                return f"({a} {BITS[kind]} {b})", "i32"
            fail(node, "Unsupported arithmetic operator.")
        if isinstance(node, ast.UnaryOp):
            # Permit the one negative literal outside the positive i32 range.
            if isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant) and type(node.operand.value) is int and node.operand.value == 2147483648:
                return "i32::MIN", "i32"
            value, typ = self.expression(node.operand)
            if isinstance(node.op, ast.Not) and typ == "bool":
                return f"!({value})", "bool"
            if isinstance(node.op, ast.USub) and typ == "i32":
                return f"({value}).wrapping_neg()", typ
            if isinstance(node.op, ast.Invert) and typ == "i32":
                return f"!({value})", typ
            fail(node, "Unsupported unary operation.")
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            a, ta = self.expression(node.left)
            b, tb = self.expression(node.comparators[0])
            op = COMPARE.get(type(node.ops[0]))
            if not op or ta != tb or (ta != "i32" and op not in ("==", "!=")):
                fail(node, "Unsupported comparison.")
            return f"({a} {op} {b})", "bool"
        if isinstance(node, ast.BoolOp):
            values = [self.expression(v) for v in node.values]
            if any(t != "bool" for _, t in values):
                fail(node, "Boolean operators require bool values.")
            join = " && " if isinstance(node.op, ast.And) else " || "
            return "(" + join.join(v for v, _ in values) + ")", "bool"
        fail(node, "Unsupported expression. Native mode is a restricted language, not full Python.")

    def assign(self, target, value, typ):
        name = self.name(target)
        if name in self.vars:
            if self.vars[name] != typ:
                fail(target, "A variable cannot change type.")
            self.emit(f"{name} = {value};")
        else:
            self.vars[name] = typ
            self.emit(f"let mut {name}: {typ} = {value};")

    def block(self, statements):
        previous = self.vars.copy()
        self.indent += 1
        for s in statements:
            self.statement(s)
        self.indent -= 1
        self.vars = previous

    def condition(self, node):
        code, typ = self.expression(node)
        if typ != "bool":
            fail(node, "Conditions must be explicit booleans.")
        return code

    def statement(self, node):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            value, typ = self.expression(node.value)
            self.assign(node.targets[0], value, typ)
        elif isinstance(node, ast.AugAssign):
            target = node.target
            name = self.name(target)
            if name not in self.vars:
                fail(node, "Initialize the variable before updating it.")
            expr = ast.copy_location(ast.BinOp(left=target, op=node.op, right=node.value), node)
            value, typ = self.expression(expr)
            self.assign(target, value, typ)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            if not isinstance(call.func, ast.Name) or call.keywords:
                fail(node, "Only print(...) and sleep_ms(...) calls are supported.")
            args = [self.expression(x) for x in call.args]
            if call.func.id == "print":
                fmt = " ".join("{}" for _ in args)
                self.emit('println!(' + rust_string(fmt) +
                          ''.join(", " + x for x, _ in args) + ');')
            elif call.func.id == "sleep_ms" and len(args) == 1 and args[0][1] == "i32":
                self.emit(f"delay.delay_millis(({args[0][0]}).max(0) as u32);")
            else:
                fail(node, "Use print(...) or sleep_ms(integer).")
        elif isinstance(node, ast.If):
            self.emit(f"if {self.condition(node.test)} {{")
            self.block(node.body)
            if node.orelse:
                self.emit("} else {")
                self.block(node.orelse)
            self.emit("}")
        elif isinstance(node, ast.While) and not node.orelse:
            self.emit(f"while {self.condition(node.test)} {{")
            self.loops += 1
            self.block(node.body)
            self.loops -= 1
            self.emit("}")
        elif isinstance(node, ast.For) and not node.orelse:
            call = node.iter
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                    and call.func.id == "range" and not call.keywords and 1 <= len(call.args) <= 2):
                fail(node, "Use for name in range(stop) or range(start, stop).")
            args = [self.expression(a) for a in call.args]
            if any(t != "i32" for _, t in args):
                fail(node, "range bounds must be integers.")
            name = self.name(node.target)
            if name in self.vars:
                fail(node, "Use a fresh loop variable; it is local to this loop.")
            start, stop = ("0i32", args[0][0]) if len(args) == 1 else (args[0][0], args[1][0])
            self.emit(f"for mut {name} in ({start})..({stop}) {{")
            self.vars[name] = "i32"
            self.loops += 1
            self.block(node.body)
            self.loops -= 1
            del self.vars[name]
            self.emit("}")
        elif isinstance(node, (ast.Break, ast.Continue)) and self.loops:
            self.emit("break;" if isinstance(node, ast.Break) else "continue;")
        elif isinstance(node, ast.Pass):
            self.emit("// pass")
        else:
            fail(node, "Unsupported statement. Use native Rust for advanced features.")


def translate(source):
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise CompileError(f"Line {exc.lineno}: {exc.msg}") from exc
    compiler = Compiler()
    for statement in tree.body:
        compiler.statement(statement)
    compiler.emit("loop { delay.delay_millis(1000); }")
    return HEADER + "\n".join(compiler.lines) + "\n}\n"
