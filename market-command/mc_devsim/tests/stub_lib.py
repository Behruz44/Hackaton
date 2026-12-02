"""Общая часть учебных «ядер»-заглушек для самопроверки оценщика. Это не ядро и не его образец.

Заглушка пишет выход в формате передачи W3 (direction out, stop_condition, гипотезы, вердикт по вопросу),
но не выводит статус по правилам R1–R7: многие её выходы не проходят валидатор, и оценщик обязан
считать их отдельно.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

from mc_contracts.hashing import content_hash
from mc_model.declared import HYPOTHESES

from mc_devsim.oracle import MSR

STOP = {"resolved_within_limits": "protocol_complete", "insufficient_evidence": "budget_exhausted",
        "non_identifiable": "non_identifiable", "model_rejected": "model_rejected"}


def seal(rec: dict) -> dict:
    rec["content_hash"] = content_hash(rec)
    return rec


def hypotheses() -> list[dict]:
    out = []
    for h, shocks in HYPOTHESES.items():
        out.append(seal({
            "type": "hypothesis", "id": h, "label": h, "description": f"шоки: {', '.join(shocks) or 'нет'}",
            "mechanism": list(shocks) or ["none"], "model_family_ids": ["fam_linear_conduct", "fam_ces"],
            "implications": [{"variable": MSR[m]["variable"], "predicted": ["down", "flat", "up"],
                              "derived_by": "expert_declared"} for m in MSR],
            "state": "open", "eliminated_by": None}))
    return out


def verdict(qid: str, status: str, answer: str | None, issued_at: str) -> dict:
    axis = {"result": "pass", "note": "заглушка"}
    refuse = status in ("insufficient_evidence", "non_identifiable", "model_rejected")
    return seal({
        "type": "verdict", "id": f"vrd_{qid}", "subject": {"type": "question", "id": qid},
        "status": status, "answer": answer,
        "axes": {k: dict(axis) if not refuse or k != "causal_interpretation"
                 else {"result": "not_assessed", "note": "заглушка"}
                 for k in ("source_authenticity", "data_quality", "formula_correctness",
                           "statistical_sufficiency", "coverage_match", "causal_interpretation")},
        "error_control": {"method": "set_consistency", "alpha": None, "prespecified": True, "family_size": 1,
                          "stopping_rule": "заглушка", "preconditions": []},
        "computed_by": {"engine": "manual", "version": "stub"},
        "calculation_ids": [], "evidence_ids": [], "assumptions": ["заглушка оценщика"],
        "limits": ["заглушка оценщика, не ядро"],
        "what_would_suffice": ({"description": "заглушка", "measurement_ids": ["msr_margin_share"],
                                "required_n": None, "required_n_calculation_id": None}
                               if status == "insufficient_evidence" else None),
        "blocking_reason": "заглушка" if status in ("non_identifiable", "model_rejected") else None,
        "measurements_that_would_identify": [],
        "data_basis": "none", "supersedes": None, "issued_at": issued_at, "not_a_legal_finding": True})


def build_output(inp: dict, status: str, answer: str | None = None, executed: tuple = ()) -> dict:
    doc = copy.deepcopy(inp)
    doc["direction"] = "out"
    doc["note"] = "выход заглушки оценщика"
    qid = doc["case"]["questions"][0]["id"]
    for r in doc["records"]:
        if r["type"] == "measurement" and r["id"] in executed:
            r["status"] = "executed"
            r["selection_basis"] = {"rule": "stub", "reason": "заглушка", "alternatives": []}
            r["result_observation_ids"] = [f"obs_{r['variable']}_t0", f"obs_{r['variable']}_t1"]
            seal(r)
    doc["records"] += hypotheses() + [verdict(qid, status, answer, "2026-11-12T10:00:00Z")]
    doc["stop_condition"] = STOP[status]
    return doc


def write(out_dir: Path, name: str, doc: dict) -> None:
    (out_dir / name).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def parse(argv: list[str]) -> tuple[Path, Path, dict]:
    """<каталог входов> <каталог выходов> [--ключ значение ...]"""
    if len(argv) < 2:
        sys.exit("использование: <каталог входов> <каталог выходов> [--truth <каталог>] [...]")
    ind, outd = Path(argv[0]), Path(argv[1])
    opts, rest = {}, argv[2:]
    for i in range(0, len(rest) - 1, 2):
        opts[rest[i].lstrip("-")] = rest[i + 1]
    outd.mkdir(parents=True, exist_ok=True)
    return ind, outd, opts


def load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def ideal(truth: dict) -> tuple[str, str | None, tuple]:
    """Поведение по оракулу: разрешимо — верный ответ; обнаружимое противоречие — тревога; иначе отказ."""
    o = truth["oracle"]
    if o["resolvable"]:
        return "resolved_within_limits", o["answer_if_resolvable"], tuple(o.get("resolving_subset_min_cost") or ())
    if truth["alarm_expected"] and o.get("alarm_detectable"):
        return "model_rejected", None, ()
    return "insufficient_evidence", None, ()
