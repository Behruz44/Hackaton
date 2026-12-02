"""Открытый генератор миров бенчмарка скрининга переноса издержек (W2; код W9 не читан).

    python -m mc_devsim.screening.worlds --seed <зерно> --out <каталог> [--scale 1.0]

Каждый файл <каталог>/inputs/<семейство>.json — вход `mc_screen.input/0.1` с семью независимыми парами
(одно семейство в смысле поправки Холма); <каталог>/truth/<семейство>.json — истина по каждой паре.
Ряды синтетические (`synthetic: true`), месячные, в уровнях цен. Устройство — mc_devsim/screening/DESIGN.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from pathlib import Path

VERSION = "w2-screen-open-0.1.0"
PAIRS = 7
START = (2012, 1)

# тип мира: (нулевой?, число семейств при scale = 1)
TYPES = {
    "null_linear": (True, 60), "null_meas_noise": (True, 60), "null_trend": (True, 60),
    "null_season": (True, 60), "null_regime": (True, 60), "null_nonlinear": (True, 60),
    "null_few_down": (True, 60), "null_missing": (True, 60), "null_long": (True, 60),
    "alt_mag_small": (False, 40), "alt_mag_medium": (False, 40), "alt_mag_large": (False, 40),
    "alt_speed": (False, 40), "alt_mag_medium_noisy": (False, 40),
}
EFFECT = {"alt_mag_small": 0.15, "alt_mag_medium": 0.3, "alt_mag_large": 0.6, "alt_mag_medium_noisy": 0.3}


def months(n: int) -> list[str]:
    y, m = START
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def lag_profile(rng, total: float, max_lag: int) -> list[float]:
    w = [rng.random() + 0.2 for _ in range(max_lag + 1)]
    s = sum(w)
    return [total * x / s for x in w]


def pair_world(rng: random.Random, kind: str) -> tuple[dict, dict]:
    long = kind == "null_long"
    n = rng.randint(155, 165) if long else rng.randint(58, 70)
    mu = rng.uniform(-0.002, 0.004)
    sc = rng.uniform(0.02, 0.06)
    sp = rng.uniform(0.005, 0.02)
    beta = rng.uniform(0.3, 0.9)
    max_lag = rng.randint(0, 4)
    if kind == "null_trend":
        mu = rng.uniform(0.008, 0.02)
    if kind == "null_few_down":
        mu, sc = rng.uniform(0.02, 0.03), rng.uniform(0.015, 0.025)
    b_up = lag_profile(rng, beta, max_lag)
    b_down = list(b_up)
    effect = 0.0
    if kind in EFFECT:
        effect = EFFECT[kind]
        b_up = [b * (beta + effect / 2) / beta for b in b_up]
        b_down = [b * (beta - effect / 2) / beta for b in b_down]
    if kind == "alt_speed":
        # рост переносится на лагах 0–1, снижение — на лагах 2–5 (часть за пределами K = 3), сумма равна
        b_up = lag_profile(rng, beta, 1) + [0.0] * 4
        tail = lag_profile(rng, beta, 3)
        b_down = [0.0, 0.0] + tail
    if kind == "alt_mag_medium_noisy":
        sp = rng.uniform(0.02, 0.04)
    L = max(len(b_up), len(b_down))
    b_up += [0.0] * (L - len(b_up))
    b_down += [0.0] * (L - len(b_down))
    burn = L + 2
    dc = [mu + sc * rng.gauss(0, 1) for _ in range(n + burn)]
    a = mu * (1 - beta) if kind == "null_trend" else 0.0
    gamma = rng.uniform(4.0, 10.0) if kind == "null_nonlinear" else 0.0
    dp = []
    for t in range(n + burn):
        s = a + sp * rng.gauss(0, 1)
        for k in range(L):
            if t - k < 0:
                continue
            x = dc[t - k]
            if gamma:
                # симметричный нелинейный перенос: g(x) = x(1 + γ|x|), нечётная функция
                s += b_up[k] * x * (1 + gamma * abs(x))
            else:
                s += (b_up[k] if x > 0 else b_down[k]) * x
        dp.append(s)
    lc, lp = [math.log(rng.uniform(50, 200))], [math.log(rng.uniform(100, 400))]
    for t in range(1, n + burn):
        lc.append(lc[-1] + dc[t])
        lp.append(lp[-1] + dp[t])
    lc, lp = lc[burn:], lp[burn:]
    season = regime = None
    if kind == "null_season":
        amp_p, amp_c, ph = rng.uniform(0.02, 0.05), rng.uniform(0.02, 0.05), rng.uniform(0, 2 * math.pi)
        lp = [v + amp_p * math.sin(2 * math.pi * t / 12 + ph) for t, v in enumerate(lp)]
        lc = [v + amp_c * math.sin(2 * math.pi * t / 12 + ph + rng.uniform(-1, 1)) for t, v in enumerate(lc)]
        season = {"amp_output": amp_p, "amp_input": amp_c}
    if kind == "null_regime":
        at, jump = rng.randint(n // 4, 3 * n // 4), rng.choice([-1, 1]) * rng.uniform(0.05, 0.15)
        lp = [v + (jump if t >= at else 0.0) for t, v in enumerate(lp)]
        regime = {"month_index": at, "jump_log": jump}
    noise = 0.0
    if kind == "null_meas_noise":
        noise = rng.uniform(0.01, 0.03)
        lp = [v + noise * rng.gauss(0, 1) for v in lp]
        lc = [v + noise * rng.gauss(0, 1) for v in lc]
    out_p = [round(math.exp(v), 4) for v in lp]
    in_p = [round(math.exp(v), 4) for v in lc]
    missing = 0
    if kind == "null_missing":
        share = rng.uniform(0.05, 0.15)
        for t in range(n):
            if rng.random() < share:
                (out_p if rng.random() < 0.5 else in_p)[t] = None
                missing += 1
    truth = {"kind": kind, "null": TYPES[kind][0], "n_months": n, "drift": mu, "sd_input": sc, "sd_output_noise": sp,
             "beta": beta, "b_up": b_up, "b_down": b_down, "cpt_up_true": sum(b_up), "cpt_down_true": sum(b_down),
             "effect_cpt_up_minus_down": sum(b_up) - sum(b_down), "effect_within_K3": sum(b_up[:4]) - sum(b_down[:4]),
             "nonlinear_gamma": gamma or None, "season": season, "regime": regime, "measurement_noise_sd": noise or None,
             "missing_values": missing}
    return {"months": months(n), "output_price": out_p, "input_price": in_p}, truth


def family(seed: int, kind: str, i: int) -> tuple[dict, dict]:
    rng = random.Random(int(hashlib.sha256(f"{VERSION}:{seed}:{kind}:{i}".encode()).hexdigest(), 16))
    fid = f"{kind}_{i:03d}"
    pairs, truths = [], {}
    for j in range(PAIRS):
        series, truth = pair_world(rng, kind)
        pid = f"p{j + 1}"
        pairs.append({"pair_id": pid, "output_name": f"товар {pid} (синтетика)", "input_name": f"вход {pid} (синтетика)",
                      **series})
        truths[pid] = truth
    doc = {"schema": "mc_screen.input/0.1", "synthetic": True,
           "source": {"name": "w2_screening_open_benchmark", "ref": f"{VERSION}/{seed}/{fid}", "sha256": None,
                      "viewed_before_declaration": False},
           "pairs": pairs}
    return doc, {"family_id": fid, "kind": kind, "null": TYPES[kind][0], "generator": VERSION, "seed": seed,
                 "pairs": truths}


def generate(seed: int, out: Path, scale: float = 1.0) -> dict:
    (out / "inputs").mkdir(parents=True, exist_ok=True)
    (out / "truth").mkdir(parents=True, exist_ok=True)
    counts = {}
    for kind, (_, n) in TYPES.items():
        k = max(1, round(n * scale))
        counts[kind] = k
        for i in range(k):
            doc, truth = family(seed, kind, i)
            (out / "inputs" / f"{truth['family_id']}.json").write_text(json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")
            (out / "truth" / f"{truth['family_id']}.json").write_text(json.dumps(truth, ensure_ascii=False) + "\n", encoding="utf-8")
    return counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    a = ap.parse_args(argv)
    print(generate(a.seed, Path(a.out), a.scale))
    return 0


if __name__ == "__main__":
    sys.exit(main())
