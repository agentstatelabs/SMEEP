"""The tools a model can call in `mode: tools` tests, and the sandbox they run in.

SMEEP runs these itself rather than handing them to an agent framework, so a
test's outcome depends only on the model, the prompt and the files the plan
seeds. Every tool works inside one directory per test. Paths are relative to
it, and anything that would resolve outside it is refused -- including through
a symlink -- so a model can't read or write the machine running the
benchmark. Tool output never contains the sandbox's absolute path either,
which keeps the host's home directory out of results that get published.
"""

from __future__ import annotations

import ast
import operator
from pathlib import Path

MAX_READ_CHARS = 20_000
MAX_WRITE_CHARS = 100_000


class ToolError(Exception):
    """A call the model made wrongly: bad arguments, missing file, unsafe path.

    Its message goes back to the model as the tool result, the same way a real
    tool would report a failure, so the model gets a chance to recover.
    """


# ── Definitions, in the shape Ollama's /api/chat `tools` parameter takes ─────


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


DEFINITIONS = {
    "list_files": _fn(
        "list_files",
        "List the files in the workspace.",
        {},
        [],
    ),
    "read_file": _fn(
        "read_file",
        "Read a text file from the workspace and return its contents.",
        {"path": {"type": "string", "description": "File name, relative to the workspace."}},
        ["path"],
    ),
    "write_file": _fn(
        "write_file",
        "Write text to a file in the workspace, replacing it if it exists.",
        {
            "path": {"type": "string", "description": "File name, relative to the workspace."},
            "content": {"type": "string", "description": "The full text to write."},
        },
        ["path", "content"],
    ),
    "calculate": _fn(
        "calculate",
        "Evaluate an arithmetic expression, e.g. '(17 + 25) * 3'. Supports + - * / // % ** and parentheses.",
        {"expression": {"type": "string", "description": "The expression to evaluate."}},
        ["expression"],
    ),
}

NAMES = tuple(DEFINITIONS)


def definitions(names: list[str] | None = None) -> list[dict]:
    """Tool definitions to offer the model; all of them when `names` is None."""
    chosen = NAMES if names is None else names
    unknown = [n for n in chosen if n not in DEFINITIONS]
    if unknown:
        raise ValueError(f"unknown tool(s): {', '.join(unknown)}")
    return [DEFINITIONS[n] for n in chosen]


# ── Sandbox ──────────────────────────────────────────────────────────────────


class Sandbox:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def _path(self, raw) -> Path:
        if not isinstance(raw, str) or not raw.strip():
            raise ToolError("path must be a non-empty string")
        rel = Path(raw.strip())
        if rel.is_absolute():
            raise ToolError("path must be relative to the workspace")
        target = (self.root / rel).resolve()
        if target != self.root and not target.is_relative_to(self.root):
            raise ToolError("path is outside the workspace")
        return target

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def list_files(self) -> str:
        files = sorted(self._rel(p) for p in self.root.rglob("*") if p.is_file())
        return "\n".join(files) if files else "(the workspace is empty)"

    def read_file(self, path) -> str:
        p = self._path(path)
        if not p.is_file():
            raise ToolError(f"no such file: {self._rel(p) if p != self.root else path}")
        text = p.read_text(encoding="utf-8", errors="replace")
        if len(text) > MAX_READ_CHARS:
            return text[:MAX_READ_CHARS] + f"\n[truncated at {MAX_READ_CHARS} characters]"
        return text

    def write_file(self, path, content) -> str:
        if not isinstance(content, str):
            raise ToolError("content must be a string")
        if len(content) > MAX_WRITE_CHARS:
            raise ToolError(f"content is longer than {MAX_WRITE_CHARS} characters")
        p = self._path(path)
        if p == self.root:
            raise ToolError("path must name a file")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"wrote {len(content)} characters to {self._rel(p)}"

    def call(self, name: str, args) -> str:
        """Run one tool call. Raises ToolError for anything the model got wrong."""
        if name not in DEFINITIONS:
            raise ToolError(f"unknown tool: {name}")
        if not isinstance(args, dict):
            raise ToolError("arguments must be a JSON object")
        required = DEFINITIONS[name]["function"]["parameters"]["required"]
        missing = [k for k in required if k not in args]
        if missing:
            raise ToolError(f"missing argument(s): {', '.join(missing)}")
        if name == "list_files":
            return self.list_files()
        if name == "read_file":
            return self.read_file(args["path"])
        if name == "write_file":
            return self.write_file(args["path"], args["content"])
        if name == "calculate":
            return calculate(args["expression"])
        raise ToolError(f"unknown tool: {name}")  # unreachable; keeps the table honest


# ── calculate: arithmetic only, never eval ───────────────────────────────────

_BINARY = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
MAX_EXPONENT = 100
MAX_EXPRESSION = 200


def calculate(expression) -> str:
    if not isinstance(expression, str) or not expression.strip():
        raise ToolError("expression must be a non-empty string")
    if len(expression) > MAX_EXPRESSION:
        raise ToolError(f"expression is longer than {MAX_EXPRESSION} characters")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError:
        raise ToolError("not a valid arithmetic expression") from None

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
                raise ToolError(f"exponent larger than {MAX_EXPONENT}")
            return _BINARY[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](ev(node.operand))
        raise ToolError("only numbers, + - * / // % ** and parentheses are allowed")

    try:
        value = ev(tree)
    except ZeroDivisionError:
        raise ToolError("division by zero") from None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)
