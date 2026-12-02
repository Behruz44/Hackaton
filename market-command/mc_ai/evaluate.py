"""Statement parsing evaluation: AI extraction (with the rules that derive the F5 form) against the rule parser.

    python -m mc_ai.evaluate record     # real claude -p call per statement -> data/ai_eval/recorded (+ RUN_LOG.txt)
    python -m mc_ai.evaluate            # offline score from the records -> docs/ai/eval_v1.json

The labelled set (data/ai_eval/statements_v1.json) is committed before any run. Both parsers are scored on the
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
SET_PATH = ROOT / "data" / "ai_eval" / "statements_v1.json"
RECORDS = ROOT / "data" / "ai_eval" / "recorded"
OUT_PATH = ROOT / "docs" / "ai" / "eval_v1.json"
Json = dict[str, Any]


def load_set() -> Json:
    """Return the labelled set."""
    data: Json = json.loads(SET_PATH.read_text(encoding="utf-8"))
    return data


# ---------------------------------------------------------------- recording: live calls

def record(timeout_s: int = 300) -> int:
    """Call the CLI once per statement and write the records and the run log; return the number of failures."""
    ex = ClaudeCliExtractor(timeout_s=timeout_s)
    set_sha = sha256_text(SET_PATH.read_text(encoding="utf-8"))
    lines = [f"run_start_utc={datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ} set_sha256={set_sha}"]
    failed = 0
    for case in load_set()["cases"]:
        text = case["text"]
        try:
            _raw, info = ex.call(system_prompt("claims", None), answer_schema("claims"), text, task="claims")
        except ExtractorUnavailableError as exc:
            failed += 1
            lines.append(f"call id={case['id']} NOT_RECORDED code={exc.code}")
            continue
        name = write_record("claims", case["id"], text, None, info, directory=RECORDS)
        lines.append(f"call id={case['id']} task=claims model={info['model']} started_utc={info['started_utc']}"
                     f" elapsed_s={info['elapsed_s']} input_sha256={sha256_text(text)}"
                     f" prompt_sha256={prompt_sha256('claims', None)} answer_sha256={sha256_text(info['result_text'])}"
                     f" session_id={info['session_id']} cli_stdout_sha256={sha256_text(info['cli_stdout'])}"
                     f" record=data/ai_eval/recorded/{name}")
    lines.append(f"run_end_utc={datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ} calls={len(load_set()['cases'])} failed={failed}")
    (RECORDS / "RUN_LOG.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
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


def _predict(case: Json, parser: str, fields: list[str]) -> tuple[list[Json], Json]:
    if parser == "ai":
        p = st.extract_claims(case["text"], case["lang"], "recorded", extractor=RecordedExtractor(RECORDS))
    else:
        p = st.extract_claims(case["text"], case["lang"], "rules")
    claims = []
    for c in p["claims"]:
        geo = next((f["value"] for f in c["accepted"] if f["path"] == "geography"), None)
        claims.append({**_norm(c["market"]["form"], fields), "geography": geo})
    info = {"source": p["source"], "rejected": Counter(f["reason_code"] for c in p["claims"] for f in c["rejected"]),
            "rules_status": [c.get("rules_status") for c in p["claims"] if c.get("rules_status")]}
    return claims, info


def score() -> Json:
    """Score both parsers on the labelled set."""
    data = load_set()
    fields = list(data["fields"])
    out: Json = {"set": str(SET_PATH.relative_to(ROOT)).replace("\\", "/"),
                 "set_sha256": sha256_text(SET_PATH.read_text(encoding="utf-8")), "fields": fields, "parsers": {}}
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
            predicted, info = _predict(case, parser, fields)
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
    a = ap.parse_args(argv)
    if a.action == "record":
        return 1 if record() else 0
    result = score()
    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for parser, r in result["parsers"].items():
        sys.stdout.write(f"{parser}: {json.dumps(r['scores']['all']['total'])} claims {r['claims']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
