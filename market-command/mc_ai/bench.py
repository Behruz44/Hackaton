"""Live mode measurement: python -m mc_ai.bench [--rounds 3] [--probe-timeout 3] --out PATH.

Real `claude -p` calls (ClaudeCliExtractor) on every demo document and statement, `--rounds` times, one call at a
time. Records nothing in data/ai_recorded. Writes a JSON report: per call the wall time (process start to exit) and
the CLI's own duration_ms, and min / median / max over all calls, documents and statements.

Timeout probe: one call with `--probe-timeout` seconds on the longest demo document. Expected: ExtractorUnavailableError
with code `timeout` after about that many seconds, the CLI process is killed (the number of running `claude`
processes is the same before and after), and auto mode (FallbackExtractor) returns the recorded answer with
`fallback.code = timeout`. Results are summarized in docs/ai/LIVE_MODE.md.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import demo
from .extractor import (
    ClaudeCliExtractor,
    ExtractorUnavailableError,
    FallbackExtractor,
    answer_schema,
    system_prompt,
)
from .record import _cli_version


def _utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    return {"n": len(values), "min": round(min(values), 3), "median": round(statistics.median(values), 3),
            "max": round(max(values), 3)}


def _claude_processes() -> int | None:
    """Number of running claude processes (Windows tasklist); None if it cannot be counted."""
    try:
        cp = subprocess.run(["tasklist",  # noqa: S607 - Windows system tool, fixed arguments
                             "/FI", "IMAGENAME eq claude.exe", "/FO", "CSV", "/NH"],
                            capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return sum(1 for line in cp.stdout.splitlines() if line.lower().startswith('"claude.exe"'))


def _jobs() -> list[tuple[str, str, str, dict[str, Any] | None]]:
    jobs: list[tuple[str, str, str, dict[str, Any] | None]] = [
        ("document", m["doc_id"], t, m) for m, t in demo.documents()]
    return jobs + [("claims", m["statement_id"], t, None) for m, t in demo.statements()]


def run_rounds(rounds: int, timeout_s: int) -> list[dict[str, Any]]:
    """Make the measured calls: every demo document and statement, `rounds` times."""
    ex = ClaudeCliExtractor(timeout_s=timeout_s)
    calls = []
    for r in range(1, rounds + 1):
        for task, ident, text, meta in _jobs():
            row = {"round": r, "id": ident, "task": task, "chars": len(text), "started_utc": _utc()}
            t0 = time.monotonic()
            try:
                _raw, info = ex.call(system_prompt(task, meta), answer_schema(task), text, task=task)
                row.update(ok=True, elapsed_s=info["elapsed_s"], cli_duration_ms=info["cli_duration_ms"],
                           model=info["model"])
            except ExtractorUnavailableError as exc:
                row.update(ok=False, code=exc.code, elapsed_s=round(time.monotonic() - t0, 3))
            calls.append(row)
    return calls


def timeout_probe(probe_s: int) -> dict[str, Any]:
    """Call live and auto mode on the longest demo document with a short timeout."""
    meta, text = max(demo.documents(), key=lambda mt: len(mt[1]))
    before = _claude_processes()
    t0 = time.monotonic()
    try:
        ClaudeCliExtractor(timeout_s=probe_s).extract_document(text, meta)
        live: dict[str, Any] = {"raised": None}
    except ExtractorUnavailableError as exc:
        live = {"raised": exc.code, "message_ru": exc.message_ru}
    live["elapsed_s"] = round(time.monotonic() - t0, 3)
    time.sleep(2)
    after = _claude_processes()
    t1 = time.monotonic()
    out = FallbackExtractor(live=ClaudeCliExtractor(timeout_s=probe_s)).extract_document(text, meta)
    auto = {"fallback": out.get("fallback"), "source": out["source"], "accepted": len(out["accepted"]),
            "elapsed_s": round(time.monotonic() - t1, 3)}
    time.sleep(2)
    return {"doc_id": meta["doc_id"], "chars": len(text), "timeout_s": probe_s, "live": live, "auto": auto,
            "claude_processes_before": before, "claude_processes_after": after,
            "claude_processes_after_auto": _claude_processes()}


def main(argv: list[str] | None = None) -> int:
    """Run the measurement and write the JSON report."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=300, help="timeout of the measured calls, s")
    ap.add_argument("--probe-timeout", type=int, default=3, help="timeout of the probe call, s")
    ap.add_argument("--out", required=True, help="path of the JSON report")
    a = ap.parse_args(argv)
    started = _utc()
    calls = run_rounds(a.rounds, a.timeout)
    ok = [c for c in calls if c["ok"]]
    report = {
        "format": "mc_ai.bench/1", "started_utc": started, "finished_utc": None, "cli": _cli_version(
            ClaudeCliExtractor().exe), "rounds": a.rounds, "timeout_s": a.timeout,
        "calls": len(calls), "failed": len(calls) - len(ok),
        "wall_s": {"all": _stats([c["elapsed_s"] for c in ok]),
                   "documents": _stats([c["elapsed_s"] for c in ok if c["task"] == "document"]),
                   "statements": _stats([c["elapsed_s"] for c in ok if c["task"] == "claims"])},
        "cli_duration_s": _stats([c["cli_duration_ms"] / 1000 for c in ok if c.get("cli_duration_ms")]),
        "per_id": {i: _stats([c["elapsed_s"] for c in ok if c["id"] == i]) for i in dict.fromkeys(
            c["id"] for c in calls)},
        "timeout_probe": timeout_probe(a.probe_timeout),
        "call_rows": calls,
    }
    report["finished_utc"] = _utc()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
