"""Регрессия оценщика на открытом наборе: тот же набор и те же выходы ядра, новый оценщик против прежнего отчёта.

    python -m mc_devsim.regress --report <полный отчёт mc_devsim.evaluate> \\
        --previous evidence/w2/open_large_core_0_4_0.json [--runner-log <журнал mc_devsim.runner>] \\
        --label "<подпись>" --out evidence/w2/open_large_protocol_1_0_0.json

Пишет агрегаты (report, report_strict, направление ответов), хеши набора и выходов ядра и сравнение с прежним
отчётом по полям, определение которых не менялось: совпадение ожидается всюду, кроме границы при знаменателе 0
(протокол 1.0.0: None → 1). Новые поля перечисляются. Построчный список сценариев в файл не пишется.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .run_open import direction

# поля сводки, определение которых в eval-1.0.0 не менялось (сравниваются целиком, кроме upper_95 при n = 0)
UNCHANGED = ("scenarios", "counts", "invalid_output", "oracle_resolvable", "coverage", "wrong_among_determinate",
             "wrong_among_all", "correct_determinate_among_resolvable", "unnecessary_refusal_among_resolvable",
             "missed_alarm_among_determinate_alarm_strata", "false_alarm_among_in_family", "core_failure_among_all",
             "refusals", "oracle_attainable", "refusal_explanation", "implications_vs_oracle", "joint_vs_oracle",
             "mean_executed_cost", "baseline_cheapest_first_mean_cost")


def _diff(a, b, path, out, zero_rule):
    if isinstance(a, dict) and isinstance(b, dict):
        if zero_rule and a.get("denominator") == 0 and b.get("denominator") == 0 and "upper_95" in a:
            a = {k: v for k, v in a.items() if k not in ("upper_95", "note")}
            b = {k: v for k, v in b.items() if k not in ("upper_95", "note")}
            zero_rule["count"] += 1
        for k in sorted(set(a) | set(b)):
            _diff(a.get(k, "<нет>"), b.get(k, "<нет>"), f"{path}.{k}", out, zero_rule)
    elif a != b:
        out.append({"field": path, "previous": a, "new": b})


def compare(prev: dict, new: dict) -> dict:
    res = {}
    for rep in ("report", "report_strict"):
        diffs, zero = [], {"count": 0}
        common = sorted(set(prev[rep]) & set(new[rep]))
        for sl in common:
            for f in UNCHANGED:
                if f in prev[rep][sl] or f in new[rep][sl]:
                    _diff(prev[rep][sl].get(f, "<нет>"), new[rep][sl].get(f, "<нет>"), f"{sl}.{f}", diffs, zero)
        res[rep] = {"slices_compared": len(common), "slices_only_previous": sorted(set(prev[rep]) - set(new[rep])),
                    "slices_only_new": sorted(set(new[rep]) - set(prev[rep])),
                    "differences": diffs, "zero_denominator_bounds_now_1": zero["count"]}
    new_fields = sorted(set(new["report_strict"]["overall"]) - set(prev["report_strict"]["overall"]))
    res["new_fields"] = new_fields
    res["unchanged_fields"] = list(UNCHANGED)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", required=True)
    ap.add_argument("--previous", required=True)
    ap.add_argument("--runner-log")
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    rp, pp = Path(a.report), Path(a.previous)
    new, prev = json.loads(rp.read_text(encoding="utf-8")), json.loads(pp.read_text(encoding="utf-8"))
    rows = new["scenarios"]
    groups = {"overall": rows}
    for r in rows:
        groups.setdefault(f"stratum={r['stratum']}|sub={r['substratum']}", []).append(r)
    prev_out = prev.get("run", {}).get("core_outputs_sha256")
    doc = {
        "label": a.label,
        "evaluator": new.get("evaluator"), "evaluator_version": new.get("evaluator_version"), "protocol": new.get("protocol"),
        "design_version": new.get("design_version"),
        "run": {"scenarios": new.get("scenario_count"), "inputs_sha256": new.get("inputs_sha256"),
                "truth_sha256": new.get("truth_sha256"), "core_outputs_sha256": new.get("outputs_sha256"),
                "previous_core_outputs_sha256": prev_out,
                "core_outputs_equal_previous": new.get("outputs_sha256") == prev_out,
                "inputs_equal_previous": new.get("inputs_sha256") == prev.get("run", {}).get("inputs_sha256"),
                "truth_equal_previous": new.get("truth_sha256") == prev.get("run", {}).get("truth_sha256")},
        "previous": {"file": pp.as_posix(), "sha256": hashlib.sha256(pp.read_bytes()).hexdigest()},
        "full_report_sha256": hashlib.sha256(rp.read_bytes()).hexdigest(),
        "alpha": new.get("alpha"), "bound": new.get("bound"), "note": new.get("note"),
        "regression": compare(prev, new),
        "report": new["report"], "report_strict": new["report_strict"],
        "answer_direction": {k: direction(v) for k, v in sorted(groups.items())},
    }
    if a.runner_log:
        lg = json.loads(Path(a.runner_log).read_text(encoding="utf-8"))
        doc["runner"] = {k: lg.get(k) for k in ("runner", "wall_seconds", "workers", "timeout_seconds", "isolation",
                                                "status_counts", "seconds_per_scenario", "inputs_sha256", "outputs_sha256",
                                                "machine_start", "loadavg_end")}
        doc["runner"]["core_code_unchanged"] = lg.get("core", {}).get("code_unchanged")
        doc["runner"]["core_code_sha256"] = lg.get("core", {}).get("code_sha256_before")
        doc["runner"]["outputs_equal_previous"] = lg.get("outputs_sha256") == prev_out
    Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    reg = doc["regression"]
    print(f"выходы ядра совпадают с прежними: {doc['run']['core_outputs_equal_previous']}; расхождений "
          f"{len(reg['report']['differences'])} / {len(reg['report_strict']['differences'])}; новых полей {len(reg['new_fields'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
