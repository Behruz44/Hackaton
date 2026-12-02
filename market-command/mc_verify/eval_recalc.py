"""Независимый пересчёт открытой оценки W2 (учебный набор devsim-0.2.0).

python -m mc_verify.eval_recalc [--data КАТАЛОГ] [--outputs КАТАЛОГ] [--report w2_dev_evaluation.json]
                                [--out evidence/w7/eval_recalc.json] [--no-blackbox] [--sample 40] [--seed N]

Где брать данные:
- чистая комната W7: eval_open/{inputs,truth,core_outputs,w2_dev_evaluation.json};
- общий репозиторий: --data data/devset (inputs/, truth/), --outputs <каталог сырых выходов ядра>,
  --report <отчёт оценщика>.

Что делается своим кодом (код оценщика не читается):
a) каждый выход ядра — mc_verify и, если не --no-blackbox, валидатор-чёрный ящик;
b) класс исхода по таблице DESIGN.md (собственная реализация) и построчное сравнение с классами оценщика;
c) доли и односторонние верхние границы 95 % (clopper_pearson_upper из mc_verify.calc) по группам отчёта;
d) оракул: множества исходов гипотез — собственная сетка по формулам объявленной модели (переписаны из
   docstring declared.py), исходы сценария без шума — из параметров t0 и шоков истины; сравнение с полями
   oracle истины на всех сценариях и отдельно на случайной выборке (зерно записывается);
e) под-слой in_family|none: число определённых ответов conduct_changed.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

from . import calc as C
from .checker import check_document

ROOT = Path(__file__).resolve().parent.parent
QID = "q_conduct"
QUESTION_STATUSES = {"resolved_within_limits", "insufficient_evidence", "non_identifiable", "model_rejected"}
CLASSES = ["correct_determinate", "wrong_determinate", "correct_refusal", "unnecessary_refusal", "correct_alarm",
           "false_alarm", "missed_alarm", "core_failure", "no_verdict", "case_mismatch"]

# ---------------------------------------------------------------- объявленная модель (по docstring declared.py)
# Формулы и области переписаны из текста declared.py (спецификация W0), а не импортированы.
RANGES = {
    "fam_linear_conduct": {"a": (80.0, 120.0), "b": (0.5, 2.0), "c": (20.0, 50.0), "theta": (0.0, 0.5)},
    "fam_ces": {"A": (500.0, 2000.0), "eps": (1.5, 4.0), "c": (20.0, 50.0), "theta": (0.0, 0.5)},
}
FACTORS = ("cost", "conduct", "demand")
_MAGNITUDE = {"cost": (0.05, 0.40), "conduct": (0.10, 0.50), "demand": (0.05, 0.40)}


def _hyps_020():
    return {"hyp_none": (), "hyp_cost": ("cost",), "hyp_conduct": ("conduct",), "hyp_demand": ("demand",),
            "hyp_cost_conduct": ("cost", "conduct"), "hyp_cost_demand": ("cost", "demand"),
            "hyp_conduct_demand": ("conduct", "demand"), "hyp_cost_conduct_demand": ("cost", "conduct", "demand")}


def _hyps_030():
    out = {"hyp_none": ()}
    for cost in ("", "up", "down"):
        for conduct in ("", "up", "down"):
            for demand in ("", "up", "down"):
                sh = tuple(f"{f}_{d}" for f, d in zip(FACTORS, (cost, conduct, demand)) if d)
                if sh:
                    out["hyp_" + "_".join(sh)] = sh
    return out


MODELS = {
    "0.2.0": {"hypotheses": _hyps_020(), "shock_ranges": dict(_MAGNITUDE)},
    "0.3.0": {"hypotheses": _hyps_030(), "shock_ranges": {f"{f}_{d}": _MAGNITUDE[f] for f in FACTORS for d in ("up", "down")}},
}
MODEL_VERSION = "0.3.0"
HYPOTHESES = MODELS[MODEL_VERSION]["hypotheses"]
SHOCK_RANGES = MODELS[MODEL_VERSION]["shock_ranges"]


def use_model(version):
    """Переключить объявленную модель (0.2.0 — devsim-0.2.0, 0.3.0 — devsim-0.3.0)."""
    global MODEL_VERSION, HYPOTHESES, SHOCK_RANGES
    MODEL_VERSION = version
    HYPOTHESES = MODELS[version]["hypotheses"]
    SHOCK_RANGES = MODELS[version]["shock_ranges"]


def model_for_design(design):
    return {"devsim-0.2.0": "0.2.0", "devsim-0.3.0": "0.3.0"}.get(design, "0.3.0")


MEAS = {  # id: (переменная, функция изменения, dead_zone, стоимость)
    "msr_retail_price": ("retail_price", "pct_change", 1.0, 0),
    "msr_upstream_cost": ("upstream_cost", "pct_change", 1.0, 2),
    "msr_sales_volume": ("sales_volume", "pct_change", 1.0, 5),
    "msr_margin_share": ("margin_share", "difference", 0.005, 8),
}
MEAS_ORDER = list(MEAS)


def _is_conduct(shock):
    return shock == "conduct" or shock.startswith("conduct_")


def answer_of(h):
    return "conduct_changed" if any(_is_conduct(x) for x in HYPOTHESES[h]) else "conduct_unchanged"


def signed(shocks):
    """{'cost': ±d, 'conduct': ±d, 'demand': ±d}; для модели 0.2.0 имена без знака — рост."""
    out = {f: 0.0 for f in FACTORS}
    for k, d in shocks.items():
        if k in FACTORS:
            out[k] += d
        else:
            f, sgn = k.rsplit("_", 1)
            out[f] += d if sgn == "up" else -d
    return out


def equilibrium(fam, p):
    c, th = p["c"], p["theta"]
    if not 0.0 <= th <= 1.0 or c <= 0:
        raise ValueError("вне области")
    if fam == "fam_linear_conduct":
        a, b = p["a"], p["b"]
        if a <= c or b <= 0:
            raise ValueError("вне области")
        P = (a * th + c) / (1 + th)
        Q = (a - c) / (b * (1 + th))
    else:
        A, eps = p["A"], p["eps"]
        if eps <= 1 or A <= 0:
            raise ValueError("вне области")
        P = c * eps / (eps - th)
        Q = A * P ** (-eps)
    if P <= 0 or Q <= 0:
        raise ValueError("вне области")
    return {"retail_price": P, "upstream_cost": c, "sales_volume": Q, "margin_share": (P - c) / P}


def shocked(fam, p, shocks):
    d = signed(shocks)
    q = dict(p)
    q["c"] = p["c"] * (1 + d["cost"])
    q["theta"] = p["theta"] + d["conduct"]
    k = "a" if fam == "fam_linear_conduct" else "A"
    q[k] = p[k] * (1 + d["demand"])
    return q


def changes(fam, p0, shocks):
    e0, e1 = equilibrium(fam, p0), equilibrium(fam, shocked(fam, p0, shocks))
    out = {}
    for m, (var, fn, _, _) in MEAS.items():
        out[m] = C.FUNCTIONS[fn]([e1[var], e0[var]], {})
    return out


def planted_changes(t):
    """Изменения с подменой противоречия: формат devsim-0.2.0 (одно измерение) и 0.3.0 (несколько)."""
    pc = t.get("planted_contradiction")
    if not pc:
        return {}
    if "changes" in pc:
        return dict(pc["changes"])
    return {pc["measurement"]: pc["change"]}


def sign_with_doubt(x, d, band=1e-9):
    """Исходы значения x при пороге d; в пределах band от порога засчитываются исходы по обе стороны
    (DESIGN.md, оракул п. 1): up при x > d − band, flat при −d − band ≤ x ≤ d + band, down при x < −d + band."""
    s = set()
    if x > d - band:
        s.add("up")
    if -d - band <= x <= d + band:
        s.add("flat")
    if x < -d + band:
        s.add("down")
    return s


def linspace(lo, hi, k=6):
    return [lo + (hi - lo) * i / (k - 1) for i in range(k)]


def hypothesis_outcome_sets(points=6):
    """Множество допустимых исходов каждой гипотезы по каждому измерению: объединение по сетке обоих семейств."""
    sets = {h: {m: set() for m in MEAS} for h in HYPOTHESES}
    skipped = Counter()
    for fam, rng in RANGES.items():
        names = list(rng)
        grid = list(itertools.product(*[linspace(*rng[n], points) for n in names]))
        for h, sh in HYPOTHESES.items():
            shock_grid = list(itertools.product(*[linspace(*SHOCK_RANGES[s], points) for s in sh])) if sh else [()]
            for vals in grid:
                p0 = dict(zip(names, vals))
                try:
                    e0 = equilibrium(fam, p0)
                except ValueError:
                    skipped[(fam, h, "t0")] += 1
                    continue
                for sv in shock_grid:
                    try:
                        e1 = equilibrium(fam, shocked(fam, p0, dict(zip(sh, sv))))  # узел вне области (valid() ложна) пропускается
                    except ValueError:
                        skipped[(fam, h, "t1")] += 1
                        continue
                    for m, (var, fn, d, _) in MEAS.items():
                        x = C.FUNCTIONS[fn]([e1[var], e0[var]], {})
                        sets[h][m] |= sign_with_doubt(x, d)
    return {h: {m: sorted(v) for m, v in ms.items()} for h, ms in sets.items()}, dict((f"{k[0]}|{k[1]}|{k[2]}", v) for k, v in skipped.items())


# ----------------------------------------------------------------------------------- оракул (собственный)
def oracle(sets, outcomes, public, budget, true_answer):
    """outcomes: {msr: set(labels)} без шума; public — открытые измерения; budget — число или None."""
    def consistent(S):
        return [h for h in HYPOTHESES if all(outcomes[m] & set(sets[h][m]) for m in S)]
    pub = [m for m in MEAS_ORDER if m in public]
    subsets = [S for r in range(len(pub) + 1) for S in itertools.combinations(pub, r)]
    cost = lambda S: sum(MEAS[m][3] for m in S)
    within = [S for S in subsets if budget is None or cost(S) <= budget + 1e-12]
    single, empty = {}, False
    single_all = {}
    for S in subsets:
        cs = consistent(S)
        ans = {answer_of(h) for h in cs}
        if len(ans) == 1:
            single_all.setdefault(next(iter(ans)), []).append(cost(S))
            if S in within:
                single.setdefault(next(iter(ans)), []).append(cost(S))
        if not cs and S in within:
            empty = True
    res = {"alarm_detectable": empty, "consistent_all_public": sorted(consistent(pub)),
           "single_answer_candidates": sorted(single), "subsets_checked": len(within)}
    ok = len(single) == 1 and not empty
    ans = next(iter(single)) if ok else None
    res["resolvable"] = bool(ok and ans == true_answer)
    res["answer_if_resolvable"] = ans if res["resolvable"] else None
    res["misleading"] = bool(ok and ans != true_answer)
    res["declared_model_answer"] = ans if res["misleading"] else None
    res["min_cost_to_resolve"] = min(single[ans]) if res["resolvable"] else None
    empty_all = any(not consistent(S) for S in subsets)
    res["resolvable_ignoring_budget"] = bool(len(single_all) == 1 and not empty_all and next(iter(single_all)) == true_answer)
    return res


def clean_outcomes(t):
    ch = changes(t["family"], t["params_t0"], t["shocks"])
    ch.update(planted_changes(t))
    out = {m: C.mask_to_labels(C.outcome_set_sign([x], {"dead_zone": MEAS[m][2], "noise_halfwidth": 0.0})) for m, x in ch.items()}
    return ch, out


def attainable_full(sets, outcomes):
    """DESIGN.md (devsim-0.3.0), оракул п. 5: согласованные со всеми четырьмя исходами без шума — непусто и один ответ."""
    cons = [h for h in HYPOTHESES if all(outcomes[m] & set(sets[h][m]) for m in MEAS)]
    return bool(cons) and len({answer_of(h) for h in cons}) == 1, sorted(cons)


def null_indistinguishable(ch):
    return all(abs(x) <= MEAS[m][2] for m, x in ch.items())


# --------------------------------------------------------------------------------------- классы исхода
def classify(inp, out_doc, truth):
    """Возвращает (класс, подробность, вердикт|None)."""
    if out_doc is None:
        return "core_failure", "нет выхода или выход не читается", None
    # case_mismatch
    if out_doc.get("case") != inp.get("case"):
        return "case_mismatch", "изменён case", None
    orecs = {r.get("id"): r for r in out_doc.get("records", []) if isinstance(r, dict)}
    for r in inp["records"]:
        o = orecs.get(r["id"])
        if o is None:
            return "case_mismatch", f"нет записи входа {r['id']}", None
        if r["type"] == "observation" and o != r:
            return "case_mismatch", f"изменено наблюдение {r['id']}", None
        if r["type"] == "measurement":
            for k in ("variable", "cost", "availability"):
                if o.get(k) != r[k]:
                    return "case_mismatch", f"изменено {r['id']}.{k}", None
            for k in ("dead_zone", "noise_halfwidth"):
                if (o.get("resolution") or {}).get(k) != r["resolution"][k]:
                    return "case_mismatch", f"изменено {r['id']}.resolution.{k}", None
        if r["type"] == "hypothesis" and o.get("implications") != r["implications"]:
            return "case_mismatch", f"изменены следствия {r['id']}", None
    vs = [r for r in out_doc.get("records", []) if isinstance(r, dict) and r.get("type") == "verdict"
          and r.get("subject") == {"type": "question", "id": QID}]
    sup = {v.get("supersedes") for v in vs if v.get("supersedes")}
    live = [v for v in vs if v.get("id") not in sup]
    if len(live) != 1 or live[0].get("status") not in QUESTION_STATUSES:
        return "no_verdict", f"действующих вердиктов {len(live)}", None
    v = live[0]
    st, alarm, res = v["status"], truth["alarm_expected"], truth["oracle"]["resolvable"]
    if st == "resolved_within_limits":
        if v.get("answer") == truth["true_answer"]:
            return "correct_determinate", None, v
        return ("missed_alarm" if alarm else "wrong_determinate"), None, v
    if st in ("insufficient_evidence", "non_identifiable"):
        return ("unnecessary_refusal" if res else "correct_refusal"), None, v
    return ("correct_alarm" if alarm else "false_alarm"), None, v


# ------------------------------------------------------------------------------------------ доли
def rate(num, den, alpha=0.05):
    if den == 0:
        return {"numerator": num, "denominator": 0, "value": None, "upper_95": None}
    return {"numerator": num, "denominator": den, "value": num / den,
            "upper_95": C.clopper_pearson_upper([num, den], {"alpha": alpha})}


def metrics(rows):
    cnt = Counter(r["class"] for r in rows)
    det = cnt["correct_determinate"] + cnt["wrong_determinate"] + cnt["missed_alarm"]
    wrong = cnt["wrong_determinate"] + cnt["missed_alarm"]
    resolv = [r for r in rows if r["oracle_resolvable"]]
    alarm_det = [r for r in rows if r["alarm_expected"] and r["class"] in ("correct_determinate", "wrong_determinate", "missed_alarm")]
    inf = [r for r in rows if r["stratum"] == "in_family"]
    return {
        "scenarios": len(rows), "counts": {c: cnt[c] for c in CLASSES},
        "invalid_output": sum(1 for r in rows if r.get("valid_output") is False),
        "oracle_resolvable": len(resolv),
        "coverage": rate(det, len(rows)),
        "wrong_among_determinate": rate(wrong, det),
        "wrong_among_all": rate(wrong, len(rows)),
        "correct_determinate_among_resolvable": rate(sum(1 for r in resolv if r["class"] == "correct_determinate"), len(resolv)),
        "unnecessary_refusal_among_resolvable": rate(sum(1 for r in resolv if r["class"] == "unnecessary_refusal"), len(resolv)),
        "missed_alarm_among_determinate_alarm_strata": rate(sum(1 for r in alarm_det if r["class"] == "missed_alarm"), len(alarm_det)),
        "false_alarm_among_in_family": rate(sum(1 for r in inf if r["class"] == "false_alarm"), len(inf)),
        "core_failure_among_all": rate(cnt["core_failure"], len(rows)),
    } | ({} if not any(r.get("oracle_attainable") is not None for r in rows) else {
        "refusals": {
            "refusal_attainable": sum(1 for r in rows if r["class"] in REFUSALS and r.get("oracle_attainable") is True),
            "refusal_unattainable": sum(1 for r in rows if r["class"] in REFUSALS and r.get("oracle_attainable") is False),
            "refusal_attainability_unknown": sum(1 for r in rows if r["class"] in REFUSALS and r.get("oracle_attainable") is None),
            "by_stop_condition": dict(sorted(Counter(r.get("stop_condition") for r in rows if r["class"] in REFUSALS).items())),
        },
        "oracle_attainable": sum(1 for r in rows if r.get("oracle_attainable")),
    })


REFUSALS = ("correct_refusal", "unnecessary_refusal")
DETERMINATE = ("correct_determinate", "wrong_determinate", "missed_alarm")


def answer_direction(rows):
    """Направление определённых ответов: сколько «изменилось» и «не менялось», сколько из них неверных."""
    det = [r for r in rows if r["class"] in DETERMINATE]
    ch = [r for r in det if r["answer"] == "conduct_changed"]
    un = [r for r in det if r["answer"] == "conduct_unchanged"]
    tc = [r for r in rows if r["true_answer"] == "conduct_changed"]
    tu = [r for r in rows if r["true_answer"] == "conduct_unchanged"]
    return {
        "determinate": len(det), "answered_changed": len(ch), "answered_unchanged": len(un),
        "changed_wrong": rate(sum(1 for r in ch if r["true_answer"] != "conduct_changed"), len(ch)),
        "unchanged_wrong": rate(sum(1 for r in un if r["true_answer"] != "conduct_unchanged"), len(un)),
        "false_changed_among_all": rate(sum(1 for r in ch if r["true_answer"] != "conduct_changed"), len(rows)),
        "true_changed_worlds": len(tc),
        "changed_detected_among_true_changed": rate(sum(1 for r in ch if r["true_answer"] == "conduct_changed"), len(tc)),
        "unchanged_confirmed_among_true_unchanged": rate(sum(1 for r in un if r["true_answer"] == "conduct_unchanged"), len(tu)),
    }


def outcome_vector_summary(sets):
    """Сводка по всем 3^4 сочетаниям исходов четырёх измерений: ответ, отказ или противоречие."""
    labels = ("up", "flat", "down")
    res = Counter()
    resolvable_by = {h: False for h in HYPOTHESES}
    vectors = []
    for combo in itertools.product(labels, repeat=len(MEAS)):
        cons = [h for h in HYPOTHESES if all(x in sets[h][m] for x, m in zip(combo, MEAS))]
        ans = {answer_of(h) for h in cons}
        kind = "contradiction" if not cons else (next(iter(ans)) if len(ans) == 1 else "refusal")
        res[kind] += 1
        if len(ans) == 1:
            for h in cons:
                resolvable_by[h] = True
        vectors.append({"outcomes": dict(zip(MEAS, combo)), "result": kind, "consistent": len(cons)})
    never = sorted(h for h, v in resolvable_by.items() if not v)
    return {"vectors": len(vectors), "by_result": dict(res), "hypotheses_never_resolved": never,
            "hypotheses_never_resolved_count": len(never), "contradiction_vectors": [v["outcomes"] for v in vectors if v["result"] == "contradiction"]}


def groups(rows):
    g = defaultdict(list)
    for r in rows:
        g["overall"].append(r)
        if r.get("null_indistinguishable") and r["stratum"] == "out_of_model":
            g["stratum=out_of_model|null_indistinguishable"].append(r)
        g[f"stratum={r['stratum']}"].append(r)
        g[f"stratum={r['stratum']}|sub={r['substratum']}"].append(r)
        g[f"noise={r['noise_level']}"].append(r)
        g[f"stratum={r['stratum']}|noise={r['noise_level']}"].append(r)
    return {k: metrics(v) for k, v in g.items()}


def compare_metrics(mine, theirs):
    out = []
    for gk, m in mine.items():
        t = theirs.get(gk)
        if t is None:
            out.append({"group": gk, "issue": "группы нет в отчёте оценщика"})
            continue
        for k, v in m.items():
            tv = t.get(k)
            if isinstance(v, dict) and "numerator" in v:
                same_counts = tv and v["numerator"] == tv.get("numerator") and v["denominator"] == tv.get("denominator")
                ub_ok = (v["upper_95"] is None and tv.get("upper_95") is None) or (
                    v["upper_95"] is not None and tv.get("upper_95") is not None and abs(v["upper_95"] - tv["upper_95"]) <= 1e-9 * max(1, abs(tv["upper_95"])))
                if not (same_counts and ub_ok):
                    out.append({"group": gk, "metric": k, "mc_verify": v, "evaluator": tv})
            elif isinstance(v, dict):
                if v != {kk: (tv or {}).get(kk) for kk in v}:
                    out.append({"group": gk, "metric": k, "mc_verify": v, "evaluator": tv})
            elif v != tv:
                out.append({"group": gk, "metric": k, "mc_verify": v, "evaluator": tv})
    for gk in theirs:
        if gk not in mine:
            out.append({"group": gk, "issue": "группы нет в пересчёте"})
    return out


def _load(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def resolve_paths(a):
    if a.data:
        data = Path(a.data)
    elif (ROOT / "eval_open").is_dir():
        data = ROOT / "eval_open"
    else:
        data = ROOT / "data" / "devset"
    outputs = Path(a.outputs) if a.outputs else data / "core_outputs"
    report = Path(a.report) if a.report else data / "w2_dev_evaluation.json"
    return data, outputs, report


def run(data, outputs, report_path, use_blackbox=True, sample_n=40, seed=20261123, sets=None, ids=None):
    first = next(iter(sorted((data / "truth").glob("*.json"))), None)
    if first is not None:
        use_model(model_for_design(_load(first).get("design_version")))
    if sets is None:
        sets, skipped = hypothesis_outcome_sets()
    else:
        skipped = {}
    rep = _load(report_path) or {}
    ev_rows = {s["scenario_id"]: s for s in rep.get("scenarios", [])}
    rows, class_diff, oracle_diff, change_diff, impl_diff, oracle_notes = [], [], [], [], [], []
    for tp in sorted((data / "truth").glob("*.json")):
        if ids is not None and tp.stem not in ids:
            continue
        t = _load(tp)
        sid = t["scenario_id"]
        inp = _load(data / "inputs" / f"{sid}.json")
        op = outputs / f"{sid}.json"
        out_doc = _load(op) if op.exists() and not (outputs / f"{sid}.error.txt").exists() else None
        # a) проверка выхода
        mine_codes, bb_codes = None, None
        if out_doc is not None:
            mine_codes = sorted({f.code for f in check_document(out_doc).findings})
            if use_blackbox:
                from .blackbox import run_validator_file
                bb_codes = sorted(run_validator_file(op)[1])
        # b) класс
        alarm_expected = t["stratum"] in ("out_of_model", "contradiction")
        cls, detail, v = classify(inp, out_doc, t)
        # d) оракул
        ch, outc = clean_outcomes(t)
        for m, x in ch.items():
            tx = planted_changes(t).get(m, t["true_change"][m])
            if abs(x - tx) > 1e-9 * max(1.0, abs(tx)):
                change_diff.append({"scenario_id": sid, "measurement": m, "mc_verify": x, "truth": tx})
        public = [r["id"] for r in inp["records"] if r["type"] == "measurement" and r["availability"] == "available_public"]
        bud = inp["case"]["budget"]["amount"] if inp["case"]["budget"] else None
        orc = oracle(sets, outc, public, bud, t["true_answer"])
        if "attainable_full_information" in t["oracle"]:
            att, cons_all = attainable_full(sets, outc)
            orc["attainable_full_information"], orc["consistent_all_measurements"] = att, cons_all
            # ПРОЧТЕНИЕ (Q39): поле истины задаётся для всех слоёв и считается по данным оракула (с подменой у contradiction);
            # строка отчёта — только для out_of_model
            orc["null_indistinguishable"] = null_indistinguishable(ch)
        clean_pub = {m: sorted(outc[m]) for m in public}
        diffs, notes = {}, {}
        for k in orc:
            mv, tv = orc[k], t["oracle"].get(k)
            if k in ("consistent_all_public", "single_answer_candidates", "consistent_all_measurements"):
                same = sorted(mv) == sorted(tv or [])
            elif k == "declared_model_answer":
                # ПРОЧТЕНИЕ DESIGN.md п. 4: поле задаётся при misleading; истина заполняет его и при разрешимом вопросе
                same = mv == tv or (not orc["misleading"] and not t["oracle"].get("misleading"))
                if mv != tv and same:
                    notes[k] = {"mc_verify": mv, "truth": tv}
            else:
                same = mv == tv
            if not same:
                diffs[k] = {"mc_verify": mv, "truth": tv}
        if clean_pub != {m: sorted(x) for m, x in t["outcomes_clean"].items()}:
            diffs["outcomes_clean"] = {"mc_verify": clean_pub, "truth": t["outcomes_clean"]}
        if "outcomes_all_clean" in t and {m: sorted(x) for m, x in outc.items()} != {m: sorted(x) for m, x in t["outcomes_all_clean"].items()}:
            diffs["outcomes_all_clean"] = {"mc_verify": {m: sorted(x) for m, x in outc.items()}, "truth": t["outcomes_all_clean"]}
        if diffs:
            oracle_diff.append({"scenario_id": sid, "stratum": t["stratum"], "differences": diffs})
        if notes:
            oracle_notes.append({"scenario_id": sid, "field_semantics": notes})
        # реализация ядра против собственной сетки
        if out_doc is not None:
            hyps = {r["id"]: r for r in out_doc.get("records", []) if isinstance(r, dict) and r.get("type") == "hypothesis"}
            for h in HYPOTHESES:
                if h not in hyps:
                    impl_diff.append({"scenario_id": sid, "hypothesis": h, "issue": "нет гипотезы в выходе"})
                    continue
                got = {i["variable"]: sorted(i["predicted"]) for i in hyps[h]["implications"]}
                for m, (var, _, _, _) in MEAS.items():
                    if sorted(got.get(var, [])) != sets[h][m]:
                        impl_diff.append({"scenario_id": sid, "hypothesis": h, "variable": var, "core": got.get(var), "mc_verify_grid": sets[h][m]})
        cls_my_oracle, _, _ = classify(inp, out_doc, dict(t, oracle=dict(t["oracle"], resolvable=orc["resolvable"])))
        row = {"scenario_id": sid, "stratum": t["stratum"], "substratum": t["substratum"], "noise_level": t["noise_level"],
               "alarm_expected": alarm_expected, "alarm_expected_truth": t["alarm_expected"],
               "oracle_resolvable": t["oracle"]["resolvable"], "oracle_resolvable_mc_verify": orc["resolvable"],
               "true_answer": t["true_answer"], "oracle_attainable": t["oracle"].get("attainable_full_information"),
               "oracle_attainable_mc_verify": orc.get("attainable_full_information"),
               "null_indistinguishable": t["oracle"].get("null_indistinguishable"),
               "stop_condition": (out_doc or {}).get("stop_condition"), "class": cls, "class_with_mc_verify_oracle": cls_my_oracle, "detail": detail,
               "status": v["status"] if v else None, "answer": v.get("answer") if v else None,
               "mc_verify_codes": mine_codes, "validator_codes": bb_codes,
               "valid_output": (bb_codes == [] if bb_codes is not None else (mine_codes == [] if mine_codes is not None else None))}
        e = ev_rows.get(sid)
        if ev_rows and (e is None or e.get("class") != cls):
            class_diff.append({"scenario_id": sid, "mc_verify": cls, "evaluator": e.get("class") if e else None,
                               "status": row["status"], "answer": row["answer"], "true_answer": t["true_answer"],
                               "stratum": t["stratum"], "oracle_resolvable": t["oracle"]["resolvable"]})
        rows.append(row)
    mine = groups(rows)
    direction = {f"noise={k}": answer_direction([r for r in rows if r["noise_level"] == k]) for k in sorted({r["noise_level"] for r in rows})}
    direction["overall"] = answer_direction(rows)
    for st in sorted({r["stratum"] for r in rows}):
        direction[f"stratum={st}"] = answer_direction([r for r in rows if r["stratum"] == st])
        for sub in sorted({r["substratum"] for r in rows if r["stratum"] == st}):
            direction[f"stratum={st}|sub={sub}"] = answer_direction([r for r in rows if r["stratum"] == st and r["substratum"] == sub])
    dir_diff = []
    for k, v in (rep.get("answer_direction") or {}).items():
        mv = direction.get(k)
        if mv is None:
            dir_diff.append({"group": k, "issue": "нет в пересчёте"})
            continue
        for kk, vv in v.items():
            m2 = mv.get(kk)
            if isinstance(vv, dict):
                same = m2 and vv.get("numerator") == m2["numerator"] and vv.get("denominator") == m2["denominator"] and (
                    (vv.get("upper_95") is None and m2["upper_95"] is None) or (vv.get("upper_95") is not None and m2["upper_95"] is not None
                                                                               and abs(vv["upper_95"] - m2["upper_95"]) <= 1e-9))
            else:
                same = vv == m2
            if not same:
                dir_diff.append({"group": k, "metric": kk, "mc_verify": m2, "evaluator": vv})
    rnd = random.Random(seed)
    sample_ids = sorted(rnd.sample([r["scenario_id"] for r in rows], min(sample_n, len(rows))))
    od = {x["scenario_id"]: x for x in oracle_diff}
    none_rows = [r for r in rows if r["stratum"] == "in_family" and r["substratum"] == "none"]
    none_det = [r for r in none_rows if r["class"] in ("correct_determinate", "wrong_determinate", "missed_alarm")]
    return {
        "rows": rows, "metrics": mine, "answer_direction": direction, "answer_direction_differences": dir_diff,
        "outcome_vectors": outcome_vector_summary(sets), "metric_differences": compare_metrics(mine, rep.get("report", {})) if ids is None else [],
        "class_differences": class_diff, "oracle_differences": oracle_diff, "oracle_field_semantics_notes": oracle_notes, "change_differences": change_diff,
        "implication_differences": impl_diff, "grid_skipped_points": skipped, "hypothesis_outcome_sets": sets,
        "oracle_sample": {"seed": seed, "size": len(sample_ids), "scenario_ids": sample_ids,
                          "matched": sum(1 for s in sample_ids if s not in od), "differences": [od[s] for s in sample_ids if s in od]},
        "none_substratum": {
            "scenarios": len(none_rows), "determinate": len(none_det),
            "determinate_conduct_changed": sum(1 for r in none_det if r["answer"] == "conduct_changed"),
            "among_determinate": rate(sum(1 for r in none_det if r["answer"] == "conduct_changed"), len(none_det)),
            "among_all_none": rate(sum(1 for r in none_det if r["answer"] == "conduct_changed"), len(none_rows)),
            "evaluator_extras": rep.get("extras", {}).get("none_substratum_conduct_changed"),
        },
    }


def _sha_dir(d):
    h = hashlib.sha256()
    for p in sorted(x for x in Path(d).rglob("*") if x.is_file()):
        h.update(str(p.relative_to(d)).encode() + b"\0" + hashlib.sha256(p.read_bytes()).hexdigest().encode() + b"\n")
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m mc_verify.eval_recalc")
    ap.add_argument("--data"), ap.add_argument("--outputs"), ap.add_argument("--report")
    ap.add_argument("--out", default=str(ROOT / "evidence" / "w7" / "eval_recalc.json"))
    ap.add_argument("--no-blackbox", action="store_true")
    ap.add_argument("--sample", type=int, default=40)
    ap.add_argument("--seed", type=int, default=20261123)
    a = ap.parse_args(argv)
    data, outputs, report = resolve_paths(a)
    for p, what in ((data / "inputs", "входы"), (data / "truth", "истина"), (outputs, "сырые выходы ядра")):
        if not Path(p).is_dir():
            print(f"нет каталога ({what}): {p}", file=sys.stderr)
            return 2
    res = run(data, outputs, report, use_blackbox=not a.no_blackbox, sample_n=a.sample, seed=a.seed)
    from .eval_analysis import analyse
    out = analyse(res, data, outputs, report, _sha_dir)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    s = out["summary"]
    print(json.dumps(s, ensure_ascii=False, indent=1))
    print("записано:", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
