"""Совместные исходы гипотез объявленной модели 0.3.0 — независимый вывод W2 (таблицу W3 не читает).

    python -m mc_devsim.joint --write          # пересчитать mc_devsim/joint_table.json
    python -m mc_devsim.joint --summary        # число сочетаний на гипотезу

Множество J(h) — сочетания исходов (цена, издержки, объём, маржа) без шума, которые реализуются хотя бы одним
миром гипотезы h внутри области модели. Вывод: объединение по (1) плотной сетке — оба семейства, GRID точек
на каждый параметр RANGES и на величину каждого шока (границы включены); у порога засчитываются обе стороны,
и для сочетания берётся декартово произведение сторон по всем переменным; (2) случайной выборке RANDOM_PER_HYP
миров на гипотезу с объявленным зерном. Узел вне области (valid() ложна) пропускается.
Это нижняя оценка истинного J(h) (сочетание, не встретившееся ни в сетке, ни в выборке, может существовать);
насколько она полна, проверяет mc_devsim.joint_check на независимой выборке миров.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import random
import sys
from functools import lru_cache
from pathlib import Path

from mc_model.declared import (FAMILIES, HYPOTHESES, MEASUREMENTS, QUESTION, RANGES, SHOCK_RANGES,
                               apply_shocks, equilibrium)

GRID = 7
RANDOM_PER_HYP = 40000
RANDOM_SEED = "w2-joint-0.3.0"
BOUNDARY_TOL = 1e-9
MSR_IDS = tuple(m["id"] for m in MEASUREMENTS)
ANSWER_OF = {h: a["label"] for a in QUESTION["answers"] for h in a["hypothesis_ids"]}
TABLE_FILE = Path(__file__).resolve().parent / "joint_table.json"


def _lin(lo, hi, k):
    return [lo + (hi - lo) * i / (k - 1) for i in range(k)]


def change(spec, v0, v1):
    return (v1 - v0) / v0 * 100.0 if spec["change"] == "pct_change" else v1 - v0


def sides(x, d, tol=BOUNDARY_TOL):
    """Исходы без шума; у порога (в пределах tol·max(1, d)) — обе стороны."""
    t = tol * max(1.0, d)
    out = []
    if x < -d + t:
        out.append("down")
    if -d - t <= x <= d + t:
        out.append("flat")
    if x > d - t:
        out.append("up")
    return out


def world_tuples(fam, p0, shocks, tol=BOUNDARY_TOL):
    """Сочетания исходов мира (несколько — только у порогов); None — мир вне области модели."""
    try:
        e0 = equilibrium(fam, p0)
        e1 = equilibrium(fam, apply_shocks(fam, p0, shocks))
    except ValueError:
        return None
    per = [sides(change(m, e0[m["variable"]], e1[m["variable"]]), m["dead_zone"], tol) for m in MEASUREMENTS]
    return set(itertools.product(*per))


def exact_tuple(fam, p0, shocks):
    """Сочетание исходов мира функциями реестра порогов без допуска (как outcome_set_sign при e = 0)."""
    r = world_tuples(fam, p0, shocks, tol=0.0)
    if r is None:
        return None
    assert len(r) == 1
    return next(iter(r))


def _one(args):
    hyp, grid, n_random = args
    shocks = HYPOTHESES[hyp]
    acc = set()
    for fam in FAMILIES:
        names = list(RANGES[fam])
        pg = list(itertools.product(*(_lin(*RANGES[fam][n], grid) for n in names)))
        sg = list(itertools.product(*(_lin(*SHOCK_RANGES[s], grid) for s in shocks)))
        for pv in pg:
            p0 = dict(zip(names, pv))
            for sv in sg:
                r = world_tuples(fam, p0, dict(zip(shocks, sv)))
                if r:
                    acc |= r
    rng = random.Random(f"{RANDOM_SEED}:{hyp}")
    k = 0
    while k < n_random:
        fam = rng.choice(FAMILIES)
        p0 = {n: rng.uniform(*r) for n, r in RANGES[fam].items()}
        sh = {s: rng.uniform(*SHOCK_RANGES[s]) for s in shocks}
        r = world_tuples(fam, p0, sh)
        if r is None:
            continue
        k += 1
        acc |= r
    return hyp, frozenset(acc)


@lru_cache(maxsize=None)
def compute(grid=GRID, n_random=RANDOM_PER_HYP):
    jobs = [(h, grid, n_random) for h in HYPOTHESES]
    try:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor() as ex:
            rows = dict(ex.map(_one, jobs))
    except (OSError, PermissionError, NotImplementedError):
        rows = dict(map(_one, jobs))
    return {h: rows[h] for h in HYPOTHESES}


def header():
    from mc_model import declared
    return {"declared_sha256": hashlib.sha256(Path(declared.__file__).read_bytes()).hexdigest(),
            "grid": GRID, "random_per_hyp": RANDOM_PER_HYP, "random_seed": RANDOM_SEED, "boundary_tol": BOUNDARY_TOL,
            "variables": list(MSR_IDS)}


@lru_cache(maxsize=None)
def table():
    """{гипотеза: frozenset кортежей (цена, издержки, объём, маржа)}; из joint_table.json, если заголовок совпадает."""
    if TABLE_FILE.exists():
        doc = json.loads(TABLE_FILE.read_text(encoding="utf-8"))
        if doc.get("header") == header() and set(doc["table"]) == set(HYPOTHESES):
            return {h: frozenset(tuple(t) for t in doc["table"][h]) for h in HYPOTHESES}
    return compute()


def write():
    t = compute()
    doc = {"header": header(), "table": {h: sorted(list(x) for x in t[h]) for h in HYPOTHESES}}
    TABLE_FILE.write_text(json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")


def marginals(t=None):
    t = t or table()
    return {h: {m: frozenset(x[i] for x in t[h]) for i, m in enumerate(MSR_IDS)} for h in t}


def consistent(evidence: dict, t=None) -> list[str]:
    """D3: гипотезы, у которых есть сочетание, согласное с каждым измерением из evidence {id: множество}."""
    t = t or table()
    idx = [(MSR_IDS.index(m), set(v)) for m, v in evidence.items()]
    return [h for h in HYPOTHESES if any(all(x[i] in v for i, v in idx) for x in t[h])]


def answers_of(hs):
    return {ANSWER_OF[h] for h in hs}


def vector_classes(t=None):
    """Каждое из 81 сочетаний: определённый ответ, отказ или противоречие (по совместным множествам)."""
    t = t or table()
    out = {}
    for v in itertools.product(("down", "flat", "up"), repeat=4):
        cons = [h for h in HYPOTHESES if v in t[h]]
        a = answers_of(cons)
        out[v] = ("contradiction" if not cons else f"determinate:{next(iter(a))}" if len(a) == 1 else "refusal")
    return out


def summary():
    t = table()
    vc = vector_classes(t)
    det_h = set()
    for v, c in vc.items():
        if c.startswith("determinate"):
            det_h |= {h for h in HYPOTHESES if v in t[h]}
    groups = {}
    for h in HYPOTHESES:
        groups.setdefault(t[h], []).append(h)
    return {"tuples_per_hypothesis": {h: len(t[h]) for h in HYPOTHESES},
            "vector_classes": {k: sum(1 for c in vc.values() if c == k) for k in sorted(set(vc.values()))},
            "never_resolvable": sorted(h for h in HYPOTHESES if h not in det_h),
            "identical_joint_groups": sorted(sorted(g) for g in groups.values() if len(g) > 1)}


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        write()
    elif sys.argv[1:] == ["--summary"]:
        print(json.dumps(summary(), ensure_ascii=False, indent=1))
    else:
        print(__doc__)
