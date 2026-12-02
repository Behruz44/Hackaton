"""F3: миры с заданной асимметрией переноса и без неё в формате снимка (PROTOCOL.md, раздел 1).

Пара «хлеб ← мука 1 сорта» (ряды каталога bread_first ← flour_first), 70 месяцев 2021-01…2026-10. Уровни
начинаются с реальных значений первого месяца; значения пишутся в CSV с двумя знаками — эталон и продукт
считают по одним и тем же числам снимка.
"""
from __future__ import annotations

import math

from . import common

OUTPUT_PRODUCT = "Хлеб пшеничный из муки 1-го сорта"
INPUT_PRODUCT = "Мука пшеничная первого сорта"
OUTPUT_ID, INPUT_ID = "bread_first", "flour_first"
FIRST, LAST = "2021-01", "2026-10"
MONTHS = common.months_between(FIRST, LAST)
N = len(MONTHS)
BURN = 12

W4 = (0.4, 0.3, 0.2, 0.1)
MU_C, PHI_C, SIG_C = 0.012, 0.2, 0.025
A0, SIG_E = 0.003, 0.020

# набор -> (b⁺ по лагам, b⁻ по лагам, ρ, σ_e, особенность)
WORLDS = {
    "N1": (tuple(0.8 * w for w in W4), tuple(0.8 * w for w in W4), 0.0, SIG_E, None),
    "N2": (tuple(0.8 * w for w in W4), tuple(0.8 * w for w in W4), 0.3, SIG_E, None),
    "N3": (tuple(0.8 * w for w in W4), tuple(0.8 * w for w in W4), 0.5, SIG_E, None),
    "S1": (tuple(0.8 * w for w in (0.2, 0.15, 0.15, 0.1, 0.15, 0.15, 0.1)),
           tuple(0.8 * w for w in (0.2, 0.15, 0.15, 0.1, 0.15, 0.15, 0.1)), 0.3, SIG_E, None),
    "S2": (tuple(0.8 * w for w in W4), tuple(0.8 * w for w in W4), 0.3, SIG_E, "common_factor"),
    "S3": (tuple(0.8 * w for w in W4), tuple(0.8 * w for w in W4), 0.3, SIG_E, "heteroskedastic"),
    "P1": (tuple(1.0 * w for w in W4), (0.0, 0.0, 0.0, 0.0), 0.3, SIG_E, None),
    "P2": (tuple(1.0 * w for w in W4), tuple(0.5 * w for w in W4), 0.3, SIG_E, None),
    "P3": (tuple(1.0 * w for w in W4), (0.0, 0.0, 0.0, 0.0), 0.3, 0.010, None),
    "P4": ((0.6, 0.3, 0.1, 0.0), (0.0, 0.1, 0.3, 0.6), 0.3, SIG_E, None),
}
SIZES = {"N1": 400, "N2": 400, "N3": 400, "S1": 150, "S2": 150, "S3": 150, "P1": 300, "P2": 200, "P3": 200,
         "P4": 150}
ROLE = {"N1": "null", "N2": "null", "N3": "null", "P1": "power"}


def start_levels(series: dict) -> tuple[float, float]:
    return series[OUTPUT_PRODUCT]["values"][FIRST], series[INPUT_PRODUCT]["values"][FIRST]


def _ar(rng, n, phi, sd):
    """Стационарный AR(1) длины n с маргинальным ст. откл. sd."""
    x = rng.gauss(0.0, sd)
    out = []
    s = sd * math.sqrt(1 - phi * phi)
    for _ in range(n):
        out.append(x)
        x = phi * x + rng.gauss(0.0, s)
    return out


