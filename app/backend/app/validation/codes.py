"""Every validation code the checkers can emit, collected from their source.

A code is a stable key: the rule catalogue, the explanation surface and the
skill all look it up. Collecting the literals from the `issue(...)` calls keeps
the catalogue complete when a new check is added - a code that is not in this
set is a build error, not a silent `unmapped` at runtime.
"""

from __future__ import annotations

import ast
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _scan(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    out: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name != "issue" or len(node.args) < 2:
            continue
        arg = node.args[1]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            out.add(arg.value)
    return out


def _collect() -> frozenset[str]:
    found: set[str] = set()
    for path in HERE.glob("*.py"):
        found |= _scan(path)
    stages = HERE.parent / "stages"
    for path in stages.glob("*.py"):
        found |= _scan(path)
    return frozenset(found - {"episode", "page"})


CODES: frozenset[str] = _collect()
