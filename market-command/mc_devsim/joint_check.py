"""Проверка надёжности совместной таблицы (своей или W3) на независимой выборке миров объявленной модели 0.3.0.

    python -m mc_devsim.joint_check --worlds 200000 --seed 20261126 [--table <файл W3>] --report <файл>

Для каждого мира внутри области модели (гипотеза равновероятно из 27, семейство из двух, параметры и величины
шоков равномерно из объявленных областей) считается безшумное сочетание знаков по четырём измерениям функциями
реестра (pct_change / difference, outcome_set_sign при noise_halfwidth = 0) и проверяется, входит ли оно в
множество истинной гипотезы в проверяемой таблице. Нарушение — минимальный пример мира в отчёте.
Без --table проверяется своя таблица mc_devsim/joint_table.json (самопроверка). Чужой файл только читается;
формат распознаётся по записям hypothesis.joint_implications или по словарю {гипотеза: {variables, allowed}}.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

from mc_contracts import calc
from mc_model.declared import FAMILIES, HYPOTHESES, MEASUREMENTS, RANGES, SHOCK_RANGES, apply_shocks, equilibrium

from . import joint

VAR_TO_MSR = {m["variable"]: m["id"] for m in MEASUREMENTS}


def registry_tuple(fam, p0, shocks):
    try:
        e0 = equilibrium(fam, p0)
        e1 = equilibrium(fam, apply_shocks(fam, p0, shocks))
    except ValueError:
        return None
    out = []
    for m in MEASUREMENTS:
        v = m["variable"]
        x = calc.compute(m["change"], calc.VERSION, [e1[v], e0[v]], {})
        mask = calc.compute("outcome_set_sign", calc.VERSION, [x], {"dead_zone": m["dead_zone"], "noise_halfwidth": 0.0})
        labels = calc.decode_sign_mask(mask)
        assert len(labels) == 1
        out.append(next(iter(labels)))
    return tuple(out)


def _norm_entry(variables, allowed):
    keys = [VAR_TO_MSR.get(v, v) for v in variables]
    if sorted(keys) != sorted(joint.MSR_IDS):
        raise ValueError(f"переменные таблицы {variables} не совпадают с четырьмя измерениями")
    order = [keys.index(m) for m in joint.MSR_IDS]
    return frozenset(tuple(row[i] for i in order) for row in allowed)


def load_table(path: Path) -> dict:
    """Читает совместную таблицу из файла: ищет joint_implications в записях или словарь гипотез."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    found = {}

    def walk(x):
        if isinstance(x, dict):
            if x.get("type") == "hypothesis" and isinstance(x.get("joint_implications"), dict):
                ji = x["joint_implications"]
                found[x["id"]] = _norm_entry(ji["variables"], ji["allowed"])
                return
            for k, v in x.items():
                if k in HYPOTHESES and isinstance(v, dict) and "allowed" in v and "variables" in v:
                    found[k] = _norm_entry(v["variables"], v["allowed"])
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(doc)
    if set(found) != set(HYPOTHESES):
        raise SystemExit(f"в {path} найдены совместные множества не для всех 27 гипотез: {len(found)}")
    return found


def check(t: dict, n: int, seed: int, max_examples: int = 20) -> dict:
    rng = random.Random(f"joint-check:{seed}")
    hyps = sorted(HYPOTHESES)
    worlds = viol = skipped = 0
    by_hyp = {h: {"worlds": 0, "violations": 0} for h in hyps}
    examples, seen = [], {}
    t0 = time.perf_counter()
    while worlds < n:
        h = rng.choice(hyps)
        fam = rng.choice(FAMILIES)
        p0 = {k: rng.uniform(*r) for k, r in RANGES[fam].items()}
        sh = {s: rng.uniform(*SHOCK_RANGES[s]) for s in HYPOTHESES[h]}
        tup = registry_tuple(fam, p0, sh)
        if tup is None:
            skipped += 1
            continue
        worlds += 1
        by_hyp[h]["worlds"] += 1
        seen.setdefault(h, set()).add(tup)
        if tup not in t[h]:
            viol += 1
            by_hyp[h]["violations"] += 1
            if len(examples) < max_examples:
                examples.append({"hypothesis": h, "family": fam, "params_t0": p0, "shocks": sh, "tuple": list(tup)})
    return {"worlds": worlds, "skipped_outside_domain": skipped, "violations": viol,
            "violation_rate": {"numerator": viol, "denominator": worlds,
                               "upper_95": calc.compute("clopper_pearson_upper", calc.VERSION, [viol, worlds], {"alpha": 0.05})},
            "by_hypothesis": by_hyp, "examples": examples,
            "tuples_seen_not_in_table": {h: sorted(list(x) for x in seen.get(h, set()) - t[h]) for h in hyps if seen.get(h, set()) - t[h]},
            "table_tuples_never_seen": {h: sorted(list(x) for x in t[h] - seen.get(h, set())) for h in hyps if t[h] - seen.get(h, set())},
            "seconds": time.perf_counter() - t0}


def compare(mine: dict, theirs: dict) -> dict:
    only_mine = {h: sorted(list(x) for x in mine[h] - theirs[h]) for h in HYPOTHESES if mine[h] - theirs[h]}
    only_theirs = {h: sorted(list(x) for x in theirs[h] - mine[h]) for h in HYPOTHESES if theirs[h] - mine[h]}
    return {"identical": not only_mine and not only_theirs, "only_w2": only_mine, "only_other": only_theirs,
            "only_w2_count": sum(len(v) for v in only_mine.values()), "only_other_count": sum(len(v) for v in only_theirs.values())}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--worlds", type=int, default=200000)
    ap.add_argument("--seed", type=int, default=20261126)
    ap.add_argument("--table")
    ap.add_argument("--report", required=True)
    a = ap.parse_args(argv)
    mine = joint.table()
    target = load_table(Path(a.table)) if a.table else mine
    rep = {"checked_table": a.table or "mc_devsim/joint_table.json (W2, самопроверка)",
           "variables": list(joint.MSR_IDS), "seed": a.seed, **check(target, a.worlds, a.seed)}
    if a.table:
        rep["comparison_with_w2_table"] = compare(mine, target)
    rep["note"] = ("Нарушение — безшумное сочетание знаков мира внутри области модели, которого нет в множестве его "
                   "истинной гипотезы. Отсутствие нарушений на выборке — не доказательство полноты таблицы: "
                   "верхняя граница доли нарушений дана для этого распределения миров.")
    Path(a.report).write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"миров {rep['worlds']}, нарушений {rep['violations']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
