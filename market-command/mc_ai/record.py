"""Record real model answers for the demo documents.

    python -m mc_ai.record [--only A-D2,...] [--model ...] [--log PATH]

Every call is a real `claude -p` (ClaudeCliExtractor). data/ai_recorded/<key>.json receives only what the model
returned (model_result_text, verbatim) plus call details: model, UTC time, prompt version and sha256, input
sha256, command, and the CLI JSON answer verbatim (`cli_stdout`: session_id, usage, duration). Hand-written
records are forbidden; on a CLI error no record is written.

--log PATH writes a run log (proof of provenance): run start and end in UTC, CLI version, number of calls,
and per call the id, task, model, call time, input sha256, prompt sha256, sha256 of the verbatim model answer
and the record file. The same answer sha256 can be recomputed from `model_result_text` of each record.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import demo, prompt
from .extractor import (
    RECORDED_DIR,
    ClaudeCliExtractor,
    ExtractorUnavailableError,
    answer_schema,
    prompt_sha256,
    record_key,
    sha256_text,
    system_prompt,
)


def write_record(task: str, ident: str, text: str, meta: dict[str, Any] | None, info: dict[str, Any],  # noqa: PLR0913
                 *, directory: Path = RECORDED_DIR) -> str:
    """Write one record of a real call into the directory; return the file name."""
    key = record_key(task, text, meta)
    rec = {
        "record_format": "mc_ai.recorded/1",
        "record_key": key,
        "task": task,
        "id": ident,
        "meta": meta,
        "input_sha256": sha256_text(text),
        "prompt_version": prompt.version(task),
        "prompt_sha256": prompt_sha256(task, meta),
        "model": info["model"],
        "requested_model": info["requested_model"],
        "recorded_utc": info["started_utc"],
        "elapsed_s": info["elapsed_s"],
        "cli_duration_ms": info["cli_duration_ms"],
        "command": info["command"],
        "model_result_text": info["result_text"],
        # the CLI JSON answer verbatim (session_id, model usage, duration, cost): proof of a real call
        "cli_session_id": info["session_id"],
        "cli_stdout_sha256": sha256_text(info["cli_stdout"]),
        "cli_stdout": info["cli_stdout"],
    }
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{key}.json"
    path.write_bytes((json.dumps(rec, ensure_ascii=False, indent=1, default=str) + "\n").encode("utf-8"))
    return path.name


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cli_version(exe: str | None) -> str:
    if not exe:
        return "not found"
    try:
        cp = subprocess.run([exe, "--version"]  # noqa: S603 - the CLI found in PATH, fixed argument
                            , capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"unknown ({type(exc).__name__})"
    return (cp.stdout or cp.stderr).strip() or "unknown"


def main(argv: list[str] | None = None) -> int:
    """Record real model answers for the demo documents and statements."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", default="", help="comma-separated doc_id or statement_id values")
    ap.add_argument("--model", default=None)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--log", default=None, help="path of the run log to write")
    a = ap.parse_args(argv)
    lines: list[str] = []

    def out(line: str) -> None:
        lines.append(line)

    only = {x for x in a.only.split(",") if x}
    ex = ClaudeCliExtractor(model=a.model, timeout_s=a.timeout)
    jobs: list[tuple[str, str, str, dict[str, Any] | None]] = [
        ("document", m["doc_id"], t, m) for m, t in demo.documents()]
    jobs += [("claims", m["statement_id"], t, None) for m, t in demo.statements()]
    out(f"run_start_utc={_utc_now()} prompt_versions={prompt.PROMPT_VERSION},{prompt.CLAIMS_PROMPT_VERSION}"
        f" cli={_cli_version(ex.exe)}"
        f" requested_model={a.model}")
    failed = calls = 0
    for task, ident, text, meta in jobs:
        if only and ident not in only:
            continue
        calls += 1
        try:
            _raw, info = ex.call(system_prompt(task, meta), answer_schema(task), text, task=task)
        except ExtractorUnavailableError as exc:
            failed += 1
            out(f"call id={ident} task={task} NOT_RECORDED code={exc.code} input_sha256={sha256_text(text)}")
            continue
        name = write_record(task, ident, text, meta, info)
        out(f"call id={ident} task={task} model={info['model']} started_utc={info['started_utc']}"
            f" elapsed_s={info['elapsed_s']} input_sha256={sha256_text(text)}"
            f" prompt_sha256={prompt_sha256(task, meta)} answer_sha256={sha256_text(info['result_text'])}"
            f" session_id={info['session_id']} cli_stdout_sha256={sha256_text(info['cli_stdout'])}"
            f" record=data/ai_recorded/{name}")
    out(f"run_end_utc={_utc_now()} calls={calls} recorded={calls - failed} failed={failed}")
    if a.log:
        log = Path(a.log)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
