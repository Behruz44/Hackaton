"""Lint gate for changed lines of existing files: the full rule set of ruff.toml, without its legacy ignores.

ruff.toml ignores the codes that already fire on the baseline. This gate keeps those codes from creeping
back in: every line added or modified in base..HEAD of a file that is not new code is checked against the
whole 'select' set. New files are checked separately with the strict profile.

    python scripts/ruff_changed_lines.py --base <sha>      # exit code 1 on any violation on a changed line
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from typing import Any

import gitdiff
import new_code

# Ignored on changed lines too: by design, not legacy (see ruff.toml). RUF001 - RU/UZ interface strings.
BY_DESIGN = ("RUF001",)


def per_file_ignores() -> str:
    """Return an inline ruff setting with the per-file ignores of both profiles.

    Test files get the test exemptions of ruff-strict.toml (asserts, magic numbers); files listed in ruff.toml
    keep their documented exemptions. Without this, --isolated would apply rules to tests that the strict
    profile deliberately does not.
    """
    merged: dict[str, set[str]] = {}
    for name in ("ruff-strict.toml", "ruff.toml"):
        conf = tomllib.loads((gitdiff.PROJECT / name).read_text(encoding="utf-8"))
        for pattern, codes in conf.get("lint", {}).get("per-file-ignores", {}).items():
            merged.setdefault(pattern, set()).update(codes)
    body = ", ".join(f"{json.dumps(p)} = {json.dumps(sorted(c))}" for p, c in sorted(merged.items()))
    return f"lint.per-file-ignores = {{{body}}}"


def violations(base: str, ruff: str = "ruff") -> list[dict[str, Any]]:
    """Return ruff diagnostics that fall on added or modified lines of existing (non-new) Python files."""
    changed = {p: rows for p, rows in gitdiff.added_lines(base).items() if p.endswith(".py") and rows}
    fresh = set(new_code.new_code())
    targets = {p: rows for p, rows in changed.items() if p not in fresh and (gitdiff.PROJECT / p).is_file()}
    if not targets:
        return []
    config = tomllib.loads((gitdiff.PROJECT / "ruff.toml").read_text(encoding="utf-8"))
    select = ",".join(config["lint"]["select"])
    cmd = [ruff, "check", "--isolated", "--no-cache", "--output-format", "json",
           "--select", select, "--ignore", ",".join(BY_DESIGN), "--config", per_file_ignores(),
           "--line-length", str(config["line-length"]), "--target-version", config["target-version"], *sorted(targets)]
    proc = subprocess.run(cmd, cwd=gitdiff.PROJECT, capture_output=True, text=True, encoding="utf-8", check=False)  # noqa: S603
    if proc.returncode not in (0, 1):
        msg = f"ruff failed ({proc.returncode}): {proc.stderr.strip()[:300]}"
        raise RuntimeError(msg)
    found: list[dict[str, Any]] = []
    for item in json.loads(proc.stdout or "[]"):
        rel = gitdiff.relative(item["filename"])
        if rel in targets and item["location"]["row"] in targets[rel]:
            row = item["location"]["row"]
            found.append({"file": rel, "line": row, "code": item["code"], "message": item["message"]})
    return found


def main() -> int:
    """Print violations on changed lines and return 1 if there are any."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="", help="base commit (default: the baseline root commit)")
    parser.add_argument("--ruff", default="ruff", help="ruff executable")
    args = parser.parse_args()
    found = violations(gitdiff.resolve_base(args.base), args.ruff)
    for v in found:
        sys.stdout.write(f"{v['file']}:{v['line']}: {v['code']} {v['message']}\n")
    sys.stdout.write(f"{'FAIL' if found else 'PASS'}  changed-lines lint: {len(found)} violation(s)\n")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
