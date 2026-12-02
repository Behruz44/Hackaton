"""Publication guard for the repository tree (and, with --base, the commit messages of base..HEAD).

Rules (reports never contain the matched values, only rule, file and count):
  G1 forbidden directories: no tracked path contains a 'lab', 'board' or 'private' component;
  G2 data/raw: only README.md, *.LICENSE.txt and */manifest.json are tracked (no raw source files);
  G3 hashed term list: closed-project names (protocol/isolation_denylist.json) is the only hashed list kept
     here; real organization names and data-source contacts are never stored in the
     repository, not even as hashes - they are checked before every push by external salted lists (lab tool);
     security/guard_contacts.json stays empty by design;
  G4 contacts by pattern: e-mail addresses and phone numbers, except reserved test domains and all-zero numbers;
  G5 machine traces: user home paths and machine host names.

    python scripts/guard.py [--base <sha>]          # exit code 1 on any finding
    python scripts/guard.py hash-terms < terms.txt  # print hash entries for new terms (values are not printed)
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import operator
import re
import sys
from itertools import accumulate
from pathlib import Path
from typing import TypedDict

import gitdiff

FORBIDDEN_DIRS = {"lab", "board", "private"}
RAW_ALLOWED = re.compile(r"(^|/)data/raw/([^/]+\.LICENSE\.txt|README\.md|[^/]+/manifest\.json)$")
RAW_DIR = re.compile(r"(^|/)data/raw/")
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
EMAIL_OK = re.compile(rb"(?i)(\.test|\.example|\.invalid|\.localhost|@example\.(com|org|net)|@localhost"
                      rb"|@users\.noreply\.github\.com|noreply@[a-z0-9.-]+)$")
PHONE = re.compile(rb"(?<![\d.])(?:\+7|\+996|\+998|\+992|\+374|\+375)"
                   rb"[\s(-]*\d{2,4}[\s)-]*\d{2,3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)")
USER_PATH = re.compile(rb"(/home/[a-z][a-z0-9_.-]*/|/Users/[A-Za-z][A-Za-z0-9_.-]*/"
                       rb"|[A-Za-z]:[\\/]{1,2}Users[\\/]{1,2}[^\\/\s\"']+)")
HOST = re.compile(rb"(?i)\b(LAPTOP|DESKTOP)-[A-Z0-9]{6,}\b")
SKIP_CONTENT = (".whl",)
LISTS = {
    "closed project": "protocol/isolation_denylist.json",
    "data-source contact": "security/guard_contacts.json",
}
CHUNK = 1 << 20


class Entry(TypedDict):
    """A hashed term: normalized length, byte sum and sha256."""

    length: int
    sum: int
    sha256: str


def normalize(data: bytes) -> bytes:
    """Normalize bytes the same way as scripts/check_isolation.py (lower case ASCII, '_' -> '-')."""
    return data.lower().replace(b"_", b"-")


def entry_for(term: str) -> Entry:
    """Return the hash entry for a term."""
    t = normalize(term.encode("utf-8"))
    return {"length": len(t), "sum": sum(t), "sha256": hashlib.sha256(t).hexdigest()}


def count_terms(data: bytes, entries: list[Entry]) -> int:
    """Count occurrences of hashed terms in data (rolling byte sums, sha256 confirmation, 1 MiB chunks)."""
    if not entries or not data:
        return 0
    text = normalize(data)
    by_len: dict[int, list[Entry]] = collections.defaultdict(list)
    for e in entries:
        by_len[e["length"]].append(e)
    longest = max(by_len)
    hits = 0
    for start in range(0, len(text), CHUNK):
        chunk = text[start:start + CHUNK + longest - 1]
        pre = list(accumulate(chunk, initial=0))
        for size, group in by_len.items():
            if len(chunk) < size:
                continue
            sums = list(map(operator.sub, pre[size:], pre))
            for e in group:
                i = 0
                while True:
                    try:
                        i = sums.index(e["sum"], i)
                    except ValueError:
                        break
                    if i < CHUNK and hashlib.sha256(chunk[i:i + size]).hexdigest() == e["sha256"]:
                        hits += 1
                    i += 1
    return hits


def load_lists(project: Path) -> dict[str, list[Entry]]:
    """Load every hashed term list that exists."""
    lists: dict[str, list[Entry]] = {}
    for label, rel in LISTS.items():
        path = project / rel
        lists[label] = json.loads(path.read_text(encoding="utf-8"))["entries"] if path.is_file() else []
    return lists


def is_test_phone(match: bytes) -> bool:
    """Return True for placeholder numbers whose subscriber part is all zeros."""
    digits = re.sub(rb"\D", b"", match)
    return digits[-7:] == b"0000000"


def scan_bytes(data: bytes, lists: dict[str, list[Entry]], *, text: bool) -> collections.Counter[str]:
    """Return rule -> count for one blob of data."""
    found: collections.Counter[str] = collections.Counter()
    for label, entries in lists.items():
        if n := count_terms(data, entries):
            found[f"G3 {label}"] += n
    found["G5 user path"] += len(USER_PATH.findall(data))
    found["G5 host name"] += len(HOST.findall(data))
    if text:
        found["G4 e-mail"] += sum(1 for m in EMAIL.findall(data) if not EMAIL_OK.search(m))
        found["G4 phone"] += sum(1 for m in PHONE.findall(data) if not is_test_phone(m))
    return +found


def scan_paths(paths: list[str]) -> list[tuple[str, str]]:
    """Return (rule, path) for G1 and G2."""
    found = []
    for p in paths:
        if FORBIDDEN_DIRS & {part.lower() for part in Path(p).parts[:-1]}:
            found.append(("G1 forbidden directory", p))
        if RAW_DIR.search(p) and not RAW_ALLOWED.search(p):
            found.append(("G2 raw data file", p))
    return found


def run(base: str | None) -> list[tuple[str, str, int]]:
    """Scan the tracked tree (and commit messages when base is given); return (rule, where, count)."""
    project = gitdiff.PROJECT
    top = Path(gitdiff.git("rev-parse", "--show-toplevel").strip())
    paths = gitdiff.git("-C", str(top), "ls-files", "-z").split("\0")
    paths = [p for p in paths if p]
    lists = load_lists(project)
    results: list[tuple[str, str, int]] = [(rule, p, 1) for rule, p in scan_paths(paths)]
    for p in paths:
        if p.endswith(SKIP_CONTENT) or not (top / p).is_file():
            continue
        data = (top / p).read_bytes()
        results.extend((rule, p, n) for rule, n in scan_bytes(data, lists, text=b"\x00" not in data[:8192]).items())
    if base:
        for sha, message in gitdiff.commit_messages(base):
            found = scan_bytes(message.encode("utf-8"), lists, text=True)
            results.extend((rule, f"commit {sha}", n) for rule, n in found.items())
    return results


def hash_terms() -> int:
    """Read terms from stdin (one per line) and print hash entries; the terms themselves are not printed."""
    terms = [line.strip() for line in sys.stdin.read().splitlines() if line.strip()]
    json.dump({"entries": [entry_for(t) for t in terms]}, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


def main() -> int:
    """Run the guard or the hash-terms helper."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="scan", choices=["scan", "hash-terms"])
    parser.add_argument("--base", default="", help="also scan commit messages of base..HEAD")
    args = parser.parse_args()
    if args.command == "hash-terms":
        return hash_terms()
    base = None if not args.base or args.base == gitdiff.ZERO_SHA else args.base
    results = run(base)
    lists = load_lists(gitdiff.PROJECT)
    for label, entries in lists.items():
        sys.stdout.write(f"list {label}: {len(entries)} hashed term(s)\n")
    for rule, where, n in sorted(results):
        sys.stdout.write(f"{rule}: {where} ({n})\n")
    sys.stdout.write(f"{'FAIL' if results else 'PASS'}  guard: {len(results)} finding(s)\n")
    return 1 if results else 0


if __name__ == "__main__":
    raise SystemExit(main())
