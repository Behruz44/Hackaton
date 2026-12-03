"""Layer boundaries: protected packages must not import a banned package, directly or through a module chain.

    python scripts/check_layers.py                 # exit code 0 when there are no violations
    python scripts/check_layers.py --out x.json    # JSON report for scripts/ci.py

Rule (docs/ARCHITECTURE.md): mc_core and mc_mvp (including EV, mc_mvp/evidence.py) do not import mc_ai.
The graph is built per module: `import a.b.c` executes a, a.b and a.b.c; `from a.b import x` executes a, a.b and
a.b.x when x is a module; relative imports resolve against their own package. Imports inside functions and calls to
`importlib.import_module("...")` / `__import__("...")` with a constant string count too: a deferred import is still
an import, and the boundary must not depend on which function happens to run. Package tests are checked the same way.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import deque
from pathlib import Path
from typing import TypedDict

ROOT = Path(__file__).resolve().parent.parent
RULES: dict[str, tuple[str, ...]] = {"mc_ai": ("mc_core", "mc_mvp")}  # banned package -> protected packages
SKIP_DIRS = {"__pycache__", ".venv", "node_modules", ".pytest_cache"}


class Violation(TypedDict):
    """A protected module that reaches the banned package."""

    module: str
    file: str
    banned: str
    chain: list[str]


class ParseError(TypedDict):
    """A module that could not be parsed."""

    module: str
    error: str


class Report(TypedDict):
    """Result of a layer check."""

    rules: dict[str, list[str]]
    modules: int
    violations: list[Violation]
    errors: list[ParseError]


def module_files(root: Path) -> dict[str, Path]:
    """Map module name to file for every top-level package (a directory with __init__.py)."""
    mods: dict[str, Path] = {}
    for pkg in sorted(p for p in root.iterdir() if p.is_dir() and (p / "__init__.py").exists()):
        for f in sorted(pkg.rglob("*.py")):
            rel = f.relative_to(root)
            if SKIP_DIRS & set(rel.parts):
                continue
            parts = list(rel.with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            mods[".".join(parts)] = f
    return mods


def _chain(name: str) -> list[str]:
    parts = name.split(".")
    return [".".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _const_str(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _from_target(node: ast.ImportFrom, pkg: str) -> str:
    if not node.level:
        return node.module or ""
    base = pkg.split(".")
    if node.level > 1:
        base = base[: len(base) - (node.level - 1)]
    return ".".join([*base, node.module] if node.module else base)


def imports_of(mod: str, path: Path, *, is_pkg: bool) -> set[str]:
    """Return the module names executed by the imports of one file (with their parent packages)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    pkg = mod if is_pkg else mod.rpartition(".")[0]
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                out.update(_chain(alias.name))
        elif isinstance(node, ast.ImportFrom):
            target = _from_target(node, pkg)
            if target:
                out.update(_chain(target))
                out.update(f"{target}.{a.name}" for a in node.names if a.name != "*")
        elif isinstance(node, ast.Call) and node.args:
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            text = _const_str(node.args[0])
            if text and name in {"import_module", "__import__"}:
                out.update(_chain(text))
    return out


def _path_to(start: str, banned: str, graph: dict[str, set[str]]) -> list[str] | None:
    """Return the shortest import chain from start to a module of the banned package (breadth-first)."""
    prev: dict[str, str | None] = {start: None}
    queue = deque([start])
    while queue:
        cur = queue.popleft()
        for nxt in sorted(graph.get(cur, ())):
            if nxt in prev:
                continue
            prev[nxt] = cur
            if nxt == banned or nxt.startswith(banned + "."):
                chain = [nxt]
                while (back := prev[chain[-1]]) is not None:
                    chain.append(back)
                return chain[::-1]
            if nxt in graph:  # external and standard-library modules are not expanded
                queue.append(nxt)
    return None


def check(root: Path = ROOT, rules: dict[str, tuple[str, ...]] = RULES) -> Report:
    """Build the import graph under root and report every protected module that reaches a banned package."""
    files = module_files(root)
    graph: dict[str, set[str]] = {}
    errors: list[ParseError] = []
    for mod, path in files.items():
        try:
            graph[mod] = imports_of(mod, path, is_pkg=path.name == "__init__.py")
        except SyntaxError as exc:
            errors.append({"module": mod, "error": f"cannot parse: {exc.msg}"})
            graph[mod] = set()
    violations: list[Violation] = []
    for banned, protected in rules.items():
        for start in sorted(m for m in graph if m.split(".")[0] in protected):
            chain = _path_to(start, banned, graph)
            if chain:
                violations.append({"module": start, "file": files[start].relative_to(root).as_posix(),
                                   "banned": banned, "chain": chain})
    return {"rules": {k: list(v) for k, v in rules.items()}, "modules": len(graph),
            "violations": violations, "errors": errors}


def main() -> int:
    """Run the check, optionally write the JSON report, and print a summary."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", help="write the JSON report here")
    args = parser.parse_args()
    res = check()
    if args.out:
        Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for v in res["violations"]:
        sys.stdout.write(f"VIOLATION {v['file']}: {' -> '.join(v['chain'])}\n")
    for e in res["errors"]:
        sys.stdout.write(f"ERROR {e['module']}: {e['error']}\n")
    ok = not res["violations"] and not res["errors"]
    summary = f"modules {res['modules']}, violations {len(res['violations'])}, errors {len(res['errors'])}"
    sys.stdout.write(f"{'PASS' if ok else 'FAIL'}  layers: {summary}\n")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
