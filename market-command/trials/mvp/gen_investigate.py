"""F4: синтетические окна с известной истиной в формате реальных (PROTOCOL.md, раздел 2).

Мир — объявленная модель `mc_model.declared` 0.3.0; в синтетическом снимке у пары меняются значения месяца
`end` (товар и вход), месяц `start` — реальный. Ожидаемый вердикт по правилам выводит `mc_devsim.mstar`
(независимая реализация W2 правил R1–R7, RP) по делу, которое испытатель строит сам: исходы по значениям снимка,
пороги и доступность — `mc_model/real_pairs.json`, бюджет 7, стоимости — `declared.MEASUREMENTS`, совместные
множества — объявленная таблица `mc_core/joint_table.json` (данные).
"""
from __future__ import annotations

import json
from functools import lru_cache

from mc_devsim import mstar
from mc_model import declared

from . import common

SETS = {"D": 600, "A": 400, "M": 100, "U": 150}
THRESHOLD_X = (-2.001, -1.999, -0.001, 0.0, 0.001, 1.999, 2.001)
DZ, NOISE, BUDGET = 1.0, 1.0, 7.0
MSR = {m["id"]: m for m in declared.MEASUREMENTS}
SNAP_FIRST, SNAP_LAST = "2021-01", "2026-10"