def world(set_id: str, rng, levels: tuple[float, float]) -> dict:
    bup, bdn, rho, sig_e, special = WORLDS[set_id]
    L = len(bup)
    T = N + BURN                      # индекс 0..T−1; месяц снимка t ↔ индекс BURN + t
    u = _ar(rng, T, PHI_C, SIG_C)
    f = _ar(rng, T, 0.5, 0.01) if special == "common_factor" else [0.0] * T
    dc = [MU_C + u[i] + f[i] for i in range(T)]
    base_sd = [1.0] * T
    if special == "heteroskedastic":
        raw = [0.5 + 25 * abs(dc[i]) for i in range(T)]
        mean = sum(raw[BURN:]) / (T - BURN)
        base_sd = [r / mean for r in raw]
    dp = [0.0] * T
    e_prev = rng.gauss(0.0, sig_e * base_sd[0])
    for i in range(T):
        innov = rng.gauss(0.0, sig_e * base_sd[i] * math.sqrt(1 - rho * rho))
        e = rho * e_prev + innov if i > 0 else e_prev
        e_prev = e
        pt = 0.0
        for k in range(L):
            j = i - k
            if j < 0:
                continue
            pt += bup[k] * max(dc[j], 0.0) + bdn[k] * min(dc[j], 0.0)
        dp[i] = A0 + pt + (1.5 * f[i] if special == "common_factor" else 0.0) + e
    lo, li = math.log(levels[0]), math.log(levels[1])
    out_p, in_p = [], []
    for t in range(N):
        i = BURN + t
        if t > 0:
            lo += dp[i]
            li += dc[i]
        out_p.append(round(math.exp(lo), 2))
        in_p.append(round(math.exp(li), 2))
    return {"months": MONTHS, "output_price": out_p, "input_price": in_p,
            "truth": {"set": set_id, "b_up": list(bup), "b_down": list(bdn), "rho": rho, "sigma_e": sig_e,
                      "special": special, "asymmetry": sum(bup) - sum(bdn)}}


def generate(root: str, series: dict, sets=None, start: int = 0, stop: int | None = None, suffix: str = "") -> dict:
    """{набор: [случай]}; случай i набора S — свой генератор (раздел 0)."""
    levels = start_levels(series)
    out = {}
    for sid in (sets or SIZES):
        n = SIZES[sid]
        rows = []
        for i in range(start, min(n, stop) if stop is not None else n):
            rng = common.case_rng(root, "F3", sid + suffix, i)
            w = world(sid, rng, levels)
            w["id"] = f"F3:{sid}:{i}"
            rows.append(w)
        out[sid] = rows
    return out


def as_ref_pair(case: dict, pair_id: str = "bread_flour1") -> dict:
    return {"pair_id": pair_id, "months": case["months"], "output_price": case["output_price"],
            "input_price": case["input_price"]}


def csv_replace(case: dict) -> dict:
    return {OUTPUT_PRODUCT: dict(zip(case["months"], case["output_price"])),
            INPUT_PRODUCT: dict(zip(case["months"], case["input_price"]))}


# ---------------------------------------------------------------- наборы с точной истиной: R, U, G, W

R_SIZE = {"len": 100, "down": 100, "gap": 100, "col": 20}
U_SIZE = 100
W_STARTS = ("2021-01", "2021-07", "2022-01", "2022-07")
W_ENDS = ("2025-10", "2026-04", "2026-10")


def _series_from_dc(rng, levels, dc_list, bup=W4, bdn=W4, cpt=0.8, rho=0.3, sig=SIG_E):
    """Ряды по заданным приростам входа dc[1..N−1] (dc[0] не используется) и симметричному переносу."""
    n = len(dc_list)
    e_prev = rng.gauss(0.0, sig)
    lo, li = math.log(levels[0]), math.log(levels[1])
    out_p, in_p = [round(levels[0], 2)], [round(levels[1], 2)]
    for t in range(1, n):
        e = rho * e_prev + rng.gauss(0.0, sig * math.sqrt(1 - rho * rho))
        e_prev = e
        pt = sum(cpt * bup[k] * max(dc_list[t - k], 0.0) + cpt * bdn[k] * min(dc_list[t - k], 0.0)
                 for k in range(len(bup)) if t - k >= 1)
        lo += A0 + pt + e
        li += dc_list[t]
        out_p.append(round(math.exp(lo), 2))
        in_p.append(round(math.exp(li), 2))
    return out_p, in_p


