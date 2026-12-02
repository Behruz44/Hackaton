"""Решение PASS/FAIL по отчёту оценщика и протоколу.

    python -m mc_devsim.decide --report <report.json> --protocol protocol/passfail.json --out <decision.json>

Читает из отчёта ТОЛЬКО значения по путям `criteria[].path` протокола (строка или список строк, синтаксис
`report_strict["stratum=in_family"].wrong_among_determinate.upper_95`). Правила протокола 1.0.0:
- сравнение с порогом через «≤», без округления (числа JSON как есть);
- граница при знаменателе 0 — FAIL (P4), отсутствующее значение (None, нет пути) — FAIL;
- обязательные критерии с порогом «ноль»: сумма счётчиков по пути должна быть равна 0;
- критерий без пути в протоколе, который должен считать оценщик (measured_by начинается с «W2»), не
  оценивается и даёт FAIL; критерии W7 (measured_by «W7») в этом отчёте не считаются и перечисляются отдельно.
Итог по критериям оценщика — PASS, только если PASS у каждого из них.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

# Какие счётчики суммирует обязательный критерий, если путь указывает на словарь счётчиков.
# В report_strict невалидный выход уже учтён как core_failure (протокол, outcome_classes), поэтому
# «core_failure + no_verdict + case_mismatch + invalid_output» = сумма трёх счётчиков без двойного учёта.
COUNT_KEYS = {
    "core_valid_outputs": ("core_failure", "no_verdict", "case_mismatch"),
    "core_hypothesis_model": ("narrower", "mixed"),
}
TEXT_THRESHOLDS = {"ноль": 0, "не больше 0": 0}
_TOKEN = re.compile(r'\s*(?:\.?([A-Za-z_][A-Za-z0-9_]*)|\[("(?:[^"\\]|\\.)*")\])')


class PathError(ValueError):
    pass


def parse_path(path: str) -> list[str]:
    """`a["b c"].d.e` → ["a", "b c", "d", "e"]."""
    keys, pos = [], 0
    while pos < len(path):
        m = _TOKEN.match(path, pos)
        if not m or m.end() == pos:
            raise PathError(f"не разбирается путь {path!r} с позиции {pos}")
        keys.append(m.group(1) if m.group(1) is not None else json.loads(m.group(2)))
        pos = m.end()
    if not keys:
        raise PathError("пустой путь")
    return keys


def resolve(doc, path: str):
    """(значение, родительский объект) по пути; PathError, если ключа нет."""
    cur, parent = doc, None
    for k in parse_path(path):
        if not isinstance(cur, dict) or k not in cur:
            raise PathError(f"в отчёте нет {path!r} (ключ {k!r})")
        parent, cur = cur, cur[k]
    return cur, parent


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def threshold_of(c: dict):
    if "threshold_upper_bound" in c:
        t = c["threshold_upper_bound"]
        if not _is_number(t):
            raise ValueError(f"порог {t!r} не число")
        return t
    t = c.get("threshold")
    if _is_number(t):
        return t
    if isinstance(t, str) and t.strip() in TEXT_THRESHOLDS:
        return TEXT_THRESHOLDS[t.strip()]
    raise ValueError(f"порог {t!r} не распознан")


def evaluator_criterion(c: dict) -> bool:
    return str(c.get("measured_by", "")).startswith("W2")


def decide_one(c: dict, report: dict, decision_report: str | None = None) -> dict:
    out = {"id": c["id"], "kind": c.get("kind"), "path": c.get("path")}
    paths = c.get("path")
    if paths is None:
        out.update(result="FAIL", reason="в протоколе нет пути к значению: критерий не оценивается")
        return out
    paths = [paths] if isinstance(paths, str) else list(paths)
    if decision_report and any(parse_path(p)[0] != decision_report for p in paths):
        out.update(result="FAIL", reason=f"путь не из отчёта решения {decision_report} (protocol.decision_report)")
        return out
    try:
        thr = threshold_of(c)
    except ValueError as exc:
        out.update(result="FAIL", reason=str(exc))
        return out
    out["threshold"] = thr
    values, total = [], 0
    for p in paths:
        try:
            v, parent = resolve(report, p)
        except PathError as exc:
            out.update(result="FAIL", reason=str(exc))
            return out
        if isinstance(v, dict):
            keys = COUNT_KEYS.get(c["id"])
            if keys is None or not all(_is_number(v.get(k)) for k in keys):
                out.update(result="FAIL", reason=f"по пути {p} словарь, правило суммирования для {c['id']} не задано")
                return out
            part = sum(v[k] for k in keys)
            values.append({"path": p, "summed_keys": list(keys), "value": part})
            total += part
            continue
        if not _is_number(v):
            out.update(result="FAIL", reason=f"по пути {p} нет числа ({v!r}): знаменатель 0 или значение не посчитано")
            return out
        if len(paths) != 1:
            out.update(result="FAIL", reason="несколько путей допустимы только для счётчиков (словарей)")
            return out
        item = {"path": p, "value": v}
        if isinstance(parent, dict) and "denominator" in parent:
            item.update(numerator=parent.get("numerator"), denominator=parent["denominator"])
            if parent["denominator"] == 0:
                values.append(item)
                out.update(values=values, value=v, result="FAIL", reason="знаменатель 0 → граница 1 → FAIL (P4)")
                return out
        values.append(item)
        total += v
    out["values"] = values
    out["value"] = total
    out["comparison"] = f"{total!r} <= {thr!r}"
    out["result"] = "PASS" if total <= thr else "FAIL"
    return out


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def decide(report: dict, protocol: dict) -> dict:
    mine, outside = [], []
    for c in protocol["criteria"]:
        if evaluator_criterion(c):
            mine.append(decide_one(c, report, protocol.get("decision_report")))
        else:
            outside.append({"id": c["id"], "measured_by": c.get("measured_by"),
                            "note": "не считается по отчёту оценщика"})
    overall = "PASS" if mine and all(r["result"] == "PASS" for r in mine) else "FAIL"
    return {
        "decision_rule": protocol.get("decision_rule"),
        "decision_report": protocol.get("decision_report"),
        "criteria": mine,
        "overall_evaluator_criteria": overall,
        "failed": [r["id"] for r in mine if r["result"] != "PASS"],
        "criteria_outside_report": outside,
        "overall_protocol": ("FAIL" if overall == "FAIL" else
                             "PASS по критериям оценщика; итог протокола зависит от критериев вне отчёта"),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", required=True)
    ap.add_argument("--protocol", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default=None, help="подпись (например, «открытый набор, не финальный итог»)")
    a = ap.parse_args(argv)
    rp, pp = Path(a.report), Path(a.protocol)
    report, protocol = json.loads(rp.read_text(encoding="utf-8")), json.loads(pp.read_text(encoding="utf-8"))
    res = decide(report, protocol)
    doc = {
        "label": a.label,
        "decider": "mc_devsim.decide",
        "protocol": {"file": pp.as_posix(), "sha256": sha256_file(pp), "version": protocol.get("version"),
                     "status": protocol.get("status")},
        "report": {"file": rp.name, "sha256": sha256_file(rp), "evaluator_version": report.get("evaluator_version"),
                   "scenario_count": report.get("scenario_count"), "inputs_sha256": report.get("inputs_sha256"),
                   "truth_sha256": report.get("truth_sha256"), "outputs_sha256": report.get("outputs_sha256"),
                   "input_check": report.get("input_check")},
        **res,
    }
    if not (report.get("input_check") or {}).get("verified"):
        doc["warning"] = "набор не сверен с манифестом (--expect не задан): для финальной оценки это обязательно"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for r in res["criteria"]:
        print(f"{r['id']}: {r['result']}" + (f" ({r.get('comparison') or r.get('reason')})"))
    print(f"итог по критериям оценщика: {res['overall_evaluator_criteria']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
