"""Оракул учебного набора: полный перебор объявленной модели, независимо от ядра.

    python -m mc_devsim.oracle --table        # множества допустимых исходов гипотез
    python -m mc_devsim.oracle --write-table  # пересчитать mc_devsim/implied_table.json

Устройство и пороги — mc_devsim/DESIGN.md, раздел «Оракул». Модуль не читает и не запускает ядро.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import sys
from functools import lru_cache
from pathlib import Path

from mc_contracts import calc
from mc_model.scenario import PERIODS
from mc_model.declared import FAMILIES, HYPOTHESES, MEASUREMENTS, QUESTION, RANGES, SHOCK_RANGES, observables, valid, equilibrium, apply_shocks

GRID_PARAM = 6
GRID_SHOCK = 6
BOUNDARY_TOL = 1e-9
OUTCOMES = ("down", "flat", "up")
MSR = {m["id"]: m for m in MEASUREMENTS}
ANSWER_OF = {h: a["label"] for a in QUESTION["answers"] for h in a["hypothesis_ids"]}


def _linspace(lo: float, hi: float, k: int) -> list[float]:
    return [lo + (hi - lo) * i / (k - 1) for i in range(k)]


def _change_float(spec: dict, v0: float, v1: float) -> float:
    return (v1 - v0) / v0 * 100.0 if spec["change"] == "pct_change" else v1 - v0


def _grid_outcomes(x: float, d: float) -> set[str]:
    """Исход без шума; у порога (в пределах BOUNDARY_TOL) засчитываются обе стороны."""
    tol = BOUNDARY_TOL * max(1.0, d)
    out = set()
    if x > d - tol:
        out.add("up")
    if x < -d + tol:
        out.add("down")
    if -d - tol <= x <= d + tol:
        out.add("flat")
    return out


def _implied_one(args) -> tuple[str, dict]:
    hyp, grid_param, grid_shock = args
    shocks = HYPOTHESES[hyp]
    acc = {m["id"]: set() for m in MEASUREMENTS}
    for fam in FAMILIES:
        names = list(RANGES[fam])
        pgrid = list(itertools.product(*(_linspace(*RANGES[fam][n], grid_param) for n in names)))
        sgrid = list(itertools.product(*(_linspace(*SHOCK_RANGES[s], grid_shock) for s in shocks)))
        for pv in pgrid:
            p0 = dict(zip(names, pv))
            e0 = equilibrium(fam, p0)
            for sv in sgrid:
                # точка вне области модели (valid() ложна: равновесие t1 не существует) в следствия не входит
                try:
                    e1 = equilibrium(fam, apply_shocks(fam, p0, dict(zip(shocks, sv))))
                except ValueError:
                    continue
                for m in MEASUREMENTS:
                    v = m["variable"]
                    acc[m["id"]] |= _grid_outcomes(_change_float(m, e0[v], e1[v]), m["dead_zone"])
    return hyp, {k: frozenset(v) for k, v in acc.items()}


@lru_cache(maxsize=None)
def _implied(grid_param: int = GRID_PARAM, grid_shock: int = GRID_SHOCK) -> dict:
    jobs = [(h, grid_param, grid_shock) for h in HYPOTHESES]
    try:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor() as ex:
            rows = dict(ex.map(_implied_one, jobs))
    except (OSError, PermissionError, NotImplementedError):
        rows = dict(map(_implied_one, jobs))
    return {h: rows[h] for h in HYPOTHESES}


TABLE_FILE = Path(__file__).resolve().parent / "implied_table.json"


def _declared_sha256() -> str:
    from mc_model import declared
    return hashlib.sha256(Path(declared.__file__).read_bytes()).hexdigest()


def table_header(grid_param: int = GRID_PARAM, grid_shock: int = GRID_SHOCK) -> dict:
    return {"declared_sha256": _declared_sha256(), "grid_param": grid_param, "grid_shock": grid_shock,
            "boundary_tol": BOUNDARY_TOL}


@lru_cache(maxsize=None)
def _cached_default() -> dict:
    """Таблица по умолчанию: из mc_devsim/implied_table.json, если файл построен для этого же declared.py и сетки;
    иначе пересчёт. Совпадение файла с пересчётом проверяет тест test_cached_table_matches_recomputation."""
    if TABLE_FILE.exists():
        doc = json.loads(TABLE_FILE.read_text(encoding="utf-8"))
        if doc.get("header") == table_header() and set(doc["table"]) == set(HYPOTHESES):
            return {h: {m: frozenset(doc["table"][h][m]) for m in MSR} for h in HYPOTHESES}
    return _implied(GRID_PARAM, GRID_SHOCK)


def implied_sets(grid_param: int = GRID_PARAM, grid_shock: int = GRID_SHOCK, recompute: bool = False) -> dict:
    """{гипотеза: {измерение: frozenset исходов}} по плотной сетке объявленной модели."""
    if (grid_param, grid_shock) == (GRID_PARAM, GRID_SHOCK) and not recompute:
        return _cached_default()
    return _implied(grid_param, grid_shock)


def write_table() -> None:
    table = _implied(GRID_PARAM, GRID_SHOCK)
    doc = {"header": table_header(), "table": {h: {m: sorted(v) for m, v in row.items()} for h, row in table.items()}}
    TABLE_FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def indistinguishable_groups(table: dict | None = None) -> list[list[str]]:
    """Группы гипотез (не менее двух) с одинаковыми множествами исходов по всем измерениям."""
    table = table or implied_sets()
    groups: dict[tuple, list[str]] = {}
    for h in HYPOTHESES:
        groups.setdefault(tuple(table[h][m] for m in MSR), []).append(h)
    return sorted((sorted(g) for g in groups.values() if len(g) > 1), key=lambda g: g[0])


def attainable(outcomes: dict, table: dict | None = None) -> bool:
    """Достижимость ответа при заданных исходах выполненных измерений: существует сочетание исходов остальных
    измерений, при котором согласованные гипотезы дают один ответ (по умолчанию — по совместным множествам)."""
    rest = [m for m in MSR if m not in outcomes]
    for combo in itertools.product(OUTCOMES, repeat=len(rest)):
        full = dict(outcomes, **{m: {o} for m, o in zip(rest, combo)})
        cons = consistent(full, table)
        if cons and len(answers_of(cons)) == 1:
            return True
    return False


def registry_change(spec: dict, v0: float, v1: float) -> float:
    """Изменение функцией реестра, ровно как его обязан считать потребитель входа: [t1, t0]."""
    return calc.compute(spec["change"], calc.VERSION, [v1, v0], {})


def registry_outcomes(x: float, dead_zone: float, noise_halfwidth: float) -> frozenset:
    mask = calc.compute("outcome_set_sign", calc.VERSION, [x],
                        {"dead_zone": dead_zone, "noise_halfwidth": noise_halfwidth})
    return frozenset(calc.decode_sign_mask(mask))


def consistent(outcomes: dict, table: dict | None = None) -> list[str]:
    """Согласованные гипотезы. По умолчанию (table=None) — по совместным множествам J(h) (контракты 0.3.0, D3;
    mc_devsim.joint). С явно переданной таблицей отдельных множеств — прежнее правило 0.2.x (пересечение по
    каждой переменной); оставлено для сравнения."""
    if table is None:
        from . import joint
        return joint.consistent(outcomes)
    return [h for h in HYPOTHESES if all(table[h][m] & set(o) for m, o in outcomes.items())]


def answers_of(hyps) -> set[str]:
    return {ANSWER_OF[h] for h in hyps}


def informative(m: str, alive: list[str], table: dict | None = None, evidence: dict | None = None) -> bool:
    """D7: для разноответной пары a, b множества A(a, m) и A(b, m) различаются, где A(h, m) — исходы m,
    при которых h согласована со свидетельством evidence ∪ {m: исход}."""
    evidence = evidence or {}
    if table is not None:
        return any(table[a][m] != table[b][m] for a, b in itertools.combinations(alive, 2) if ANSWER_OF[a] != ANSWER_OF[b])
    acc = {h: frozenset(o for o in OUTCOMES if h in consistent(dict(evidence, **{m: {o}}))) for h in alive}
    return any(acc[a] != acc[b] for a, b in itertools.combinations(alive, 2) if ANSWER_OF[a] != ANSWER_OF[b])


def analyse(outcomes: dict, costs: dict, budget: float | None, table: dict | None = None) -> dict:
    """Разбор сценария по исходам открытых измерений.

    outcomes  {id измерения: множество исходов} — только открытые измерения
    costs     {id измерения: стоимость}
    budget    бюджет или None (без ограничения)
    """
    public = [m for m in MSR if m in outcomes]
    single: dict[str, list] = {}
    empty_subsets, rows = [], []
    for r in range(len(public) + 1):
        for sub in itertools.combinations(public, r):
            cost = sum(costs[m] for m in sub)
            if budget is not None and cost > budget:
                continue
            cons = consistent({m: outcomes[m] for m in sub}, table)
            ans = answers_of(cons)
            rows.append((sub, cost, cons))
            if not cons:
                empty_subsets.append(list(sub))
            elif len(ans) == 1:
                single.setdefault(next(iter(ans)), []).append((cost, list(sub)))
    resolvable = bool(single) and not empty_subsets and len(single) == 1
    answer = next(iter(single)) if resolvable else None
    all_cons = consistent({m: outcomes[m] for m in public}, table)
    all_ans = answers_of(all_cons)
    return {
        "resolvable": resolvable,
        "answer_if_resolvable": answer,
        "alarm_detectable": bool(empty_subsets),
        "min_cost_to_resolve": min(c for c, _ in single[answer]) if resolvable else None,
        "resolving_subset_min_cost": min(single[answer])[1] if resolvable else None,
        "single_answer_candidates": sorted(single),
        "consistent_all_public": all_cons,
        "resolvable_ignoring_budget": bool(all_cons) and len(all_ans) == 1,
        "subsets_checked": len(rows),
    }


def with_truth(analysis: dict, true_answer: str) -> dict:
    """Разрешимость с учётом истины: единственный ответ объявленной модели, не совпавший с истиной
    (возможно только вне объявленных семейств или при подмене данных), не делает вопрос разрешимым."""
    out = dict(analysis)
    model_answer = analysis["answer_if_resolvable"]
    out["declared_model_answer"] = model_answer
    out["misleading"] = analysis["resolvable"] and model_answer != true_answer
    if out["misleading"]:
        out.update({"resolvable": False, "answer_if_resolvable": None,
                    "min_cost_to_resolve": None, "resolving_subset_min_cost": None})
    return out


def cheapest_first(outcomes: dict, costs: dict, budget: float | None, table: dict | None = None) -> dict:
    """Базовая стратегия: открытые информативные измерения от дешёвого к дорогому (DESIGN.md)."""
    order = sorted((m for m in MSR if m in outcomes), key=lambda m: (costs[m], list(MSR).index(m)))
    done: list[str] = []
    spent = 0.0
    while True:
        alive = consistent({m: outcomes[m] for m in done}, table)
        if not alive or len(answers_of(alive)) == 1:
            break
        ev = {m: outcomes[m] for m in done}
        nxt = [m for m in order if m not in done and informative(m, alive, table, ev)
               and (budget is None or spent + costs[m] <= budget)]
        if not nxt:
            break
        done.append(nxt[0])
        spent += costs[nxt[0]]
    alive = consistent({m: outcomes[m] for m in done}, table)
    status = ("model_rejected" if not alive else "resolved_within_limits" if len(answers_of(alive)) == 1
              else "refusal")
    return {"executed": done, "cost": spent, "status": status,
            "answer": next(iter(answers_of(alive))) if status == "resolved_within_limits" else None}


def scenario_outcomes(doc: dict, noise: bool) -> tuple[dict, dict, float | None]:
    """Исходы открытых измерений входа сценария функциями реестра.

    noise=False — порог шума 0 (для данных без шума), True — объявленная полуширина из записи измерения.
    """
    recs = doc["records"]
    obs = {(r["variable"], r["observed_period"]["start"]): r["value"] for r in recs if r["type"] == "observation"}
    outcomes, costs = {}, {}
    for r in recs:
        if r["type"] != "measurement":
            continue
        costs[r["id"]] = r["cost"]["amount"]
        if r["availability"] != "available_public" or r.get("indicator") == "proxy":
            continue          # заместитель (P1) свидетельством не является
        spec = MSR[r["id"]]
        v0 = obs[(r["variable"], PERIODS["t0"][0])]
        v1 = obs[(r["variable"], PERIODS["t1"][0])]
        e = r["resolution"]["noise_halfwidth"] if noise else 0.0
        outcomes[r["id"]] = registry_outcomes(registry_change(spec, v0, v1), r["resolution"]["dead_zone"], e)
    budget = doc["case"]["budget"]["amount"] if doc["case"]["budget"] is not None else None
    return outcomes, costs, budget


def table_json() -> dict:
    return {h: {m: sorted(s) for m, s in row.items()} for h, row in implied_sets().items()}


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-table"]:
        write_table()
    elif sys.argv[1:] == ["--table"]:
        print(json.dumps(table_json(), ensure_ascii=False, indent=2))
    else:
        print(__doc__)
