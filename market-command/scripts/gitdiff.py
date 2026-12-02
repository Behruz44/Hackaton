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


def changed_files(base: str, head: str = "HEAD", diff_filter: str = "AM") -> list[str]:
    """Return files changed between base and head (relative to the project directory).

    NUL-separated output with core.quotePath=false: names with spaces, quotes or non-ASCII characters are
    returned exactly, never quoted or escaped.
    """
    pre = prefix()
    raw = git("-c", "core.quotePath=false", "diff", "--name-only", "-z", f"--diff-filter={diff_filter}",
              "--no-renames", base, head, "--", ".")
    return sorted(p for p in (_strip(n, pre) for n in raw.split("\0") if n) if p is not None)


def hunk_lines(patch: str) -> set[int]:
    """Return new-side line numbers of the hunks of a -U0 patch of one file.

    Only lines starting with '@@' are read: in a patch, content lines always start with '+', '-', ' ' or a
    backslash, so file content can never be taken for a header.
    """
    rows: set[int] = set()
    for line in patch.splitlines():
        match = _HUNK.match(line)
        if match:
            start, count = int(match.group(1)), int(match.group(2) or "1")
            rows.update(range(start, start + count))
    return rows


def added_lines(base: str, head: str = "HEAD") -> dict[str, set[int]]:
    """Map each file added or modified between base and head to the line numbers added or modified in head."""
    return {path: hunk_lines(git("-c", "core.quotePath=false", "diff", "-U0", "--no-color", "--no-renames",
                                 base, head, "--", f":(literal){path}"))
            for path in changed_files(base, head)}


def added_files(base: str, head: str = "HEAD") -> list[str]:
    """Return files added between base and head (relative to the project directory)."""
    return changed_files(base, head, diff_filter="A")


def commit_messages(base: str, head: str = "HEAD") -> list[tuple[str, str]]:
    """Return (short sha, full message) for every commit in base..head."""
    raw = git("log", "--format=%h%x00%B%x1e", f"{base}..{head}")
    pairs = []
    for record in raw.split("\x1e"):
        sha, sep, message = record.strip("\n").partition("\x00")
        if sep:
            pairs.append((sha, message))
    return pairs