@lru_cache(maxsize=1)
def real_pairs() -> dict:
    return json.loads((common.ROOT / "mc_model" / "real_pairs.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def joint_union() -> dict:
    t = json.loads((common.ROOT / "mc_core" / "joint_table.json").read_text(encoding="utf-8"))
    out: dict = {}
    for fam in t["table"].values():
        for h, rows in fam.items():
            out.setdefault(h, set()).update(tuple(r) for r in rows)
    return {h: sorted(v) for h, v in out.items()}, t["variables"]


def outcome_set(x: float, d: float = DZ, e: float = NOISE) -> list[str]:
    """outcome_set_sign по CALC.md (своя запись): up — x+e > d; down — x−e < −d; flat — пересечение с [−d, d]."""
    s = []
    if x - e < -d:
        s.append("down")
    if x - e <= d and x + e >= -d:
        s.append("flat")
    if x + e > d:
        s.append("up")
    return s


def pct(v0: float, v1: float) -> float:
    return (v1 - v0) / v0 * 100


def _world(rng):
    while True:
        fam = rng.choice(declared.FAMILIES)
        p0 = {k: rng.uniform(lo, hi) for k, (lo, hi) in declared.RANGES[fam].items()}
        hyp = rng.choice(sorted(declared.HYPOTHESES))
        shocks = {s: rng.uniform(*declared.SHOCK_RANGES[s]) for s in declared.HYPOTHESES[hyp]}
        if not declared.valid(fam, p0, shocks):
            continue
        ob = declared.observables(fam, p0, shocks)
        if any(v <= 0 for pair in ob.values() for v in pair):
            continue
        ch = {"retail_price": pct(*ob["retail_price"]), "upstream_cost": pct(*ob["upstream_cost"]),
              "sales_volume": pct(*ob["sales_volume"]),
              "margin_share": ob["margin_share"][1] - ob["margin_share"][0]}
        return {"family": fam, "hypothesis": hyp, "shocks": shocks, "changes": ch,
                "true_answer": declared.true_answer(shocks)}


def _window(rng, series, pair, gap_max=24):
    out_v = series[pair["product"]]["values"]
    in_v = series[pair["input"]]["values"]
    allm = common.months_between(SNAP_FIRST, SNAP_LAST)
    for _ in range(1000):
        s = rng.choice(allm)
        ei = common.month_index(s) + rng.randint(1, gap_max)
        if ei > common.month_index(SNAP_LAST):
            continue
        e = common.month_of(ei)
        if all(m in v for m in (s, e) for v in (out_v, in_v)):
            return s, e
    raise RuntimeError("нет окна")


def _case(rng, series, sid):
    pairs = real_pairs()["pairs"]
    pair = rng.choice(pairs)
    start, end = _window(rng, series, pair)
    out0 = series[pair["product"]]["values"][start]
    in0 = series[pair["input"]]["values"][start]
    world = None
    if rng.random() < 0.2:
        xp = rng.choice(THRESHOLD_X)
        xc = -xp if rng.random() < 0.5 and xp != 0 else rng.uniform(-10, 10)
        if rng.random() < 0.5 and xp != 0:
            xc = -5.0 if xp > 0 else 5.0
        kind = "threshold"
    else:
        world = _world(rng)
        xp, xc = world["changes"]["retail_price"], world["changes"]["upstream_cost"]
        if rng.random() < 0.3:
            xc += rng.uniform(-3, 3)
        kind = "world"
    out1, in1 = round(out0 * (1 + xp / 100), 2), round(in0 * (1 + xc / 100), 2)
    if kind == "threshold" and xp == 0.0:
        out1 = out0
    replace = {pair["product"]: {end: out1}, pair["input"]: {end: in1}}
    case = {"pair_id": pair["id"], "start": start, "end": end, "available": [], "replace": replace,
            "world": world, "kind": kind}
    if sid == "M":
        which = rng.choice([(pair["product"], start), (pair["product"], end), (pair["input"], start),
                            (pair["input"], end)])
        case["replace"].setdefault(which[0], {})[which[1]] = None
        case["missing"] = list(which)
    return case


def generate(root: str, series: dict | None = None, sets=None, suffix: str = "") -> dict:
    series = series or common.read_snapshot()
    out = {}
    for sid in (sets or SETS):
        rows = []
        for i in range(SETS[sid]):
            rng = common.case_rng(root, "F4", sid + suffix, i)
            if sid == "U":
                c = _user_error(rng, i)
            else:
                c = _case(rng, series, sid)
                if sid == "A":
                    c["available_draw"] = rng.random()        # подмножество — по справке функции при прогоне
            c["id"] = f"F4:{sid}{suffix}:{i}"
            rows.append(c)
        out[sid] = rows
    return out


def _user_error(rng, i):
    good = {"pair_id": "bread_flour1", "start": "2021-10", "end": "2022-10", "available": []}
    kinds = [
        ("pair_id", "nope"), ("pair_id", ""), ("pair_id", None), ("pair_id", 5), ("start", "2019-01"),
        ("end", "2027-01"), ("start", "2021/10"), ("end", "2022-13"), ("start", ""), ("end", None),
        ("swap", None), ("same", None), ("available", ["everything"]), ("available", [None]),
        ("available", "sales_volume"), ("available", [1, 2]), ("available", None), ("start", 202110),
    ]
    k, v = kinds[i % len(kinds)]
    c = dict(good)
    if k == "swap":
        c.update(start="2022-10", end="2021-10")
    elif k == "same":
        c.update(start="2022-10", end="2022-10")
    else:
        c[k] = v
    return {**c, "kind": "user_error", "error": k, "replace": {}, "world": None}


# ---------------------------------------------------------------- ожидаемый вердикт (независимый вывод)

def expected_case_doc(xp: float, xc: float, available_public: tuple = ()) -> dict:
    """Дело окна для mc_devsim.mstar.derive (режим spec): цена и заместитель выполнены, объём и маржа — нет."""
    J, variables = joint_union()
    q = declared.QUESTION
    cls_hyps = [h for a in q["answers"] for h in a["hypothesis_ids"]]
    hyps = []
    for h in cls_hyps:
        rows = J[h]
        imps = [{"variable": v, "predicted": sorted({r[i] for r in rows})} for i, v in enumerate(variables)]
        hyps.append({"type": "hypothesis", "id": h, "implications": imps,
                     "joint_implications": {"variables": variables, "allowed": [list(r) for r in rows]}})
    real = real_pairs()

    def msr(mid, status, labels=None):
        m = MSR[mid]
        avail = real["availability"][mid]
        if mid in available_public:
            avail = "available_public"
        rec = {"type": "measurement", "id": mid, "variable": m["variable"], "status": status,
               "availability": avail, "cost": {"amount": m["cost"]},
               "resolution": {"type": "sign", "outcomes": ["down", "flat", "up"]},
               "outcome": {"labels": labels} if labels is not None else None}
        if real.get("indicators", {}).get(mid) == "proxy":
            rec["indicator"] = "proxy"
        return rec

    recs = [msr("msr_retail_price", "executed", outcome_set(xp)),
            msr("msr_upstream_cost", "executed", outcome_set(xc)),
            msr("msr_sales_volume", "candidate"), msr("msr_margin_share", "candidate")] + hyps
    return {"case": {"questions": [q], "budget": {"amount": BUDGET}}, "records": recs}


def expected_verdict(xp: float, xc: float) -> dict:
    d = mstar.derive(expected_case_doc(xp, xc), "spec")
    return {"status": d["status"], "stop": d["stop"], "M_star": d["M_star"], "C": len(d["C"]),
            "retail_labels": outcome_set(xp)}


def would_resolve(world: dict, xp: float) -> dict:
    """Справочно (F4-7): если получить объём и маржу без шума по истинному миру — определится ли ответ верно."""
    J, variables = joint_union()
    labels = {"retail_price": set(outcome_set(xp)),
              "sales_volume": set(outcome_set(world["changes"]["sales_volume"], 1.0, 0.0)),
              "margin_share": set(outcome_set(world["changes"]["margin_share"], 0.005, 0.0))}
    q = declared.QUESTION
    cls = {h: a["label"] for a in q["answers"] for h in a["hypothesis_ids"]}
    idx = {v: i for i, v in enumerate(variables)}
    alive = [h for h in cls if any(all(r[idx[v]] in s for v, s in labels.items()) for r in J[h])]
    ans = {cls[h] for h in alive}
    return {"determinate": len(ans) == 1, "answer": next(iter(ans)) if len(ans) == 1 else None,
            "correct": len(ans) == 1 and next(iter(ans)) == world["true_answer"], "alive": len(alive)}
