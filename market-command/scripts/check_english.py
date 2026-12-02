"""English-only gate for engineering text.

Cyrillic is rejected in:
  * commit messages of base..HEAD;
  * the pull request title and description (read from the GitHub event file);
  * comments and docstrings on added or modified lines of Python files;
  * added or modified lines of Markdown files.
String literals in Python (user-interface text, RU/UZ) are allowed.

    python scripts/check_english.py --base <sha> [--event "$GITHUB_EVENT_PATH"]
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

import gitdiff

CYRILLIC = re.compile("[\u0400-\u052f\u1c80-\u1c8f\u2de0-\u2dff\ua640-\ua69f]")


@dataclass(frozen=True)
class Finding:
    """One place where Cyrillic is not allowed."""

    where: str
    kind: str
    text: str

    def render(self) -> str:
        """Return a one-line report."""
        return f"{self.where}: Cyrillic in {self.kind}: {self.text[:100]}"


def docstring_lines(source: str) -> set[int] | None:
    """Return line numbers covered by module, class and function docstrings; None if the source does not parse."""
    lines: set[int] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str) and first.end_lineno is not None):
                lines.update(range(first.lineno, first.end_lineno + 1))
    return lines


def python_findings(path: str, source: str, rows: set[int]) -> list[Finding]:
    """Return Cyrillic in comments and docstrings that touch the given lines."""
    found: list[Finding] = []
    text_lines = source.splitlines()
    docs = docstring_lines(source)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, SyntaxError):
        tokens = None
    if tokens is None or docs is None:
        # Cannot tell comments and docstrings from string literals: any Cyrillic on a changed line is reported.
        found.extend(Finding(f"{path}:{r}", "unparsable file", text_lines[r - 1].strip())
                     for r in sorted(rows) if r <= len(text_lines) and CYRILLIC.search(text_lines[r - 1]))
        return found
    found.extend(Finding(f"{path}:{tok.start[0]}", "comment", tok.string.strip()) for tok in tokens
                 if tok.type == tokenize.COMMENT and tok.start[0] in rows and CYRILLIC.search(tok.string))
    found.extend(Finding(f"{path}:{row}", "docstring", text_lines[row - 1].strip())
                 for row in sorted(docs & rows)
                 if row <= len(text_lines) and CYRILLIC.search(text_lines[row - 1]))
    return found


def read_text(file: Path) -> str:
    """Read a changed file as text: a byte-order mark is dropped, invalid UTF-8 never stops the check."""
    return file.read_bytes().decode("utf-8-sig", errors="replace")


def markdown_findings(path: str, source: str, rows: set[int]) -> list[Finding]:
    """Return Cyrillic on the given lines of a Markdown file."""
    text_lines = source.splitlines()
    return [Finding(f"{path}:{r}", "Markdown", text_lines[r - 1].strip())
            for r in sorted(rows) if r <= len(text_lines) and CYRILLIC.search(text_lines[r - 1])]


def message_findings(label: str, message: str) -> list[Finding]:
    """Return Cyrillic lines of a commit message, PR title or PR description."""
    return [Finding(label, "message", line.strip()) for line in message.splitlines() if CYRILLIC.search(line)]


def event_findings(event_path: str | None) -> list[Finding]:
    """Return Cyrillic in the pull request title and description, if the event is a pull request."""
    if not event_path or not Path(event_path).is_file():
        return []
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    pr = event.get("pull_request") or {}
    title = message_findings("PR title", pr.get("title") or "")
    return [*title, *message_findings("PR description", pr.get("body") or "")]


def check(base: str, event_path: str | None = None) -> list[Finding]:
    """Run every English-only rule for base..HEAD."""
    found: list[Finding] = []
    for sha, message in gitdiff.commit_messages(base):
        found.extend(message_findings(f"commit {sha}", message))
    found.extend(event_findings(event_path))
    for path, rows in sorted(gitdiff.added_lines(base).items()):
        file = gitdiff.PROJECT / path
        if not rows or not file.is_file():
            continue
        if path.endswith(".py"):
            found.extend(python_findings(path, read_text(file), rows))
        elif path.lower().endswith(".md"):
            found.extend(markdown_findings(path, read_text(file), rows))
    return found


def main() -> int:
    """Print findings and return 1 if there are any."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="", help="base commit; empty or all zeros means an initial push")
    parser.add_argument("--event", default=None, help="GitHub event JSON (for the PR title and description)")
    args = parser.parse_args()
    if not args.base or args.base == gitdiff.ZERO_SHA:
        # Initial push of a branch (no "before" commit): the baseline is imported as is; existing documents are
        # translated separately. Pull requests and later pushes always have a base.
        sys.stdout.write("PASS  english: no base commit (initial push), nothing to compare\n")
        return 0
    found = check(args.base, args.event)
    for f in found:
        sys.stdout.write(f.render() + "\n")
    sys.stdout.write(f"{'FAIL' if found else 'PASS'}  english: {len(found)} finding(s)\n")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
