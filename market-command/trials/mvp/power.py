"""Объёмы по мощности для trials/mvp/PROTOCOL.md: вероятность PASS при гипотетической истинной доле.

    python -m trials.mvp.power

Правило PASS по верхней границе: k <= k_max(n, θ), где k_max — наибольшее k с cp_upper(k, n) <= θ;
по нижней: k >= k_min(n, θ). P(PASS) — точная биномиальная вероятность.
"""
from __future__ import annotations

import json

from . import stats

CRITERIA = (
    # id, n, сторона, порог, истинные доли для таблицы
    ("F3-1", 1200, "upper", 0.075, (0.03, 0.05, 0.06, 0.075, 0.10)),
    ("F3-2", 300, "lower", 0.50, (0.45, 0.50, 0.55, 0.60, 0.65, 0.70)),
    ("F6-2/F6-3", 1000, "upper", 0.075, (0.025, 0.05, 0.075, 0.10)),
)


def k_max_upper(n: int, theta: float) -> int:
    k = -1
    while k + 1 <= n and stats.cp_upper(k + 1, n) <= theta:
        k += 1
    return k


def k_min_lower(n: int, theta: float) -> int:
    k = n + 1
    while k - 1 >= 0 and stats.cp_lower(k - 1, n) >= theta:
        k -= 1
    return k


def table() -> list[dict]:
    out = []
    for cid, n, side, theta, ps in CRITERIA:
        if side == "upper":
            km = k_max_upper(n, theta)
            row = {"id": cid, "n": n, "rule": f"PASS <=> k <= {km}",
                   "p_pass": {str(p): round(stats.binom_cdf(km, n, p), 3) for p in ps}}
        else:
            km = k_min_lower(n, theta)
            row = {"id": cid, "n": n, "rule": f"PASS <=> k >= {km}",
                   "p_pass": {str(p): round(stats.binom_sf(km, n, p), 3) for p in ps}}
        out.append(row)
    out.append({"id": "zero_failures", "upper_at_0": {str(n): round(stats.cp_upper(0, n), 5)
                                                      for n in (100, 300, 600, 1000, 2000, 2500, 3000)}})
    return out


if __name__ == "__main__":
    print(json.dumps(table(), ensure_ascii=False, indent=1))