def r_case(rng, kind: str, levels) -> dict:
    case = {"start": FIRST, "end": LAST, "remove": {}}
    if kind == "len":
        w = world("N2", rng, levels)
        n_used = rng.randint(30, 45)
        nw = n_used + 4
        s = rng.randint(0, N - nw)
        case.update(start=MONTHS[s], end=MONTHS[s + nw - 1])
        out_p, in_p = w["output_price"], w["input_price"]
    elif kind == "down":
        d = rng.choice((10, 11, 12, 13, 14))
        usable = list(range(4, N))
        downs = set(rng.sample(usable, d))
        rest = [t for t in usable if t not in downs]
        ups = set(rng.sample(rest, 30))
        dc = [0.0] * N
        for t in range(1, N):
            if t in downs:
                dc[t] = -rng.uniform(0.01, 0.05)
            elif t in ups:
                dc[t] = rng.uniform(0.008, 0.05)
            else:
                dc[t] = rng.uniform(-0.003, 0.003)
        out_p, in_p = _series_from_dc(rng, levels, dc)
        case["designed_down"] = d
    elif kind == "gap":
        w = world("N2", rng, levels)
        out_p, in_p = list(w["output_price"]), list(w["input_price"])
        k = rng.randint(1, 8)
        cells = rng.sample([(which, t) for which in ("out", "in") for t in range(1, N - 1)], k)
        for which, t in cells:
            (out_p if which == "out" else in_p)[t] = None
        case["removed"] = sorted([which, MONTHS[t]] for which, t in cells)
    else:  # col: чередование роста и снижения одной величины — вырожденная матрица §7.3
        a = rng.uniform(0.01, 0.05)
        ph = rng.randint(0, 1)
        dc = [0.0] + [a if (t + ph) % 2 == 0 else -a for t in range(1, N)]
        out_p, in_p = _series_from_dc(rng, levels, dc)
    case.update(months=MONTHS, output_price=out_p, input_price=in_p, kind=kind)
    return case


def generate_r(root: str, series: dict, suffix: str = "") -> list[dict]:
    levels = start_levels(series)
    out, i = [], 0
    for kind, n in R_SIZE.items():
        for _ in range(n):
            rng = common.case_rng(root, "F3", "R" + suffix, i)
            c = r_case(rng, kind, levels)
            c["id"] = f"F3:R:{i}"
            out.append(c)
            i += 1
    return out


def generate_u(root: str) -> list[dict]:
    kinds = [
        ("input_id", "nope"), ("input_id", ""), ("input_id", None), ("input_id", 7), ("output_id", "bread"),
        ("output_id", None), ("start", "2021/01"), ("start", "2021-1"), ("start", "21-01"), ("end", "2026-13"),
        ("end", "2026-00"), ("start", ""), ("end", None), ("start", 202101), ("reversed", None),
        ("start", "2020-12"), ("end", "2026-11"), ("end", "2027-01"), ("start", "1999-01"),
    ]
    out = []
    for i in range(U_SIZE):
        k, v = kinds[i % len(kinds)]
        c = {"input_id": "flour_first", "output_id": "bread_first", "start": "2021-01", "end": "2026-10"}
        if k == "reversed":
            c.update(start="2026-10", end="2021-01")
        else:
            c[k] = v
        out.append({"id": f"F3:U:{i}", "call": c, "kind": k})
    return out


def family_pairs(series: dict, start: str, end: str, override: dict | None = None) -> list[dict]:
    """7 объявленных пар (порядок mc_model/real_pairs.json) на окне; override — значения товаров синтетики."""
    import json as _json
    rp = _json.loads((common.ROOT / "mc_model" / "real_pairs.json").read_text(encoding="utf-8"))
    months = common.months_between(start, end)

    def vals(name):
        if override and name in override:
            src = override[name]
        else:
            src = series[name]["values"]
        return [src.get(m) for m in months]

    return [{"pair_id": p["id"], "months": months, "output_price": vals(p["product"]),
             "input_price": vals(p["input"])} for p in rp["pairs"]]
