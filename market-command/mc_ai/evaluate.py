"""Statement parsing evaluation: AI extraction (with the rules that derive the F5 form) against the rule parser.

    python -m mc_ai.evaluate record --run run2   # real claude -p call per statement of the run's set (+ RUN_LOG.txt)
    python -m mc_ai.evaluate score --run run2    # offline score from the run's records -> the run's result file

Runs (RUNS): run1 - set v1, prompt mc_ai-claims/3 and the validator before the fixes (frozen: its records are keyed
by that prompt version and its result docs/ai/eval_v1.json is not recomputed); run2 - set v2, written before the
fixes, after them; run3 - set v1 again after the fixes (v1 was seen while fixing: for comparison only).
Each labelled set is committed before any run on it. Both parsers are scored on the
same fields of the F5 form of mc_mvp.claims_live. A predicted claim is paired with the expected claim it agrees with
on the most fields (each claim used once). Per field: a predicted value equal to the expected one is a true
positive; a predicted value that differs, or is given where the label is null, is a false positive; an expected
value not predicted correctly is a false negative. An absent qualifier counts as "about" on both sides (the
default of the F5 form). This is an engineering check on a small fictional set, not an estimate for other texts.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import prompt
from . import statement as st
from .extractor import (
    ClaudeCliExtractor,
    ExtractorUnavailableError,
    RecordedExtractor,
    answer_schema,
    prompt_sha256,
    sha256_text,
    system_prompt,
)
from .record import write_record

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "data" / "ai_eval"
Json = dict[str, Any]


class Run:
    """One evaluation run: labelled set, directory of its records, result file."""

    def __init__(self, name: str, set_name: str, records: str, out: str, *, frozen: bool = False) -> None:
        """Paths are relative to the project root."""
        self.name, self.frozen = name, frozen
        self.set_path = EVAL_DIR / set_name
        self.records = ROOT / records
        self.out = ROOT / out


RUNS = {r.name: r for r in (
    Run("run1", "statements_v1.json", "data/ai_eval/recorded", "docs/ai/eval_v1.json", frozen=True),
    Run("run2", "statements_v2.json", "data/ai_eval/run2_v2", "docs/ai/eval_run2_v2.json"),
    Run("run3", "statements_v1.json", "data/ai_eval/run3_v1", "docs/ai/eval_run3_v1.json"),
)}


def load_set(run: Run) -> Json:
    """Return the labelled set of the run."""
    data: Json = json.loads(run.set_path.read_text(encoding="utf-8"))
    return data


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


# ---------------------------------------------------------------- recording: live calls

def record(run: Run, timeout_s: int = 300) -> int:
    """Call the CLI once per statement and write the records and the run log; return the number of failures."""
    if run.frozen or (run.records / "RUN_LOG.txt").exists():
        msg = f"{run.name}: already recorded; a new run needs a new name"
        raise SystemExit(msg)
    ex = ClaudeCliExtractor(timeout_s=timeout_s)
    set_sha = sha256_text(run.set_path.read_text(encoding="utf-8"))
    lines = [(f"run_start_utc={datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ} run={run.name} set={_rel(run.set_path)}"
              f" set_sha256={set_sha} prompt_version={prompt.CLAIMS_PROMPT_VERSION}")]
    failed = 0
    cases = load_set(run)["cases"]
    for case in cases:
        text = case["text"]
        try:
            _raw, info = ex.call(system_prompt("claims", None), answer_schema("claims"), text, task="claims")
        except ExtractorUnavailableError as exc:
            failed += 1
            lines.append(f"call id={case['id']} NOT_RECORDED code={exc.code}")
            continue
        name = write_record("claims", case["id"], text, None, info, directory=run.records)
        lines.append(f"call id={case['id']} task=claims model={info['model']} started_utc={info['started_utc']}"
                     f" elapsed_s={info['elapsed_s']} input_sha256={sha256_text(text)}"
                     f" prompt_sha256={prompt_sha256('claims', None)} answer_sha256={sha256_text(info['result_text'])}"
                     f" session_id={info['session_id']} cli_stdout_sha256={sha256_text(info['cli_stdout'])}"
                     f" record={_rel(run.records)}/{name}")
    lines.append(f"run_end_utc={datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ} calls={len(cases)} failed={failed}")
    run.records.mkdir(parents=True, exist_ok=True)
    (run.records / "RUN_LOG.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return failed


# ---------------------------------------------------------------- scoring: offline

def _norm(form: Json, fields: list[str]) -> Json:
    out = {k: form.get(k) for k in fields}
    if out.get("qualifier") is None:
        out["qualifier"] = "about"
    magnitude = out.get("magnitude")
    if isinstance(magnitude, (int, float)):
        out["magnitude"] = round(float(magnitude), 6)
    return out


def _agree(a: Json, b: Json, fields: list[str]) -> int:
    return sum(1 for k in fields if a.get(k) is not None and a.get(k) == b.get(k))


def _pair(expected: list[Json], predicted: list[Json], fields: list[str]) -> list[tuple[Json | None, Json | None]]:
    """Greedy pairing by the number of agreeing fields; unpaired claims are paired with None."""
    pairs: list[tuple[Json | None, Json | None]] = []
    left = list(range(len(predicted)))
    for e in expected:
        best = max(left, key=lambda i: _agree(e, predicted[i], fields), default=None)
        if best is not None and _agree(e, predicted[best], fields) > 0:
            pairs.append((e, predicted[best]))
            left.remove(best)
        else:
            pairs.append((e, None))
    pairs += [(None, predicted[i]) for i in left]
    return pairs


def _count(pairs: list[tuple[Json | None, Json | None]], fields: list[str], tally: dict[str, Counter[str]]) -> None:
    for e, p in pairs:
        for k in fields:
            ev, pv = (e or {}).get(k), (p or {}).get(k)
            if pv is not None and pv == ev:
                tally[k]["tp"] += 1
            else:
                if pv is not None:
                    tally[k]["fp"] += 1
                if ev is not None:
                    tally[k]["fn"] += 1


def _rates(c: Counter[str]) -> Json:
    tp, fp, fn = c["tp"], c["fp"], c["fn"]
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "recall": round(tp / (tp + fn), 3) if tp + fn else None}


def _predict(case: Json, parser: str, fields: list[str], records: Path) -> tuple[list[Json], Json]:
    if parser == "ai":
        p = st.extract_claims(case["text"], case["lang"], "recorded", extractor=RecordedExtractor(records))
    else:
        p = st.extract_claims(case["text"], case["lang"], "rules")
    claims = []
    for c in p["claims"]:
        geo = next((f["value"] for f in c["accepted"] if f["path"] == "geography"), None)
        claims.append({**_norm(c["market"]["form"], fields), "geography": geo})
    info = {"source": p["source"], "rejected": Counter(f["reason_code"] for c in p["claims"] for f in c["rejected"]),
            "rules_status": [c.get("rules_status") for c in p["claims"] if c.get("rules_status")]}
    return claims, info


def score(run: Run) -> Json:
    """Score both parsers on the run's labelled set (the AI from the run's records)."""
    if run.frozen:
        msg = f"{run.name} is frozen: its result {_rel(run.out)} was computed with the prompt and validator of then"
        raise SystemExit(msg)
    data = load_set(run)
    fields = list(data["fields"])
    out: Json = {"run": run.name, "set": _rel(run.set_path), "records": _rel(run.records),
                 "set_sha256": sha256_text(run.set_path.read_text(encoding="utf-8")),
                 "prompt_version": prompt.CLAIMS_PROMPT_VERSION, "fields": fields, "parsers": {}}
    for parser in ("ai", "rules"):
        tally: dict[str, dict[str, Counter[str]]] = {}
        claims_n: Counter[str] = Counter()
        rejected: Counter[str] = Counter()
        statuses: Counter[str] = Counter()
        sources: Counter[str] = Counter()
        geo: Counter[str] = Counter()
        rows = []
        for case in data["cases"]:
            expected = [_norm(e, fields) | {"geography": e["geography"]} for e in case["claims"]]
            predicted, info = _predict(case, parser, fields, run.records)
            pairs = _pair(expected, predicted, fields)
            for scope in ("all", case["lang"]):
                _count(pairs, fields, tally.setdefault(scope, {k: Counter() for k in fields}))
            claims_n.update(expected=len(expected), predicted=len(predicted),
                            paired=sum(1 for e, p in pairs if e is not None and p is not None))
            rejected.update(info["rejected"])
            statuses.update(info["rules_status"])
            sources[info["source"]] += 1
            for e, p in pairs:
                if e is not None and e["geography"] is not None:
                    geo["named"] += 1
                    geo["found"] += bool(p and p["geography"] and e["geography"] in p["geography"])
            wrong = [{"expected": e, "predicted": p} for e, p in pairs
                     if e is None or p is None or any(e.get(k) != p.get(k) for k in fields)]
            rows.append({"id": case["id"], "lang": case["lang"], "exact": not wrong, "differences": wrong})
        per_scope = {}
        for scope, t in tally.items():
            total: Counter[str] = Counter()
            for c in t.values():
                total.update(c)
            per_scope[scope] = {"fields": {k: _rates(c) for k, c in t.items()}, "total": _rates(total)}
        out["parsers"][parser] = {
            "sources": dict(sources), "claims": dict(claims_n), "scores": per_scope,
            "exact_statements": sum(r["exact"] for r in rows), "statements": len(rows),
            "validator_rejections": dict(rejected), "rules_status": dict(statuses),
            "geography": dict(geo), "cases": rows}
    return out


def main(argv: list[str] | None = None) -> int:
    """Record (live) or score (offline)."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", nargs="?", default="score", choices=("score", "record"))
    ap.add_argument("--run", default="run2", choices=sorted(RUNS))
    a = ap.parse_args(argv)
    run = RUNS[a.run]
    if a.action == "record":
        return 1 if record(run) else 0
    result = score(run)
    run.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for parser, r in result["parsers"].items():
        sys.stdout.write(f"{parser}: {json.dumps(r['scores']['all']['total'])} claims {r['claims']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
