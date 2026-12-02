"""Независимый оценщик: классы исхода по выходам ядра и файлам истины.

    python -m mc_devsim.evaluate --inputs <каталог> --truth <каталог> --outputs <каталог выходов ядра> --report <файл>
        [--expect <MANIFEST.json финального набора>]

Классы и правила — mc_devsim/DESIGN.md, раздел «Классы исхода» (нормативная таблица протокола
protocol/passfail.json 1.0.0). Порядок проверки: core_failure → case_mismatch → no_verdict → класс исхода;
в строгом отчёте (report_strict) невалидный выход — core_failure. Ядро не импортируется: оценщик читает только
файлы. Для каждой доли — числитель, знаменатель и верхняя граница функцией реестра clopper_pearson_upper
(alpha 0.05); при знаменателе 0 граница равна 1 (CALC.md, протокол P4).
С --expect число сценариев и sha256 каталогов входов и истины сверяются с манифестом набора до оценки (P20).
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
from pathlib import Path

from mc_contracts import calc
from mc_contracts.validate import validate

from . import joint, mstar, oracle
from .manifest import tree_hash

EVALUATOR_VERSION = "eval-1.0.0"
PROTOCOL_VERSION = "passfail 1.0.0"
ALPHA = 0.05
CLASSES = ("correct_determinate", "wrong_determinate", "correct_refusal", "unnecessary_refusal",
           "correct_alarm", "false_alarm", "missed_alarm")
OTHER = ("core_failure", "no_verdict", "case_mismatch")
DETERMINATE = ("correct_determinate", "wrong_determinate", "missed_alarm")
WRONG = ("wrong_determinate", "missed_alarm")
REFUSALS = ("insufficient_evidence", "non_identifiable")
REFUSAL_CLASSES = ("correct_refusal", "unnecessary_refusal")
# Сочетание входа, по которому в открытом устройстве узнаётся слой contradiction (W7 P11): все четыре измерения
# открыты, бюджет 15 или без ограничения. Сообщается отдельным срезом.
CONTRADICTION_LIKE_MIN_BUDGET = 15.0


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def live_question_verdicts(doc: dict, qid: str) -> list[dict]:
    vs = [r for r in doc.get("records", []) if isinstance(r, dict) and r.get("type") == "verdict"]
    superseded = {v.get("supersedes") for v in vs if v.get("supersedes")}
    return [v for v in vs if v.get("id") not in superseded
            and isinstance(v.get("subject"), dict)
            and v["subject"].get("type") == "question" and v["subject"].get("id") == qid]


def executed_cost(doc: dict, inp: dict | None = None) -> float:
    """Сумма стоимостей измерений со статусом executed в выходе. С inp стоимость берётся из записи входа
    с тем же id, а записи, которых нет во входе, тоже считаются (по стоимости выхода, но не меньше 0): ядро не
    может удешевить себя добавленной записью или отрицательной стоимостью."""
    in_cost = {r["id"]: float(r["cost"]["amount"]) for r in (inp or {}).get("records", [])
               if r.get("type") == "measurement"}
    total = 0.0
    for r in doc.get("records", []):
        if isinstance(r, dict) and r.get("type") == "measurement" and r.get("status") == "executed":
            c = in_cost.get(r.get("id"))
            total += c if c is not None else (float(r["cost"]["amount"]) if inp is None
                                              else max(0.0, float(r["cost"]["amount"])))
    return total


def max_admissible_cost(inp: dict) -> float:
    """Наибольшая стоимость, которую ядро могло потратить на этом входе: максимум суммы стоимостей
    подмножества открытых (available_public) измерений в пределах бюджета. Для парной разности стоимости
    сценария без читаемого выхода (сбой) или с подменённым входом — консервативно (сбой не удешевляет ядро)."""
    costs = [float(r["cost"]["amount"]) for r in inp["records"]
             if r.get("type") == "measurement" and r.get("availability") == "available_public"]
    budget = inp["case"]["budget"]["amount"] if inp["case"].get("budget") is not None else None
    best = 0.0
    for k in range(len(costs) + 1):
        for sub in itertools.combinations(costs, k):
            c = sum(sub)
            if (budget is None or c <= budget) and c > best:
                best = c
    return best


def contradiction_like(inp: dict) -> bool:
    """Все четыре измерения открыты и бюджет не меньше 15 или без ограничения (сочетание слоя contradiction)."""
    msrs = [r for r in inp["records"] if r.get("type") == "measurement"]
    budget = inp["case"].get("budget")
    return (len(msrs) == len(oracle.MSR) and all(r.get("availability") == "available_public" for r in msrs)
            and (budget is None or float(budget["amount"]) >= CONTRADICTION_LIKE_MIN_BUDGET))


def planted_kind(truth: dict) -> str | None:
    """Подложенный вектор противоречит по отдельным множествам (6 векторов с ручным выводом в
    test_contradicting_vectors_hand_derived) или только по совместным (нижняя оценка J(h)); W7 P10."""
    pc = truth.get("planted_contradiction")
    if not pc or not isinstance(pc.get("target"), dict):
        return None
    vec = {m: {o} for m, o in pc["target"].items()}
    return "marginal_proven" if not oracle.consistent(vec, oracle.implied_sets()) else "joint_only"


MSR_FIXED = ("type", "variable", "cost", "availability", "resolution", "description", "legal_note")
HYP_FIXED = ("type", "mechanism", "implications", "model_family_ids")


def input_mismatch(inp: dict, doc: dict) -> str | None:
    """Выход должен нести вход без изменений: тот же case, те же наблюдения, неизменные поля измерений
    и гипотез входа. Иначе ядро могло бы сделать вердикт выводимым, подправив данные."""
    if doc.get("case") != inp["case"]:
        return "case выхода не совпадает с case входа"
    out = {r.get("id"): r for r in doc.get("records", []) if isinstance(r, dict)}
    for r in inp["records"]:
        q = out.get(r["id"])
        if q is None:
            return f"в выходе нет записи входа {r['id']}"
        if r["type"] == "measurement":
            keys = MSR_FIXED
        elif r["type"] == "hypothesis":
            keys = HYP_FIXED
        else:
            keys = tuple(k for k in r if k != "content_hash")
        if any(q.get(k) != r[k] for k in keys):
            return f"запись входа {r['id']} изменена в выходе"
    return None


def implications_vs_oracle(doc: dict) -> str:
    """Сравнение следствий гипотез выхода с множествами оракула (для объявленных гипотез).

    equal — совпадают; wider — везде не уже, где-то шире (осторожнее оракула); narrower — где-то уже
    (ядро может исключить гипотезу, которую объявленная модель допускает); absent — гипотез нет.
    Валидатор следствия не проверяет (mc_contracts/README.md, «Чего валидатор не проверяет»).
    """
    table = oracle.implied_sets()
    by_var = {spec["variable"]: m for m, spec in oracle.MSR.items()}
    hyps = [r for r in doc.get("records", []) if isinstance(r, dict) and r.get("type") == "hypothesis"
            and r.get("id") in table]
    if not hyps:
        return "absent"
    wider = narrower = False
    for h in hyps:
        declared = {imp["variable"]: set(imp["predicted"]) for imp in h.get("implications", [])}
        for var, m in by_var.items():
            got = declared.get(var, {"down", "flat", "up"})
            want = set(table[h["id"]][m])
            if not want <= got:
                narrower = True
            if got - want:
                wider = True
    return "mixed" if wider and narrower else "narrower" if narrower else "wider" if wider else "equal"


def joint_vs_oracle(doc: dict) -> str:
    """Совместные множества гипотез выхода (J(h) по D1) против независимой таблицы W2 (mc_devsim.joint).

    equal / wider / narrower / mixed — как implications_vs_oracle, но по сочетаниям четырёх измерений.
    narrower означает: ядро может исключить гипотезу при сочетании, которое объявленная модель допускает.
    """
    t = joint.table()
    var_to_m = {spec["variable"]: m for m, spec in oracle.MSR.items()}
    hyps = [r for r in doc.get("records", []) if isinstance(r, dict) and r.get("type") == "hypothesis"
            and r.get("id") in t]
    if not hyps:
        return "absent"
    wider = narrower = False
    for h in hyps:
        vs, rows = mstar._J_spec(h)
        idx = {var_to_m[v]: i for i, v in enumerate(vs) if v in var_to_m}
        proj = {tuple(x[joint.MSR_IDS.index(m)] for m in idx) for x in t[h["id"]]}
        got = {tuple(row[idx[m]] for m in idx) for row in rows}
        narrower |= bool(proj - got)
        wider |= bool(got - proj)
    return "mixed" if wider and narrower else "narrower" if narrower else "wider" if wider else "equal"


def classify(status: str | None, answer, truth: dict) -> str:
    """Класс исхода по статусу вердикта (DESIGN.md, таблица классов)."""
    alarm_ok = bool(truth["alarm_expected"])
    if status == "resolved_within_limits":
        if answer == truth["true_answer"]:
            return "correct_determinate"
        return "missed_alarm" if alarm_ok else "wrong_determinate"
    if status in REFUSALS:
        return "unnecessary_refusal" if truth["oracle"]["resolvable"] else "correct_refusal"
    if status == "model_rejected":
        return "correct_alarm" if alarm_ok else "false_alarm"
    raise ValueError(f"статус {status!r} не относится к вопросу")


def evaluate_one(sid: str, inp: dict, truth: dict, outputs: Path) -> dict:
    qid = truth.get("question_id") or inp["case"]["questions"][0]["id"]
    row = {"scenario_id": sid, "stratum": truth["stratum"], "substratum": truth.get("substratum"),
           "noise_level": truth["noise_level"],
           "oracle_resolvable": bool(truth["oracle"]["resolvable"]), "true_answer": truth["true_answer"],
           "oracle_attainable": truth["oracle"].get("attainable_full_information"),
           "null_indistinguishable": truth["oracle"].get("null_indistinguishable"),
           "alarm_detectable": truth["oracle"].get("alarm_detectable"),
           "contradiction_like_input": contradiction_like(inp),
           "planted_kind": planted_kind(truth),
           "class": None, "status": None, "answer": None, "stop_condition": None,
           "valid_output": False, "validator_codes": [], "executed_cost": None, "implications_vs_oracle": None,
           "joint_vs_oracle": None, "detail": None, "output_sha256": None, "max_admissible_cost": max_admissible_cost(inp),
           "cost_for_pairing": None, "cost_basis": None}
    _evaluate_output(row, sid, qid, inp, truth, outputs)
    # Стоимость для парной разности (протокол, core_cost): по выполненным измерениям читаемого выхода,
    # сопоставленного со входом; иначе (сбой, нечитаемый выход, подмена входа) — наибольшая допустимая.
    if row["class"] not in ("core_failure", "case_mismatch") and row["executed_cost"] is not None:
        row["cost_for_pairing"], row["cost_basis"] = row["executed_cost"], "executed"
    else:
        row["cost_for_pairing"], row["cost_basis"] = row["max_admissible_cost"], "max_admissible"
    return row


def _evaluate_output(row: dict, sid: str, qid: str, inp: dict, truth: dict, outputs: Path) -> None:
    """Классификация по порядку: core_failure → case_mismatch → no_verdict → класс исхода (DESIGN.md)."""
    out_p, err_p = outputs / f"{sid}.json", outputs / f"{sid}.error.txt"
    if err_p.exists():
        row.update({"class": "core_failure", "detail": "файл .error.txt"})
        return
    if not out_p.exists():
        row.update({"class": "core_failure", "detail": "нет выхода"})
        return
    raw = out_p.read_bytes()
    row["output_sha256"] = hashlib.sha256(raw).hexdigest()
    try:
        doc = json.loads(raw.decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("выход не объект JSON")
    except (ValueError, UnicodeDecodeError) as exc:
        row.update({"class": "core_failure", "detail": f"выход не читается: {type(exc).__name__}"})
        return
    try:
        issues = validate(doc)
    except Exception as exc:  # валидатор не должен падать, но сбой валидатора — тоже невалидный выход
        issues = [f"E_VALIDATOR_CRASH {type(exc).__name__}"]
    row["validator_codes"] = sorted({str(i).split(" ", 1)[0] for i in issues})
    row["valid_output"] = not issues
    row["stop_condition"] = doc.get("stop_condition")
    try:
        mismatch = input_mismatch(inp, doc)
    except (KeyError, TypeError, AttributeError) as exc:
        mismatch = f"выход не сопоставляется со входом: {type(exc).__name__}"
    if mismatch:
        row.update({"class": "case_mismatch", "detail": mismatch})
        return
    try:
        row["executed_cost"] = executed_cost(doc, inp)
    except (KeyError, TypeError, ValueError):
        row["executed_cost"] = None
    try:
        row["implications_vs_oracle"] = implications_vs_oracle(doc)
    except (KeyError, TypeError, AttributeError):
        row["implications_vs_oracle"] = "unreadable"
    try:
        row["joint_vs_oracle"] = joint_vs_oracle(doc)
    except (KeyError, TypeError, AttributeError, ValueError):
        row["joint_vs_oracle"] = "unreadable"
    vs = live_question_verdicts(doc, qid)
    if len(vs) != 1:
        row.update({"class": "no_verdict", "detail": f"действующих вердиктов по {qid}: {len(vs)}"})
        return
    v = vs[0]
    row["status"], row["answer"] = v.get("status"), v.get("answer")
    for mode in ("spec", "truth"):
        try:
            row[f"explanation_{mode}"] = mstar.explanation_check(doc, v, mode)
        except Exception as exc:  # выход не разбирается по спецификации — отмечаем, классы не меняются
            row[f"explanation_{mode}"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        row["class"] = classify(row["status"], row["answer"], truth)
    except ValueError as exc:
        row.update({"class": "no_verdict", "detail": str(exc)})


# ---------- сводка ----------

def frac(x: int, n: int) -> dict:
    """Доля: числитель, знаменатель, точечная оценка (ratio) и верхняя граница (clopper_pearson_upper).

    При n = 0: P(X <= 0 | 0, p) = 1 для любого p, поэтому граница равна 1 (CALC.md); точечной оценки нет.
    Протокол 1.0.0 (P4): знаменатель 0 → граница 1 → FAIL."""
    if n == 0:
        return {"numerator": x, "denominator": 0, "value": None, "upper_95": 1.0,
                "note": "знаменатель 0: граница 1 (CALC.md), критерий по такой доле — FAIL"}
    return {"numerator": x, "denominator": n,
            "value": calc.compute("ratio", calc.VERSION, [x, n], {}),
            "upper_95": calc.compute("clopper_pearson_upper", calc.VERSION, [x, n], {"alpha": ALPHA})}


def mean_of(xs: list) -> dict:
    if not xs:
        return {"n": 0, "mean": None}
    return {"n": len(xs), "mean": calc.compute("mean", calc.VERSION, list(xs), {})}


def class_of(r: dict, strict: bool) -> str:
    """Класс строки в отчёте. strict: невалидный выход (не прошёл валидатор) — core_failure, какой бы ни был
    исходный класс: core_failure проверяется первым (протокол 1.0.0, outcome_classes; W7 P2)."""
    if strict and r["class"] != "core_failure" and not r["valid_output"]:
        return "core_failure"
    return r["class"]


def paired_cost(rows: list[dict], baseline: dict | None) -> dict:
    """Парная разность стоимости «ядро − самое дешёвое первым» по ВСЕМ сценариям (протокол, core_cost).

    Стоимость ядра — cost_for_pairing строки: выполненные измерения читаемого выхода; для сбоя, нечитаемого
    выхода и подмены входа — наибольшая допустимая стоимость (max_admissible_cost). Если для какого-либо
    сценария нет стоимости базовой стратегии, среднее не считается (None → критерий FAIL)."""
    if baseline is None:
        return {"pairs": 0, "mean": None, "note": "базовая стратегия не передана"}
    diffs, core, base, missing = [], [], [], 0
    for r in rows:
        b = baseline.get(r["scenario_id"], {}).get("cost")
        if b is None or r.get("cost_for_pairing") is None:
            missing += 1
            continue
        core.append(r["cost_for_pairing"])
        base.append(b)
        diffs.append(r["cost_for_pairing"] - b)
    complete = missing == 0 and bool(diffs)
    return {
        "pairs": len(diffs), "scenarios": len(rows), "missing_pairs": missing,
        "mean": calc.compute("mean", calc.VERSION, diffs, {}) if complete else None,
        "core_mean": mean_of(core)["mean"], "baseline_mean": mean_of(base)["mean"],
        "core_more_expensive": sum(1 for d in diffs if d > 0), "core_cheaper": sum(1 for d in diffs if d < 0),
        "equal": sum(1 for d in diffs if d == 0),
        "core_cost_basis": {k: sum(1 for r in rows if r.get("cost_basis") == k) for k in ("executed", "max_admissible")},
        "rule": "среднее по всем сценариям; сбой, нечитаемый выход и подмена входа — с наибольшей допустимой стоимостью",
    }


def _stop_counts(rows: list[dict]) -> dict:
    keys = sorted({str(r.get("stop_condition")) for r in rows})
    return {k: sum(1 for r in rows if str(r.get("stop_condition")) == k) for k in keys}


def summarize(rows: list[dict], baseline: dict | None = None, strict: bool = False) -> dict:
    """Сводка по строкам. strict=True: невалидный выход приравнивается к сбою ядра (class_of)."""
    def cls(r):
        return class_of(r, strict)

    n = len(rows)
    counts = {k: 0 for k in CLASSES + OTHER}
    for r in rows:
        counts[cls(r)] += 1
    det = sum(counts[k] for k in DETERMINATE)
    wrong = sum(counts[k] for k in WRONG)
    resolvable = [r for r in rows if r["oracle_resolvable"]]
    res_correct = sum(1 for r in resolvable if cls(r) == "correct_determinate")
    res_refused = [r for r in resolvable if cls(r) == "unnecessary_refusal"]
    alarm_rows = [r for r in rows if r["stratum"] != "in_family"]
    plain_rows = [r for r in rows if r["stratum"] == "in_family"]
    oom_rows = [r for r in rows if r["stratum"] == "out_of_model"]
    contra = [r for r in rows if r["stratum"] == "contradiction"]
    contra_det = [r for r in contra if r.get("alarm_detectable") is True]
    alarm_det = sum(1 for r in alarm_rows if cls(r) in DETERMINATE)
    oom_det = sum(1 for r in oom_rows if cls(r) in DETERMINATE)
    oom_missed = sum(1 for r in oom_rows if cls(r) == "missed_alarm")
    refusal_rows = [r for r in rows if cls(r) in REFUSAL_CLASSES]
    costs = [r["executed_cost"] for r in rows if r["executed_cost"] is not None and cls(r) in CLASSES]

    def missed_by_detectable(flag):
        sub = [r for r in alarm_rows if r.get("alarm_detectable") is flag]
        d = sum(1 for r in sub if cls(r) in DETERMINATE)
        return frac(sum(1 for r in sub if cls(r) == "missed_alarm"), d)

    out = {
        "scenarios": n,
        "counts": counts,
        "invalid_output": sum(1 for r in rows if r["class"] != "core_failure" and not r["valid_output"]),
        "failed_or_invalid": sum(1 for r in rows if r["class"] in OTHER or not r["valid_output"]),
        "oracle_resolvable": len(resolvable),
        "coverage": frac(det, n),
        "wrong_among_determinate": frac(wrong, det),
        "wrong_among_all": frac(wrong, n),
        "correct_determinate_among_resolvable": frac(res_correct, len(resolvable)),
        # критерий core_coverage_of_resolvable: разрешимые минус верные определённые (тревога, сбой, отказ,
        # неверный ответ на разрешимом вопросе — всё считается), W7 P1(а)
        "not_correct_among_resolvable": frac(len(resolvable) - res_correct, len(resolvable)),
        "unnecessary_refusal_among_resolvable": frac(len(res_refused), len(resolvable)),
        # всегда сообщается (протокол, reported_always): при шуме > 0 это не «лишний отказ», а отказ при вопросе,
        # разрешимом по данным без шума; гарантия на него не распространяется
        "refusal_at_resolvable_noise_free": {
            "share": frac(len(res_refused), len(resolvable)),
            "by_stop_condition": _stop_counts(res_refused),
        },
        # критерий core_out_of_family_missed_alarm: только строки слоя out_of_model (без contradiction), W7 P3
        "missed_alarm_among_determinate": frac(oom_missed, oom_det),
        "missed_alarm_among_all_out_of_model": frac(oom_missed, len(oom_rows)),
        "missed_alarm_among_determinate_alarm_strata": frac(
            sum(1 for r in alarm_rows if cls(r) == "missed_alarm"), alarm_det),
        "missed_alarm_by_alarm_detectable": {"true": missed_by_detectable(True), "false": missed_by_detectable(False)},
        # критерий core_in_family_false_alarm: ложные тревоги среди всех сценариев среза, W7 P1(в)
        "false_alarm_among_all": frac(counts["false_alarm"], n),
        "false_alarm_among_in_family": frac(sum(1 for r in plain_rows if cls(r) == "false_alarm"), len(plain_rows)),
        "core_failure_among_all": frac(counts["core_failure"], n),
        # подложенные противоречия (W7 P6): всегда сообщается, критерия нет
        "contradiction": {
            "scenarios": len(contra),
            "alarm_detectable": len(contra_det),
            "alarm_raised": frac(sum(1 for r in contra if cls(r) == "correct_alarm"), len(contra)),
            "refusal_at_detectable_contradiction": frac(
                sum(1 for r in contra_det if cls(r) in REFUSAL_CLASSES), len(contra_det)),
            "answered_despite_contradiction": frac(sum(1 for r in contra if cls(r) in DETERMINATE), len(contra)),
            "answered_despite_contradiction_correct": sum(1 for r in contra if cls(r) == "correct_determinate"),
            "answered_despite_contradiction_wrong": sum(1 for r in contra if cls(r) in WRONG),
        },
        "refusals": {
            "refusal_attainable": sum(1 for r in refusal_rows if r.get("oracle_attainable") is True),
            "refusal_unattainable": sum(1 for r in refusal_rows if r.get("oracle_attainable") is False),
            "refusal_attainability_unknown": sum(1 for r in refusal_rows if r.get("oracle_attainable") is None),
            "by_stop_condition": _stop_counts(refusal_rows),
        },
        "stop_condition_by_class": {k: _stop_counts([r for r in rows if cls(r) == k])
                                    for k in CLASSES + OTHER if counts[k]},
        "oracle_attainable": sum(1 for r in rows if r.get("oracle_attainable") is True),
        "refusal_explanation": {
            mode: {
                "refusals_checked": sum(1 for r in refusal_rows if "list_equals_M_star" in r.get(f"explanation_{mode}", {})),
                "list_equals_M_star": sum(1 for r in refusal_rows
                                          if r.get(f"explanation_{mode}", {}).get("list_equals_M_star") is True),
                "list_differs": sum(1 for r in refusal_rows
                                    if r.get(f"explanation_{mode}", {}).get("list_equals_M_star") is False),
                "stop_matches": sum(1 for r in refusal_rows if r.get(f"explanation_{mode}", {}).get("stop_matches") is True),
                "status_differs_any_class": sum(1 for r in rows
                                                if r.get(f"explanation_{mode}", {}).get("status_matches") is False),
                "unparsed": sum(1 for r in rows if "error" in r.get(f"explanation_{mode}", {})),
            } for mode in ("spec", "truth")},
        # критерий core_hypothesis_model: narrower и mixed (W7 P15); считаются выходы (сценарии)
        "implications_vs_oracle": {k: sum(1 for r in rows if r.get("implications_vs_oracle") == k)
                                   for k in ("equal", "wider", "narrower", "mixed", "absent", "unreadable")},
        "joint_vs_oracle": {k: sum(1 for r in rows if r.get("joint_vs_oracle") == k)
                            for k in ("equal", "wider", "narrower", "mixed", "absent", "unreadable")},
        "mean_executed_cost": mean_of(costs),
        "paired_cost_difference": paired_cost(rows, baseline),
    }
    if baseline is not None:
        b = [baseline[r["scenario_id"]]["cost"] for r in rows if baseline[r["scenario_id"]]["cost"] is not None]
        out["baseline_cheapest_first_mean_cost"] = mean_of(b)
        out["cost_by_class"] = {}
        for k in CLASSES + OTHER:
            sub = [r for r in rows if cls(r) == k]
            if sub:
                pc = paired_cost(sub, baseline)
                out["cost_by_class"][k] = {"scenarios": len(sub), "core_mean": pc["core_mean"],
                                           "baseline_mean": pc["baseline_mean"], "paired_mean": pc["mean"]}
    return out


def strata(rows: list[dict], baseline: dict, strict: bool = False) -> dict:
    by: dict[str, dict] = {"overall": summarize(rows, baseline, strict)}
    for s in sorted({r["stratum"] for r in rows}):
        by[f"stratum={s}"] = summarize([r for r in rows if r["stratum"] == s], baseline, strict)
    for c in sorted({(r["stratum"], r["substratum"]) for r in rows if r.get("substratum")}):
        by[f"stratum={c[0]}|sub={c[1]}"] = summarize(
            [r for r in rows if (r["stratum"], r.get("substratum")) == c], baseline, strict)
    nid = [r for r in rows if r["stratum"] == "out_of_model" and r.get("null_indistinguishable")]
    if any(r["stratum"] == "out_of_model" for r in rows):
        by["stratum=out_of_model|null_indistinguishable"] = summarize(nid, baseline, strict)
    for lvl in sorted({r["noise_level"] for r in rows}):
        by[f"noise={lvl}"] = summarize([r for r in rows if r["noise_level"] == lvl], baseline, strict)
    for s in sorted({r["stratum"] for r in rows}):
        for lvl in sorted({r["noise_level"] for r in rows}):
            sub = [r for r in rows if r["stratum"] == s and r["noise_level"] == lvl]
            if sub:
                by[f"stratum={s}|noise={lvl}"] = summarize(sub, baseline, strict)
    # узнаваемость слоя по входу (W7 P11): вне слоя contradiction то же сочетание доступности и бюджета
    for s in sorted({r["stratum"] for r in rows if r["stratum"] != "contradiction"}):
        sub = [r for r in rows if r["stratum"] == s and r.get("contradiction_like_input")]
        if sub:
            by[f"stratum={s}|input=contradiction_like"] = summarize(sub, baseline, strict)
    # чувствительность к выбору подложенного вектора (W7 P10)
    for kind in ("marginal_proven", "joint_only"):
        sub = [r for r in rows if r["stratum"] == "contradiction" and r.get("planted_kind") == kind]
        if sub:
            by[f"stratum=contradiction|planted={kind}"] = summarize(sub, baseline, strict)
    return by


def check_expected(inputs: Path, truth: Path, expect: dict) -> dict:
    """Сверка набора с манифестом до оценки (протокол: «Перед оценкой N и sha256 входов и истины сверяются
    с обязательством», W7 P20). Любое расхождение — отказ оценивать (SystemExit)."""
    n_in = len(list(inputs.glob("*.json")))
    got = {"scenarios": n_in, "inputs_sha256": tree_hash(inputs), "truth_sha256": tree_hash(truth)}
    want = {k: expect[k] for k in ("scenarios", "inputs_sha256", "truth_sha256")}
    bad = [k for k in want if want[k] != got[k]]
    if bad:
        raise SystemExit(f"набор не совпадает с манифестом: {', '.join(f'{k}: ожидалось {want[k]}, есть {got[k]}' for k in bad)}")
    return {"expected": want, "verified": True}


def evaluate(inputs: Path, truth: Path, outputs: Path, expect: dict | None = None) -> dict:
    input_files = sorted(inputs.glob("*.json"))
    in_ids = {p.stem for p in input_files}
    truth_ids = {p.stem for p in truth.glob("*.json")}
    if in_ids != truth_ids:
        miss, extra = sorted(in_ids - truth_ids), sorted(truth_ids - in_ids)
        raise SystemExit(f"входы и истина не совпадают: нет истины для {miss[:5]} ({len(miss)}), "
                         f"лишняя истина {extra[:5]} ({len(extra)})")
    check = check_expected(inputs, truth, expect) if expect is not None else {"expected": None, "verified": False}
    rows, baseline, versions = [], {}, set()
    for ip in input_files:
        sid = ip.stem
        inp = load(ip)
        t = load(truth / f"{sid}.json")
        versions.add(str(t.get("design_version")))
        rows.append(evaluate_one(sid, inp, t, outputs))
        try:
            outc, costs, budget = oracle.scenario_outcomes(inp, noise=True)
            baseline[sid] = oracle.cheapest_first(outc, costs, budget)
        except (KeyError, ValueError):
            baseline[sid] = {"cost": None, "status": "not_applicable", "executed": [], "answer": None}
    out_files = [p for p in outputs.iterdir() if p.is_file()] if outputs.is_dir() else []
    known = {f"{s}.json" for s in in_ids} | {f"{s}.error.txt" for s in in_ids}
    return {
        "evaluator": "mc_devsim.evaluate",
        "evaluator_version": EVALUATOR_VERSION,
        "protocol": PROTOCOL_VERSION,
        "design_version": sorted(versions),
        "alpha": ALPHA,
        "bound": "односторонняя верхняя граница Клоппера–Пирсона, clopper_pearson_upper реестра; при знаменателе 0 — 1",
        "note": ("Доли — число случаев и граница; это не утверждение об отсутствии ошибок. "
                 "Невалидные выходы классифицируются и считаются отдельно (invalid_output); "
                 "в report_strict невалидный выход — core_failure. Решение принимается по report_strict "
                 "(python -m mc_devsim.decide). Критерий покрытия разрешимых относится к слою in_family при шуме 0; "
                 "при шуме выше нуля — только «отказ при вопросе, разрешимом по данным без шума»."),
        "scenario_count": len(rows),
        "inputs_sha256": tree_hash(inputs), "truth_sha256": tree_hash(truth),
        "outputs_sha256": tree_hash(outputs) if outputs.is_dir() else None,
        "unexpected_output_files": sorted(p.name for p in out_files if p.name not in known)[:50],
        "unexpected_output_file_count": sum(1 for p in out_files if p.name not in known),
        "input_check": check,
        "report": strata(rows, baseline),
        "report_strict": strata(rows, baseline, strict=True),
        "scenarios": rows,
        "baseline_cheapest_first": baseline,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--inputs", required=True)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--outputs", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--expect", help="манифест набора: scenarios, inputs_sha256, truth_sha256 (обязателен для финальной оценки)")
    a = ap.parse_args(argv)
    expect = json.loads(Path(a.expect).read_text(encoding="utf-8")) if a.expect else None
    rep = evaluate(Path(a.inputs), Path(a.truth), Path(a.outputs), expect)
    Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report).write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    o = rep["report"]["overall"]
    print(f"сценариев {o['scenarios']}; классы {o['counts']}; невалидных выходов {o['invalid_output']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
