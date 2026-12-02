"""Диагностика мощности F3 (скрининг асимметрии переноса): разбор по факторам на собственных синтетических мирах.

    python scripts/f3_power_diag.py [--reps 200] [--jobs 2] [--out-dir evidence/mvp/screening/power_diag] [--quick]

Ядро mc_screen (замороженное, объявленная конфигурация mc_screen/declared.json) только вызывается; его параметры не
меняются. Миры — собственный генератор этого файла со своими зёрнами; наборы W2 MVP, закрытый набор и миры mc_screen.synth
не используются, ни на чём не подгоняется.

Объявленная модель мира (до прогона):
  месяцев N; ряд прироста входа dc_t (в ln): D месяцев снижения и U месяцев роста размером по равномерному закону
  [m_lo, m_hi] (больше мёртвой зоны 0,005), остальные месяцы — шум N(0, s_in), s_in = 0,002 (внутри мёртвой зоны);
  позиции событий выбираются случайно; прирост выхода
      dp_t = Σ_k w_k·(θ⁺·max(dc_{t−k}, 0) + θ⁻·min(dc_{t−k}, 0)) + e_t,  e_t = AR(1): ρ·e_{t−1} + N(0, σ)
  (θ⁻ входит с тем же знаком, что в SPEC: b⁻ при min(dc, 0); асимметрия A = θ⁺ − θ⁻), w — профиль лагов (сумма 1).
  Цены — экспонента накопленных приростов.
Базовый мир: N=60, D=14, U=16, события [0,01; 0,05], профиль лагов 0,5/0,3/0,2 на лагах 0..2, θ⁺=0,8, A=0,4 (θ⁻=0,4),
  σ=0,01, ρ=0. Каждый фактор варьируется поодиночке при остальных базовых; отдельно — таблица D × A.
Показатели: доля insufficient_data, доля обнаружения (p ≤ 0,05; семейство из одной пары) и (p ≤ 0,05/17 — худший случай
  Холма для семейства из 17 пар каталога) среди всех миров и среди проверенных; при A = 0 — доля ложных сигналов.
Интервал — Клоппера–Пирсона 95%.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))

SEED_BASE = 20261129
DEAD_ZONE = 0.005
BASE = {"N": 60, "D": 14, "U": 16, "mag": (0.01, 0.05), "lags": (0.5, 0.3, 0.2), "theta_up": 0.8, "A": 0.4,
        "sigma": 0.01, "rho": 0.0, "s_in": 0.002}
CONFIG = json.loads((REPO / "mc_screen/declared.json").read_text(encoding="utf-8"))


def world_seed(tag: str, i: int) -> int:
    return int.from_bytes(hashlib.sha256(f"{SEED_BASE}:{tag}:{i}".encode()).digest()[:8], "big")


def make_pair(params: dict, seed: int, pair_id: str) -> dict:
    """Один синтетический мир -> пара входа mc_screen."""
    rng = random.Random(seed)
    N = params["N"]
    dc = [rng.gauss(0, params["s_in"]) for _ in range(N)]
    dc[0] = 0.0
    idx = list(range(1, N))
    rng.shuffle(idx)
    D, U = min(params["D"], N - 1), min(params["U"], N - 1)
    for t in idx[:D]:
        dc[t] = -rng.uniform(*params["mag"])
    for t in idx[D:D + U]:
        dc[t] = rng.uniform(*params["mag"])
    lags = params["lags"]
    th_up = params["theta_up"]
    th_dn = th_up - params["A"]
    e_prev, dp = 0.0, [0.0] * N
    for t in range(N):
        e = params["rho"] * e_prev + rng.gauss(0, params["sigma"])
        e_prev = e
        s = 0.0
        for k, w in enumerate(lags):
            if t - k >= 0:
                x = dc[t - k]
                s += w * (th_up * max(x, 0.0) + th_dn * min(x, 0.0))
        dp[t] = s + e
    lc, lp = [0.0], [0.0]
    for t in range(1, N):
        lc.append(lc[-1] + dc[t])
        lp.append(lp[-1] + dp[t])
    months = [f"{2020 + (i // 12):04d}-{i % 12 + 1:02d}" for i in range(N)]
    return {"pair_id": pair_id, "output_name": "синтетический товар", "input_name": "синтетический вход", "months": months,
            "output_price": [round(100 * math.exp(x), 10) for x in lp], "input_price": [round(100 * math.exp(x), 10) for x in lc]}


def run_batch(task):
    """Пачка миров одной клетки -> список (статус, p). Каждая пара — свой pair_id, зерно бутстрапа ядра зависит от него."""
    from mc_screen.screen import screen
    tag, params, start, count = task
    pairs = [make_pair(params, world_seed(tag, i), f"{tag}-{i}") for i in range(start, start + count)]
    doc = {"schema": "mc_screen.input/0.1", "synthetic": True,
           "source": {"name": "собственный генератор f3_power_diag", "ref": "scripts/f3_power_diag.py", "sha256": None,
                      "viewed_before_declaration": False}, "pairs": pairs}
    out = screen(doc, CONFIG)
    return [(s["status"], s["p_value"], s["n_input_down"], s["n_months_used"]) for s in out["signals"]]


def cp_interval(x: int, n: int, conf: float = 0.95) -> tuple[float, float]:
    """Клоппер–Пирсон через бисекцию по биномиальному распределению."""
    if n == 0:
        return (0.0, 1.0)
    a = (1 - conf) / 2

    def cdf(k, p):   # P(X <= k)
        return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))

    lo = 0.0
    if x > 0:
        l, h = 0.0, 1.0
        for _ in range(50):
            m = (l + h) / 2
            if 1 - cdf(x - 1, m) > a:
                h = m
            else:
                l = m
        lo = (l + h) / 2
    hi = 1.0
    if x < n:
        l, h = 0.0, 1.0
        for _ in range(50):
            m = (l + h) / 2
            if cdf(x, m) > a:
                l = m
            else:
                h = m
        hi = (l + h) / 2
    return (round(lo, 4), round(hi, 4))


def summarize(rows: list) -> dict:
    n = len(rows)
    insuff = sum(1 for r in rows if r[0] == "insufficient_data")
    tested = [r for r in rows if r[1] is not None]
    d1 = sum(1 for r in tested if r[1] <= 0.05)
    d17 = sum(1 for r in tested if r[1] <= 0.05 / 17)
    return {"worlds": n, "insufficient_data": insuff, "share_insufficient": round(insuff / n, 4),
            "tested": len(tested), "detect_family1": d1, "detect_family17": d17,
            "power_all_family1": round(d1 / n, 4), "power_all_family1_ci95": cp_interval(d1, n),
            "power_all_family17": round(d17 / n, 4), "power_all_family17_ci95": cp_interval(d17, n),
            "power_tested_family1": round(d1 / len(tested), 4) if tested else None,
            "mean_n_input_down": round(sum(r[2] for r in rows) / n, 2), "mean_n_months_used": round(sum(r[3] for r in rows) / n, 2)}


def cells(quick: bool) -> list[tuple[str, str, dict, dict]]:
    """(фактор, метка клетки, параметры мира, показанное значение)."""
    out = []
    def sweep(factor, key, values, fn=None):
        for v in values:
            p = dict(BASE)
            if fn:
                fn(p, v)
            else:
                p[key] = v
            out.append((factor, str(v), p))
    sweep("число месяцев снижения входа D (при N=60, роста U=16)", "D", (4, 8, 12, 16, 24, 36))
    sweep("длина окна N, месяцев (D и U растут пропорционально: D=N·14/60)", "N", (24, 36, 48, 60, 70, 84),
          lambda p, v: p.update(N=v, D=round(v * 14 / 60), U=round(v * 16 / 60)))
    sweep("лаг: профиль весов по лагам 0..5 (ядро видит лаги 0..3)", "lags",
          ("0", "1", "3", "0.5/0.3/0.2", "4", "5"),
          lambda p, v: p.update(lags={"0": (1,), "1": (0, 1), "3": (0, 0, 0, 1), "0.5/0.3/0.2": (0.5, 0.3, 0.2),
                                      "4": (0, 0, 0, 0, 1), "5": (0, 0, 0, 0, 0, 1)}[v]))
    sweep("шум выхода σ", "sigma", (0.003, 0.005, 0.01, 0.02, 0.04))
    sweep("асимметрия A (θ⁺=0,8)", "A", (0.0, 0.1, 0.2, 0.4, 0.6, 0.8))
    sweep("автокорреляция шума ρ", "rho", (0.0, 0.3, 0.6))
    if not quick:
        for D in (8, 14, 24):
            for A in (0.0, 0.2, 0.4, 0.8):
                p = dict(BASE)
                p.update(D=D, A=A)
                out.append(("D × A", f"D={D}, A={A}", p))
    return out


def real_inputs() -> dict:
    """Описательно: сколько месяцев снижения (сверх мёртвой зоны) у цены входа каждой пары каталога в последних окнах.
    Ничего не подгоняется; ядро не вызывается."""
    from mc_data.tidy import read_tidy
    from mc_mvp import catalog
    rows = read_tidy(REPO / catalog.SNAPSHOT_CSV)
    price: dict[str, dict[str, float]] = {}
    ids = {x["product_ru"]: x["id"] for x in catalog.list_series()}
    for r in rows:
        price.setdefault(ids[r.product], {})[r.period_start[:7]] = float(r.value)
    out = []
    for pr in catalog.pairs():
        a, b = price[pr["input_id"]], price[pr["output_id"]]
        months = sorted(set(a) & set(b))
        rec = {"pair": pr["id"], "common_months": len(months), "windows": {}}
        for w in (12, 24, 36, 60):
            seg = months[-(w + 1):]
            ups = downs = 0
            for m0, m1 in zip(seg, seg[1:]):
                if m1[:4] + m1[5:] and (int(m1[:4]) * 12 + int(m1[5:]) - int(m0[:4]) * 12 - int(m0[5:])) == 1:
                    d = math.log(a[m1] / a[m0])
                    ups += d > DEAD_ZONE
                    downs += d < -DEAD_ZONE
            rec["windows"][str(w)] = {"months_in_window": len(seg) - 1, "input_up": ups, "input_down": downs,
                                     "meets_min_down_12": downs >= 12 and len(seg) - 1 - 4 >= 36}
        out.append(rec)
    return {"note": "по рядам снимка 1329 (республика); окно = последние w приростов общих месяцев пары; требуется ядром: "
                    ">=36 пригодных месяцев и >=12 месяцев роста и >=12 снижения входа сверх 0,005",
            "pairs": out}


def write_md(report: dict, path: Path) -> None:
    L = ["# Мощность F3: разбор по факторам (собственные синтетические миры)", "",
         "Ядро mc_screen вызывается без изменений (конфигурация mc_screen/declared.json). Миры — генератор scripts/f3_power_diag.py, "
         f"{report['reps_per_cell']} миров на клетку, свои зёрна; наборы W2 MVP и закрытый набор не использовались. "
         "Мощность считается по всем мирам клетки: «не проверено» (insufficient_data) — это не обнаружение. "
         "Столбец F1 — p ≤ 0,05 (семейство из одной пары), F17 — p ≤ 0,05/17 (худший случай Холма при 17 парах каталога).", ""]
    cur = None
    for c in report["cells"]:
        if c["factor"] != cur:
            cur = c["factor"]
            L += ["", f"## {cur}", "", "| значение | не проверено | мощность F1 [95%] | мощность F17 [95%] | средний n входа вниз | средний n месяцев |",
                  "|---|---|---|---|---|---|"]
        L.append(f"| {c['value']} | {c['share_insufficient']:.0%} | {c['power_all_family1']:.0%} {list(c['power_all_family1_ci95'])} | "
                 f"{c['power_all_family17']:.0%} {list(c['power_all_family17_ci95'])} | {c['mean_n_input_down']} | {c['mean_n_months_used']} |")
    ri = report.get("real_inputs_descriptive")
    if ri:
        L += ["", "## Реальные входы: месяцев снижения цены входа в последних окнах (описательно)", "", ri["note"], "",
              "| пара | общих месяцев | вниз за 12 | за 24 | за 36 | за 60 | роста за 60 |", "|---|---|---|---|---|---|---|"]
        for p in ri["pairs"]:
            w = p["windows"]
            L.append(f"| {p['pair']} | {p['common_months']} | {w['12']['input_down']} | {w['24']['input_down']} | "
                     f"{w['36']['input_down']} | {w['60']['input_down']} | {w['60']['input_up']} |")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--reps", type=int, default=200)
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--batch", type=int, default=25)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--out-dir")
    a = ap.parse_args()
    cl = cells(a.quick)
    t0 = time.monotonic()
    tasks, owner = [], []
    for ci, (factor, label, params) in enumerate(cl):
        tag = f"{ci}-{factor[:6]}-{label}"
        for start in range(0, a.reps, a.batch):
            tasks.append((tag, params, start, min(a.batch, a.reps - start)))
            owner.append(ci)
    results: dict[int, list] = {}
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        for n, (ci, rows) in enumerate(zip(owner, ex.map(run_batch, tasks))):
            results.setdefault(ci, []).extend(rows)
            if n % 10 == 0:
                print(f"f3_power_diag: {n}/{len(tasks)} пачек, {time.monotonic() - t0:.0f} с", file=sys.stderr, flush=True)
    report = {"declared_model": __doc__.split("Объявленная модель мира (до прогона):")[1].split("Показатели:")[0].strip(),
              "config": CONFIG, "base_world": {k: list(v) if isinstance(v, tuple) else v for k, v in BASE.items()},
              "reps_per_cell": a.reps, "seed_base": SEED_BASE, "cells": [], "seconds": round(time.monotonic() - t0, 1),
              "not_used": "наборы W2 MVP, закрытый набор, миры mc_screen.synth; ядро и его параметры не менялись"}
    report["real_inputs_descriptive"] = real_inputs()
    for ci, (factor, label, params) in enumerate(cl):
        report["cells"].append({"factor": factor, "value": label, **summarize(results[ci])})
    out_dir = Path(a.out_dir) if a.out_dir else REPO / "evidence/mvp/screening/power_diag"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_md(report, out_dir / "report.md")
    print(f"f3_power_diag: ячеек {len(cl)}; миров {a.reps * len(cl)}; {report['seconds']} с; {out_dir / 'report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
