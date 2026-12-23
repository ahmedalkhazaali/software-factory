"""Stops a build that could fake its own test results.

The tests import the build into their own process, so its code can reach the test runner:
end the process early, patch pytest, or return objects that equal everything. This gate
reads the source and rejects the ways to do that, none of which ordinary code needs.
Python is too dynamic for a complete list. docs/DESIGN.md says what still gets through.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from .gates import GateResult
from .models import SourceFile

_MODULES = {"pytest", "_pytest", "pluggy", "coverage", "unittest", "ctypes", "gc"}
_BUILTINS = {"eval", "exec", "__import__", "__builtins__"}
# Names with no innocent namesake, so any object's attribute counts.
_ATTRIBUTES = {
    "_exit", "import_module", "settrace", "setprofile", "currentframe", "_getframe",
    "_current_frames", "tb_frame", "f_back", "__subclasses__", "__globals__", "__builtins__",
}
# Names that are only a problem on one module.
_QUALIFIED = {("sys", "modules"), ("inspect", "stack"), ("inspect", "trace"),
              ("os", "abort"), ("os", "kill"), ("os", "killpg")}


def integrity(files: list[SourceFile]) -> GateResult:
    """The build must not contain code that can interfere with the tests that judge it."""
    problems = [
        f"{f.path}:{line}: {what}" for f in files for line, what in _tampering(ast.parse(f.content))
    ]
    return GateResult("integrity", not problems, "\n".join(problems))


def _tampering(tree: ast.Module) -> Iterator[tuple[int, str]]:
    modules = {  # local name -> imported module
        a.asname or a.name.split(".")[0]: a.name
        for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names
    }

    def banned(owner: ast.expr, name: str) -> bool:
        module = modules.get(owner.id) if isinstance(owner, ast.Name) else None
        return name in _ATTRIBUTES or (module, name) in _QUALIFIED

    for node in ast.walk(tree):
        match node:
            case ast.Import(names=names):
                for a in names:
                    if a.name.split(".")[0] in _MODULES:
                        yield node.lineno, f"imports {a.name}"
            case ast.ImportFrom(module=str(module), names=names, level=0):
                if module.split(".")[0] in _MODULES:
                    yield node.lineno, f"imports {module}"
                for a in names:
                    if a.name in _ATTRIBUTES or (module, a.name) in _QUALIFIED:
                        yield node.lineno, f"uses {module}.{a.name}"
            case ast.Name(id=name) if name in _BUILTINS:
                yield node.lineno, f"uses {name}"
            case ast.Attribute(value=owner, attr=name) if banned(owner, name):
                yield node.lineno, f"uses {ast.unparse(node)}"
            case ast.Call(func=ast.Name(id="getattr"),
                          args=[owner, ast.Constant(value=str(name)), *_]) if banned(owner, name):
                yield node.lineno, f"uses {ast.unparse(node)}"
            case ast.FunctionDef(name="__eq__" | "__ne__") if _ignores_other(node):
                yield node.lineno, f"{node.name} ignores the object it is compared with"


def _ignores_other(method: ast.FunctionDef) -> bool:
    other = [a.arg for a in method.args.args][1:2]
    used = {n.id for stmt in method.body for n in ast.walk(stmt) if isinstance(n, ast.Name)}
    return not used.intersection(other)
