"""Медленная запись процедуры «в лоб» для сверки с mc_screen.model (только тесты).

Здесь нет ортогонализации и проекций: каждая оценка — решение нормальных уравнений методом Гаусса
с выбором ведущего элемента, каждый повтор бутстрапа — полная переоценка модели по отклику y*.
Порядок случайных чисел — как в SPEC, раздел 7.3.
"""
from __future__ import annotations

import math
import random


def solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [row[:] + [bi] for row, bi in zip(a, b)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[piv] = m[piv], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def ols(rows: list[list[float]], y: list[float]):
    p = len(rows[0])
    xtx = [[math.fsum(r[i] * r[j] for r in rows) for j in range(p)] for i in range(p)]
    xty = [math.fsum(r[i] * yi for r, yi in zip(rows, y)) for i in range(p)]
    beta = solve(xtx, xty)
    resid = [yi - math.fsum(b * x for b, x in zip(beta, r)) for r, yi in zip(rows, y)]
    return beta, resid, xtx


def design(dp, dc, lag_k):
    usable = [t for t in range(lag_k + 1, len(dp))
              if dp[t] is not None and all(dc[t - k] is not None for k in range(lag_k + 1))]
    full = [[1.0] + [max(dc[t - k], 0.0) for k in range(lag_k + 1)] + [min(dc[t - k], 0.0) for k in range(lag_k + 1)]
            for t in usable]
    sym = [[1.0] + [dc[t - k] for k in range(lag_k + 1)] for t in usable]
    return usable, full, sym, [dp[t] for t in usable]


def t_stat(full, y, lag_k):
    beta, resid, xtx = ols(full, y)
    k1 = lag_k + 1
    c = [0.0] + [1.0] * k1 + [-1.0] * k1
    w = solve(xtx, c)
    v = math.fsum(ci * wi for ci, wi in zip(c, w))
    a = math.fsum(beta[1:1 + k1]) - math.fsum(beta[1 + k1:])
    rss = math.fsum(e * e for e in resid)
    n, p = len(y), len(c)
    return a, a / math.sqrt(rss / (n - p) * v)


def pvalue(prices_out, prices_in, lag_k, replicates, block_length, seed_int):
    lp = [None if v is None else math.log(v) for v in prices_out]
    lc = [None if v is None else math.log(v) for v in prices_in]
    d = lambda x: [None] + [None if a is None or b is None else b - a for a, b in zip(x, x[1:])]  # noqa: E731
    dp, dc = d(lp), d(lc)
    usable, full, sym, y = design(dp, dc, lag_k)
    a, t_obs = t_stat(full, y, lag_k)
    bs, es, _ = ols(sym, y)
    fitted = [yi - e for yi, e in zip(y, es)]
    n = len(y)
    rng = random.Random(seed_int)
    count = 0
    for _ in range(replicates):
        u = []
        while len(u) < n:
            s = rng.randrange(n)
            u += [es[(s + i) % n] for i in range(block_length)]
        u = u[:n]
        _, t_star = t_stat(full, [f + e for f, e in zip(fitted, u)], lag_k)
        if t_star >= t_obs - 1e-9 * max(1.0, abs(t_obs)):
            count += 1
    return {"asymmetry": a, "t_stat": t_obs, "count_ge": count, "p_value": (1 + count) / (replicates + 1),
            "n": n, "beta_sym": bs}
