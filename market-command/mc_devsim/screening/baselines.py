"""Простые правила B1 и B2 бенчмарка скрининга — независимая реализация W2 по INTERFACE.md (код W9 не читан).

Общее для обоих правил (объявлено до данных, CONFIG):
- приросты d_t = ln x_t − ln x_{t−1} только между соседними месяцами, где оба значения есть;
- строка регрессии t пригодна, если есть dp_t и dc_{t−k} для k = 0..K;
- месяц роста (снижения) входа — пригодная строка с dc_t > dz (dc_t < −dz);
- недостаточно данных, если пригодных строк меньше min_rows, месяцев роста меньше min_up или снижения меньше
  min_down → insufficient_data.

B2 — модель INTERFACE.md (распределённый лаг K, раздельные b⁺_k, b⁻_k), МНК, A = Σb⁺ − Σb⁻, обычная
t-статистика A / se(A) без учёта автокорреляции, одностороннее p = P(T_df > t); поправка Холма по парам
семейства с достаточными данными; сигнал при p_adj ≤ alpha.

B1 — счёт эпизодов: для каждого месяца снижения входа — товар «не подешевел», если Σ_{k=0..K} dp_{t+k} ≥ −dz;
для каждого месяца роста — «не подорожал», если Σ dp ≥ dz не выполнено. Сигнал, если доля «не подешевел»
не меньше b1_share и превышает долю «не подорожал» не меньше чем на b1_margin. Без p-значения и поправки.
Определения B1 и B2 у W9 могут отличаться; это правила W2 для сравнения.
"""
from __future__ import annotations

import math

from .stats import holm, ols, t_sf

CONFIG = {"K": 3, "dead_zone": 0.005, "min_rows": 36, "min_up": 6, "min_down": 6, "alpha": 0.05,
          "b1_share": 0.5, "b1_margin": 0.2}


def diffs(prices: list) -> list:
    out = [None]
    for a, b in zip(prices, prices[1:]):
        out.append(math.log(b) - math.log(a) if a is not None and b is not None and a > 0 and b > 0 else None)
    return out


def rows(pair: dict, K: int):
    dp, dc = diffs(pair["output_price"]), diffs(pair["input_price"])
    out = []
    for t in range(len(dp)):
        if t - K < 1 or dp[t] is None:
            continue
        lags = [dc[t - k] for k in range(K + 1)]
        if any(v is None for v in lags):
            continue
        out.append((t, dp[t], lags))
    return out, dp, dc


def sufficiency(pair: dict, cfg: dict = CONFIG) -> dict:
    rs, dp, dc = rows(pair, cfg["K"])
    up = sum(1 for _, _, l in rs if l[0] > cfg["dead_zone"])
    down = sum(1 for _, _, l in rs if l[0] < -cfg["dead_zone"])
    ok = len(rs) >= cfg["min_rows"] and up >= cfg["min_up"] and down >= cfg["min_down"]
    return {"ok": ok, "n_rows": len(rs), "n_up": up, "n_down": down}


def b2_pair(pair: dict, cfg: dict = CONFIG) -> dict:
    s = sufficiency(pair, cfg)
    if not s["ok"]:
        return {**s, "status": "insufficient_data", "asymmetry": None, "p_value": None}
    K = cfg["K"]
    rs, _, _ = rows(pair, K)
    x = [[1.0] + [max(v, 0.0) for v in l] + [min(v, 0.0) for v in l] for _, _, l in rs]
    y = [d for _, d, _ in rs]
    try:
        f = ols(x, y)
    except ValueError:
        return {**s, "status": "insufficient_data", "asymmetry": None, "p_value": None, "note": "вырожденная матрица"}
    w = [0.0] + [1.0] * (K + 1) + [-1.0] * (K + 1)
    a = sum(wi * bi for wi, bi in zip(w, f["beta"]))
    var = f["s2"] * sum(w[i] * w[j] * f["inv"][i][j] for i in range(len(w)) for j in range(len(w)))
    se = math.sqrt(var) if var > 0 else float("nan")
    t = a / se if se and se == se else float("nan")
    p = t_sf(t, f["df"]) if t == t else 1.0
    return {**s, "status": None, "asymmetry": a, "cpt_up": sum(f["beta"][1:K + 2]),
            "cpt_down": sum(f["beta"][K + 2:]), "t": t, "df": f["df"], "p_value": p}


def b2_family(pairs: list, cfg: dict = CONFIG) -> dict:
    res = {p["pair_id"]: b2_pair(p, cfg) for p in pairs}
    adj = holm({k: v["p_value"] for k, v in res.items() if v["p_value"] is not None})
    for k, v in res.items():
        if v["p_value"] is not None:
            v["p_adjusted"] = adj[k]
            v["status"] = "signal" if adj[k] <= cfg["alpha"] else "no_signal"
    return res


def b1_pair(pair: dict, cfg: dict = CONFIG) -> dict:
    s = sufficiency(pair, cfg)
    if not s["ok"]:
        return {**s, "status": "insufficient_data"}
    K, dz = cfg["K"], cfg["dead_zone"]
    _, dp, dc = rows(pair, K)
    n = len(dp)
    down_stuck = down = up_stuck = up = 0
    for t in range(1, n):
        if dc[t] is None:
            continue
        resp = [dp[t + k] for k in range(K + 1) if t + k < n]
        if len(resp) < K + 1 or any(v is None for v in resp):
            continue
        r = sum(resp)
        if dc[t] < -dz:
            down += 1
            down_stuck += r >= -dz
        elif dc[t] > dz:
            up += 1
            up_stuck += r < dz
    sd = down_stuck / down if down else 0.0
    su = up_stuck / up if up else 0.0
    sig = down > 0 and sd >= cfg["b1_share"] and sd - su >= cfg["b1_margin"]
    return {**s, "status": "signal" if sig else "no_signal", "share_down_not_passed": sd, "share_up_not_passed": su}


def b1_family(pairs: list, cfg: dict = CONFIG) -> dict:
    return {p["pair_id"]: b1_pair(p, cfg) for p in pairs}
