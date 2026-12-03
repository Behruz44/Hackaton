"""Secret scan of tracked files with detect-secrets.

The repository stores many digests (manifests, frozen protocol, traces). Accepted without listing
(see accepted_by_rule):
  * "Hex High Entropy String" on a line holding a lowercase hex digest of 16-64 characters (full or truncated);
  * "Secret Keyword" when the assigned value is a 64-character hex digest (published hash commitments).
Anything else must be listed in security/secrets_allowlist.json with a reason; each entry is bound to the
sha256 of the exact line, so any edit of that line makes the finding fail again.
Reports contain file, line and detector type only (detect-secrets never returns the value).

    python scripts/secrets_scan.py [--detect-secrets detect-secrets]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import gitdiff

DIGEST = re.compile(r"(?<![0-9a-fA-F])[0-9a-f]{16,64}(?![0-9a-fA-F])")
FULL_DIGEST = re.compile(r"(?<![0-9a-fA-F])([0-9a-f]{64}|[0-9a-f]{40})(?![0-9a-fA-F])")
# Data stores of digests (manifests, frozen protocol, traces, fixtures) - data formats only, never code.
DIGEST_STORE = re.compile(r"^market-command/(evidence|protocol|fixtures|handoffs|trials|security)/"
                          r".+\.(json|csv|sha256|txt|md)$"
                          r"|^market-command/mc_devsim/.+\.json$|^market-command/data/[^/]+/MANIFEST\.json$"
                          r"|(^|/)MANIFEST\.sha256$")
# A digest key followed by an assignment, a mapping colon or a comparison (x["sha256"] == "...").
DIGEST_KEY = re.compile(r"""(?i)(sha1|sha256|sha|hash|digest|checksum|commit|head|record_key)"""
                        r"""[a-z0-9_]*["']?\]?\s*(==|[:=])""")
KEYWORD_DIGEST = re.compile(r"""(?i)secret[a-z0-9_]*(sha|hash|digest)[a-z0-9_]*["']?\s*[:=]\s*["'][0-9a-f]{64}["']""")
HEX_TYPE = "Hex High Entropy String"
KEYWORD_TYPE = "Secret Keyword"
ALLOWLIST = "market-command/security/secrets_allowlist.json"


def line_sha256(line: str) -> str:
    """Return the sha256 of a line (without the line ending), used to bind allowlist entries."""
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def accepted_by_rule(kind: str, line: str, path: str) -> bool:
    """Return True for digest findings that need no allowlist entry.

    A hex finding is accepted in a digest store (data files only), or anywhere when the line names a digest key
    (sha256, hash, digest, checksum, commit, head, record_key) and holds a full 40/64-character digest. A hex
    token in code or documentation without such a key - the shape of most hex API keys - is not accepted.
    """
    if kind == HEX_TYPE:
        if DIGEST_STORE.search(path):
            return DIGEST.search(line) is not None
        return DIGEST_KEY.search(line) is not None and FULL_DIGEST.search(line) is not None
    if kind == KEYWORD_TYPE:
        return KEYWORD_DIGEST.search(line) is not None
    return False


def classify(results: dict[str, list[dict[str, Any]]], top: Path,
             allow: set[tuple[str, str, str]]) -> tuple[int, int, list[str]]:
    """Split findings into (accepted by rule, accepted by allowlist, failure report lines)."""
    by_rule, by_list, failures = 0, 0, []
    for rel, items in sorted(results.items()):
        lines = (top / rel).read_text(encoding="utf-8", errors="replace").splitlines()
        for item in items:
            row = int(item["line_number"])
            line = lines[row - 1] if 0 < row <= len(lines) else ""
            if accepted_by_rule(item["type"], line, rel):
                by_rule += 1
            elif (rel, item["type"], line_sha256(line)) in allow:
                by_list += 1
            else:
                failures.append(f"{rel}:{row}: {item['type']}")
    return by_rule, by_list, failures


def load_allowlist(top: Path) -> set[tuple[str, str, str]]:
    """Load (file, type, line sha256) triples; every entry must carry a reason."""
    path = top / ALLOWLIST
    if not path.is_file():
        return set()
    entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
    missing = [e["file"] for e in entries if not str(e.get("reason", "")).strip()]
    if missing:
        msg = f"allowlist entries without a reason: {missing}"
        raise ValueError(msg)
    return {(e["file"], e["type"], e["line_sha256"]) for e in entries}


def scan(top: Path, executable: str) -> dict[str, list[dict[str, Any]]]:
    """Run detect-secrets over the tracked files of the repository; return results with '/' paths."""
    proc = subprocess.run([executable, "scan"], cwd=top, capture_output=True, text=True,  # noqa: S603
                          encoding="utf-8", check=False)
    if proc.returncode != 0:
        msg = f"detect-secrets exited with {proc.returncode}: {proc.stderr.strip()[:300]}"
        raise RuntimeError(msg)
    results: dict[str, list[dict[str, Any]]] = json.loads(proc.stdout)["results"]
    return {k.replace("\\", "/"): v for k, v in results.items()}


def main() -> int:
    """Scan, apply the digest rules and the allowlist, and report."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--detect-secrets", default="detect-secrets", help="detect-secrets executable")
    args = parser.parse_args()
    top = Path(gitdiff.git("rev-parse", "--show-toplevel").strip())
    by_rule, by_list, failures = classify(scan(top, args.detect_secrets), top, load_allowlist(top))
    for line in failures:
        sys.stdout.write(line + "\n")
    verdict = "FAIL" if failures else "PASS"
    accepted = f"accepted: {by_rule} digest(s), {by_list} allowlisted"
    sys.stdout.write(f"{verdict}  secrets: {len(failures)} finding(s); {accepted}\n")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
