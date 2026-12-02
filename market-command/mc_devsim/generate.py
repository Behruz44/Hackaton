"""Генератор учебного набора (только объявленные семейства, истина открыта).

    python -m mc_devsim.generate --seed <зерно> --n <число> --out <каталог>

Пишет <каталог>/inputs/<id>.json (вход ядра, mc_model.scenario.build_input), <каталог>/truth/<id>.json
(файл истины, формат mc_model/README.md с дополнительными полями) и <каталог>/MANIFEST.json. Доли слоёв, шума, доступности и бюджета —
mc_devsim/DESIGN.md; меняются только вместе с версией устройства.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import random
import sys
from pathlib import Path

from mc_contracts.validate import validate
from mc_model.declared import FAMILIES, HYPOTHESES, MEASUREMENTS, RANGES, SHOCK_RANGES, observables, true_answer, valid
from mc_contracts.hashing import content_hash
from mc_model.scenario import build_input

from . import oracle
from .manifest import manifest

DESIGN_VERSION = "devsim-0.4.0"
# Ячейки «слой:под-слой» с точными квотами (DESIGN.md). Первая ячейка получает остаток округления.
STRATA = (("in_family:with_down", 0.30), ("in_family:up_only", 0.20), ("in_family:none", 0.10),
          ("in_family:real_profile", 0.10), ("out_of_model:out_of_range", 0.075),
          ("out_of_model:params_out_of_range", 0.075), ("contradiction:planted", 0.15))
UP_ONLY = sorted(h for h, s in HYPOTHESES.items() if s and all(x.endswith("_up") for x in s))
WITH_DOWN = sorted(h for h, s in HYPOTHESES.items() if any(x.endswith("_down") for x in s))
PROXY_IN_REAL_PROFILE = ("msr_upstream_cost",)   # контракты 0.3.0, P1: издержки — показатель-заместитель
REAL_PROFILE = {"msr_retail_price": "available_public", "msr_upstream_cost": "available_public",
                "msr_sales_volume": "requires_request", "msr_margin_share": "requires_request"}
TINY_SHARE = (0.05, 0.8)       # малый шок: доля нижней границы SHOCK_RANGES
HUGE = {"cost_up": (0.5, 1.0), "cost_down": (0.45, 0.8), "demand_up": (0.5, 1.0), "demand_down": (0.45, 0.8),
        "conduct_up": (0.55, 0.95), "conduct_down": (0.55, 0.95)}
WIDE_RANGES = {   # области параметров t0 для params_out_of_range: значение берётся вне RANGES, внутри этих границ
    "fam_linear_conduct": {"a": (50.0, 200.0), "b": (0.1, 5.0), "c": (5.0, 70.0), "theta": (0.0, 0.9)},
    "fam_ces": {"A": (100.0, 8000.0), "eps": (1.1, 8.0), "c": (5.0, 70.0), "theta": (0.0, 0.9)},
}
CONTRADICTION_BUDGETS = (15.0, None)
NOISE_LEVELS = ((0, 0.40), (1, 0.30), (2, 0.30))
AVAILABILITY_P = (("available_public", 0.60), ("requires_request", 0.15), ("requires_audit", 0.10),
                  ("unavailable", 0.15))
MISSING_P = 0.10
BUDGETS = (2.0, 5.0, 7.0, 8.0, 10.0, 15.0, None)
HALFWIDTHS = {"pct_change": (0.5, 1.0, 2.0), "difference": (0.0025, 0.005, 0.01)}
LEVEL1_SHRINK = 0.999
TAMPER_DELTA = (0.5, 5.0)
MSR = {m["id"]: m for m in MEASUREMENTS}


def quotas(n: int, shares) -> list:
    """Точные квоты: round(n * доля) для всех слоёв, кроме первого; первый получает остаток."""
    counts = {k: round(n * s) for k, s in shares[1:]}
    counts[shares[0][0]] = n - sum(counts.values())
    return [k for k, _ in shares for _ in range(counts[k])]


def assignments(seed: int, n: int, cells=STRATA) -> list[tuple[str, int]]:
    """Ячейка «слой:под-слой» и уровень шума каждого сценария: точные квоты ячеек (quotas), затем квоты уровней
    шума внутри каждой ячейки (round Python, остаток — уровню 0), затем перемешивание по зерну.
    cells — таблица ячеек; по умолчанию STRATA (учебный набор devsim-0.4.0)."""
    rng = random.Random(f"assign:{seed}")
    strata = quotas(n, cells)
    pairs = []
    for name, _ in cells:
        k = strata.count(name)
        pairs += [(name, lvl) for lvl in quotas(k, NOISE_LEVELS)]
    rng.shuffle(pairs)
    return pairs


def scenario_rng(seed: int, index: int) -> random.Random:
    return random.Random(int(hashlib.sha256(f"{seed}:{index}".encode()).hexdigest(), 16))


def _pick(rng: random.Random, weighted) -> str:
    u, acc = rng.random(), 0.0
    for k, p in weighted:
        acc += p
        if u < acc:
            return k
    return weighted[-1][0]


def _t1_for_change(spec: dict, v0: float, x: float) -> float:
    """Значение t1, при котором изменение реестра равно x."""
    return v0 * (1.0 + x / 100.0) if spec["change"] == "pct_change" else v0 + x


def _outside(rng: random.Random, lo: float, hi: float, wlo: float, whi: float) -> float:
    """Равномерно из [wlo, lo) ∪ (hi, whi] пропорционально длинам кусков."""
    left, right = max(0.0, lo - wlo), max(0.0, whi - hi)
    u = rng.uniform(0.0, left + right)
    return wlo + u if u < left else hi + (u - left) + 1e-9


def _shocks_in_range(rng, hyp):
    return {s: rng.uniform(*SHOCK_RANGES[s]) for s in HYPOTHESES[hyp]}


def _shocks_out_of_range(rng, hyp):
    out = {}
    for s in HYPOTHESES[hyp]:
        if rng.random() < 0.5:
            out[s] = rng.uniform(*TINY_SHARE) * SHOCK_RANGES[s][0]
        else:
            out[s] = rng.uniform(*HUGE[s])
    return out


def _params_out_of_range(rng, family):
    names = list(RANGES[family])
    outside = [n for n in names if rng.random() < 0.5] or [rng.choice(names)]
    p0 = {}
    for n in names:
        lo, hi = RANGES[family][n]
        p0[n] = _outside(rng, lo, hi, *WIDE_RANGES[family][n]) if n in outside else rng.uniform(lo, hi)
    return p0


def _world(rng: random.Random, stratum: str, sub: str):
    """Семейство, параметры t0, гипотеза-механизм и шоки; мир вне области функций модели разыгрывается заново."""
    for _ in range(10000):
        family = rng.choice(FAMILIES)
        p0 = {k: rng.uniform(*r) for k, r in RANGES[family].items()}
        if sub == "none":
            hyp = "hyp_none"
        elif sub == "up_only":
            hyp = rng.choice(UP_ONLY)
        elif sub == "with_down":
            hyp = rng.choice(WITH_DOWN)
        else:
            hyp = rng.choice(sorted(HYPOTHESES))
        if sub == "out_of_range":
            if hyp == "hyp_none":
                continue
            shocks = _shocks_out_of_range(rng, hyp)
        else:
            shocks = _shocks_in_range(rng, hyp)
        if sub == "params_out_of_range":
            p0 = _params_out_of_range(rng, family)
        if not valid(family, p0, shocks):
            continue
        values = observables(family, p0, shocks)
        if all(v0 > 0 and v1 > 0 for k, (v0, v1) in values.items() if k != "margin_share"):
            return family, p0, hyp, shocks, values
    raise RuntimeError("не удалось разыграть мир")


def generate_one(seed: int, index: int, cell: str, noise_level: int, sid: str | None = None) -> tuple[dict, dict]:
    """Вход и истина сценария. sid — идентификатор сценария; по умолчанию dev_<зерно>_<номер> (учебный набор).
    Финальный набор передаёт непрозрачный идентификатор (mc_devsim.final_set): по нему нельзя узнать ни зерно,
    ни набор, ни номер. Мир зависит только от (seed, index, cell, noise_level), не от sid."""
    rng = scenario_rng(seed, index)
    sid = sid or f"dev_{seed}_{index:05d}"
    stratum, sub = cell.split(":")
    family, p0, hyp, shocks, values = _world(rng, stratum, sub)

    availability = {m: _pick(rng, AVAILABILITY_P) for m in MSR}
    missing = sorted(m for m in MSR if rng.random() < MISSING_P)
    budget = rng.choice(BUDGETS)
    if sub == "real_profile":
        availability, missing = dict(REAL_PROFILE), []
    if stratum == "contradiction":
        budget = rng.choice(CONTRADICTION_BUDGETS)
    halfwidth = {m: (0.0 if noise_level == 0 else rng.choice(HALFWIDTHS[MSR[m]["change"]])) for m in MSR}
    if stratum == "contradiction":
        # противоречие выразимо только исходом flat у издержек и объёма (DESIGN.md): полуширина не больше порога
        halfwidth = {m: (0.0 if noise_level == 0 else rng.choice(
            [e for e in HALFWIDTHS[MSR[m]["change"]] if e <= MSR[m]["dead_zone"]])) for m in MSR}

    true_change = {m: oracle.registry_change(MSR[m], *values[MSR[m]["variable"]]) for m in MSR}
    noise = {}
    for m in MSR:
        e = halfwidth[m]
        if noise_level == 0:
            noise[m] = 0.0
        elif noise_level == 1:
            noise[m] = rng.uniform(-LEVEL1_SHRINK * e, LEVEL1_SHRINK * e)
        else:
            noise[m] = rng.gauss(0.0, e / 2.0)
    clean_change = dict(true_change)
    noisy_change = {m: true_change[m] + noise[m] for m in MSR}

    for m in missing:
        availability[m] = "unavailable"
    planted = None
    if stratum == "contradiction":
        def out_for(m, x, e):
            v0 = values[MSR[m]["variable"]][0]
            return oracle.registry_outcomes(oracle.registry_change(MSR[m], v0, _t1_for_change(MSR[m], v0, x)),
                                            MSR[m]["dead_zone"], e)
        planted, availability = _plant(rng, availability, missing, halfwidth, clean_change, noisy_change, budget,
                                       out_for)
        for m, x in planted["changes"].items():
            clean_change[m] = x
            noisy_change[m] = x

    observed = {}
    for m, spec in MSR.items():
        v0 = values[spec["variable"]][0]
        observed[spec["variable"]] = (v0, _t1_for_change(spec, v0, noisy_change[m]))
    doc = build_input(sid, observed, availability, halfwidth, budget)
    proxies = PROXY_IN_REAL_PROFILE if sub == "real_profile" else ()
    for r in doc["records"]:
        if r["type"] == "measurement" and r["id"] in proxies:
            r["indicator"] = "proxy"
            r["content_hash"] = content_hash(r)

    costs = {m: spec["cost"] for m, spec in MSR.items()}
    clean_out = {m: oracle.registry_outcomes(
        oracle.registry_change(MSR[m], observed[MSR[m]["variable"]][0],
                               _t1_for_change(MSR[m], observed[MSR[m]["variable"]][0], clean_change[m])),
        MSR[m]["dead_zone"], 0.0) for m in MSR if availability[m] == "available_public" and m not in proxies}
    orc = oracle.with_truth(oracle.analyse(clean_out, costs, budget), true_answer(shocks))
    # достижимость при полной информации: исходы всех четырёх измерений без шума (как будто все открыты)
    all_out = {m: oracle.registry_outcomes(
        oracle.registry_change(MSR[m], observed[MSR[m]["variable"]][0],
                               _t1_for_change(MSR[m], observed[MSR[m]["variable"]][0], clean_change[m])),
        MSR[m]["dead_zone"], 0.0) for m in MSR}
    cons_all = oracle.consistent(all_out)
    orc["consistent_all_measurements"] = cons_all
    orc["null_indistinguishable"] = all(v == frozenset({"flat"}) for v in all_out.values())
    orc["attainable_full_information"] = bool(cons_all) and len(oracle.answers_of(cons_all)) == 1
    noisy_out, _, _ = oracle.scenario_outcomes(doc, noise=True)
    in_family = stratum != "out_of_model"
    truth = {
        "scenario_id": sid,
        "question_id": "q_conduct",
        "in_declared_family": in_family,
        "family": family,
        "shocks": shocks,
        "true_answer": true_answer(shocks),
        "noise_level": noise_level,
        "stratum": stratum,
        "substratum": sub,
        "alarm_expected": stratum in ("out_of_model", "contradiction"),
        "oracle": orc,
        "hypothesis": hyp,
        "params_t0": p0,
        "availability": availability,
        "proxy_measurements": list(proxies),
        "missing": missing,
        "budget": budget,
        "noise_halfwidth": halfwidth,
        "noise_applied": noise,
        "true_change": true_change,
        "planted_contradiction": planted,
        "outcomes_clean": {m: sorted(v) for m, v in clean_out.items()},
        "outcomes_all_clean": {m: sorted(v) for m, v in all_out.items()},
        "outcomes_declared_noise": {m: sorted(v) for m, v in noisy_out.items()},
        "outside_declared_halfwidth": sorted(m for m in MSR if abs(noise[m]) > halfwidth[m]),
        "design_version": DESIGN_VERSION,
        "generator_seed": seed,
        "index": index,
    }
    return doc, truth


def _plant(rng, availability, missing, halfwidth, clean_change, noisy_change, budget, out_for):
    """Подложить противоречие (DESIGN.md, «Подложенное противоречие»): все четыре измерения открыты, исходы
    подменяются на вектор, который не допускает ни одна гипотеза; из таких векторов берётся случайный среди тех,
    что требуют наименьшего числа подмен."""
    costs = {m: spec["cost"] for m, spec in MSR.items()}
    avail = {m: "available_public" for m in MSR}
    clean_now = {m: out_for(m, clean_change[m], 0.0) for m in MSR}
    vectors = [dict(zip(MSR, v)) for v in itertools.product(oracle.OUTCOMES, repeat=len(MSR))]
    vectors = [v for v in vectors if not oracle.consistent({m: {o} for m, o in v.items()})]
    rng.shuffle(vectors)
    vectors.sort(key=lambda v: sum(1 for m, o in v.items() if clean_now[m] != {o}))
    for v in vectors:
        changes = {}
        for m, o in v.items():
            if clean_now[m] == {o} and out_for(m, noisy_change[m], halfwidth[m]) == {o}:
                continue
            d, e = MSR[m]["dead_zone"], halfwidth[m]
            if o == "flat":
                if e > d:
                    break
                changes[m] = 0.0
            else:
                changes[m] = (1 if o == "up" else -1) * (d + e + rng.uniform(*TAMPER_DELTA) * d)
        else:
            clean = dict(clean_change, **changes)
            noisy = dict(noisy_change, **changes)
            noisy_out = {k: out_for(k, noisy[k], halfwidth[k]) for k in MSR}
            clean_out = {k: out_for(k, clean[k], 0.0) for k in MSR}
            if oracle.consistent(noisy_out) or not oracle.analyse(clean_out, costs, budget)["alarm_detectable"]:
                continue
            return {"measurements": sorted(changes), "target": v, "changes": changes,
                    "was_missing": sorted(set(missing) & set(changes)),
                    "availability_before": availability}, avail
    raise RuntimeError("противоречие не подложено")


def dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def generate(seed: int, n: int, out: Path, check: bool = True) -> dict:
    inputs, truths = out / "inputs", out / "truth"
    if any(inputs.glob("*.json")) or any(truths.glob("*.json")):
        raise SystemExit(f"каталог {out} уже содержит сценарии: генерация только в пустой каталог")
    inputs.mkdir(parents=True, exist_ok=True)
    truths.mkdir(parents=True, exist_ok=True)
    plan = assignments(seed, n)
    failed = []
    for i, (cell, lvl) in enumerate(plan):
        doc, truth = generate_one(seed, i, cell, lvl)
        if check:
            issues = validate(doc)
            if issues:
                failed.append({"scenario_id": truth["scenario_id"], "issues": [str(x) for x in issues]})
        sid = truth["scenario_id"]
        (inputs / f"{sid}.json").write_text(dump(doc), encoding="utf-8")
        (truths / f"{sid}.json").write_text(dump(truth), encoding="utf-8")
    if failed:
        raise SystemExit(f"вход не прошёл валидатор: {failed[:3]}")
    man = manifest(out, seed)
    (out / "MANIFEST.json").write_text(dump(man), encoding="utf-8")
    return man


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    generate(a.seed, a.n, Path(a.out))
    print(f"сгенерировано сценариев: {a.n}, зерно {a.seed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
