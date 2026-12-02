"""List the Python files that count as new code for the strict lint profile and mypy --strict.

New code is every Python file added after the baseline root commit, plus mc_ai/ and mc_mvp/evidence.py.

    python scripts/new_code.py              # all new code, one path per line
    python scripts/new_code.py --no-tests   # without test files (used for mypy --strict)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import gitdiff

ALWAYS_NEW = ("mc_ai", "mc_mvp/evidence.py")


def is_test(path: str) -> bool:
    """Return True for test modules and files inside a tests/ directory."""
    parts = Path(path).parts
    return "tests" in parts or Path(path).name.startswith("test_")


def new_code(*, include_tests: bool = True) -> list[str]:
    """Return new-code Python files that exist in the working tree, relative to the project directory."""
    project = gitdiff.PROJECT
    files = {p for p in gitdiff.added_files(gitdiff.root_commit()) if p.endswith(".py")}
    for item in ALWAYS_NEW:
        target = project / item
        if target.is_dir():
            files.update(p.relative_to(project).as_posix() for p in target.rglob("*.py"))
        elif target.is_file():
            files.add(item)
    existing = (f for f in files if (project / f).is_file())
    return sorted(f for f in existing if include_tests or not is_test(f))


def main() -> int:
    """Print the list; exit code 0 even when it is empty."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-tests", action="store_true", help="exclude test files")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")   # one path per '\n' on every platform (shell mapfile reads it)
    sys.stdout.write("".join(f"{p}\n" for p in new_code(include_tests=not args.no_tests)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
