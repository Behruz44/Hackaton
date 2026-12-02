"""Small git helpers shared by the CI scripts (added lines, added files, commit messages).

Paths returned by these helpers are relative to the project directory (market-command/), the same
directory the CI scripts run from.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
ZERO_SHA = "0" * 40
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def git(*args: str) -> str:
    """Run git in the project directory and return stdout; raise on a non-zero exit code."""
    proc = subprocess.run(  # noqa: S603 - fixed executable, arguments built by this module
        ["git", *args],  # noqa: S607 - git is resolved from PATH in CI and locally
        cwd=PROJECT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        msg = f"git {' '.join(args[:3])} failed ({proc.returncode}): {proc.stderr.strip()[:300]}"
        raise RuntimeError(msg)
    return proc.stdout


def prefix() -> str:
    """Return the project directory relative to the repository root, with a trailing slash (or '')."""
    return git("rev-parse", "--show-prefix").strip()


def root_commit() -> str:
    """Return the baseline root commit (the first parentless commit reachable from HEAD)."""
    return git("rev-list", "--max-parents=0", "HEAD").split()[0]


def resolve_base(base: str | None) -> str:
    """Return a usable base commit: the given one, or the root commit when it is empty or all zeros."""
    if not base or base == ZERO_SHA:
        return root_commit()
    return base


def relative(path: str) -> str:
    """Return a tool-reported path relative to the project directory, with forward slashes."""
    p = Path(path)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(PROJECT).as_posix()
        except ValueError:
            return p.as_posix()
    return p.as_posix()


def _strip(path: str, pre: str) -> str | None:
    return path[len(pre):] if path.startswith(pre) else None


def added_lines(base: str, head: str = "HEAD") -> dict[str, set[int]]:
    """Map each file changed between base and head to the line numbers added or modified in head."""
    pre = prefix()
    out: dict[str, set[int]] = {}
    current: str | None = None
    for line in git("diff", "-U0", "--no-color", "--no-renames", base, head, "--", ".").splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            current = _strip(target[2:], pre) if target.startswith("b/") else None
            if current is not None:
                out.setdefault(current, set())
            continue
        match = _HUNK.match(line)
        if match and current is not None:
            start, count = int(match.group(1)), int(match.group(2) or "1")
            out[current].update(range(start, start + count))
    return out


def added_files(base: str, head: str = "HEAD") -> list[str]:
    """Return files added between base and head (relative to the project directory)."""
    pre = prefix()
    names = git("diff", "--name-only", "--diff-filter=A", "--no-renames", base, head, "--", ".").splitlines()
    return sorted(p for p in (_strip(n, pre) for n in names) if p is not None)


def commit_messages(base: str, head: str = "HEAD") -> list[tuple[str, str]]:
    """Return (short sha, full message) for every commit in base..head."""
    raw = git("log", "--format=%h%x00%B%x1e", f"{base}..{head}")
    pairs = []
    for record in raw.split("\x1e"):
        sha, sep, message = record.strip("\n").partition("\x00")
        if sep:
            pairs.append((sha, message))
    return pairs
