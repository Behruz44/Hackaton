"""python -m mc_verify.attainability_semantics → evidence/w7/attainability_semantics.json

Смысловая проверка правила 0.2.5. Контракт хранит следствия гипотез по каждой переменной отдельно (маргинальные
множества исходов), и достижимость ответа по README считается по ним. В объявленной модели (eval_open/model,
devsim-0.2.0) исходы разных измерений одной гипотезы связаны: не каждое сочетание маргинально допустимых исходов
реализуется одним миром. Здесь для слоя in_family учебного набора сравниваются два прочтения:
  marginal — как в README (сочетание допустимо, если каждый исход входит в множество гипотезы);
  joint    — по модели (сочетание допустимо, если его даёт хотя бы один мир гипотезы: сетка 6 точек + случайная выборка).
Выполненными считаются открытые измерения с исходами без шума из истины; остальные — невыполненными.
Оценка модельная (сетка и выборка), а не доказательство: совместные множества по сетке неполны.
"""
from __future__ import annotations

import argparse
import itertools
import json
import random
import sys
from pathlib import Path

from . import eval_recalc as E

ROOT = Path(__file__).resolve().parent.parent
MS = list(E.MEAS)
LABELS = ("up", "flat", "down")


def joint_sets(points=6, random_n=200000, seed=7):
    joint = {h: set() for h in E.HYPOTHESES}
    for fam, rng in E.RANGES.items():
        names = list(rng)
        grid = list(itertools.product(*[E.linspace(*rng[n], points) for n in names]))
        for h, sh in E.HYPOTHESES.items():
            sg = list(itertools.product(*[E.linspace(*E.SHOCK_RANGES[s], points) for s in sh])) if sh else [()]
            for vals in grid:
                p0 = dict(zip(names, vals))
                e0 = E.equilibrium(fam, p0)
                for sv in sg:
                    e1 = E.equilibrium(fam, E.shocked(fam, p0, dict(zip(sh, sv))))
                    per = [sorted(E.sign_with_doubt(E.C.FUNCTIONS[fn]([e1[var], e0[var]], {}), d)) for var, fn, d, _ in E.MEAS.values()]
                    joint[h].update(itertools.product(*per))
    rnd = random.Random(seed)
    for h, sh in E.HYPOTHESES.items():
        for _ in range(random_n):
            fam = rnd.choice(list(E.RANGES))
            p0 = {k: rnd.uniform(*v) for k, v in E.RANGES[fam].items()}
            e0 = E.equilibrium(fam, p0)
            e1 = E.equilibrium(fam, E.shocked(fam, p0, {x: rnd.uniform(*E.SHOCK_RANGES[x]) for x in sh}))
            per = [sorted(E.sign_with_doubt(E.C.FUNCTIONS[fn]([e1[var], e0[var]], {}), d)) for var, fn, d, _ in E.MEAS.values()]
            joint[h].update(itertools.product(*per))
    return joint


def attain(C, known, marg, joint, kind):
    rest = [m for m in MS if m not in known]
    for combo in itertools.product(*[LABELS for _ in rest]):
        full = dict(known)
        full.update(zip(rest, combo))
        if kind == "marginal":
            alive = [h for h in C if all(full[m] in marg[h][m] for m in MS)]
        else:
            alive = [h for h in C if tuple(full[m] for m in MS) in joint[h]]
        if alive and len({E.answer_of(h) for h in alive}) == 1:
            return True, {m: full[m] for m in rest}, sorted(alive)
    return False, None, None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m mc_verify.attainability_semantics")
    ap.add_argument("--data", default=None)
    ap.add_argument("--out", default=str(ROOT / "evidence" / "w7" / "attainability_semantics.json"))
    a = ap.parse_args(argv)
    data = Path(a.data) if a.data else (ROOT / "eval_open" if (ROOT / "eval_open").is_dir() else ROOT / "data" / "devset")
    if not (data / "truth").is_dir():
        print(f"нет истины учебного набора: {data}", file=sys.stderr)
        return 2
    marg, _ = E.hypothesis_outcome_sets()
    joint = joint_sets()
    rows, counts = [], {"in_family_multi_answer": 0, "both_attainable": 0, "neither": 0, "marginal_only": 0, "joint_only": 0}
    for tp in sorted((data / "truth").glob("*.json")):
        t = json.loads(tp.read_text(encoding="utf-8"))
        if t["stratum"] != "in_family":
            continue
        known = {m: v[0] for m, v in t["outcomes_clean"].items() if len(v) == 1}
        C = [h for h in E.HYPOTHESES if all(known[m] in marg[h][m] for m in known)]
        if len({E.answer_of(h) for h in C}) <= 1:
            continue
        counts["in_family_multi_answer"] += 1
        am, cm, alm = attain(C, known, marg, joint, "marginal")
        aj, cj, alj = attain(C, known, marg, joint, "joint")
        key = "both_attainable" if am and aj else "marginal_only" if am else "joint_only" if aj else "neither"
        counts[key] += 1
        if key in ("marginal_only", "joint_only"):
            Cj = [h for h in C if any(all(t_[MS.index(m)] == known[m] for m in known) for t_ in joint[h])]
            rows.append({"scenario_id": t["scenario_id"], "class": key, "known_outcomes": known, "C_marginal": C,
                         "C_joint": Cj, "marginal_resolving_combo": cm, "marginal_survivors": alm,
                         "joint_resolving_combo": cj, "joint_survivors": alj, "true_hypothesis": t["hypothesis"]})
    out = {
        "what": "Правило 0.2.5 на маргинальных следствиях против совместных исходов объявленной модели (слой in_family учебного набора)",
        "command": "python -m mc_verify.attainability_semantics",
        "data": "eval_open" if data == ROOT / "eval_open" else data.name,
        "method": __doc__.strip(),
        "counts": counts,
        "estimate_note": "модельная оценка: совместные множества — сетка 6 точек плюс 200 000 случайных миров на гипотезу (зерно 7); "
                         "недостающие совместные сочетания делают прочтение joint строже, поэтому joint_only может быть завышено",
        "examples": rows[:40],
    }
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
