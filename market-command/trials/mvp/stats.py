"""Статистика испытаний W2 (своя реализация, без кода продукта и без mc_contracts.calc).

Клоппер–Пирсон через точную биномиальную функцию распределения в логарифмах; бисекция по p.
Точная гипергеометрия — целыми числами (math.comb), результат — Fraction, затем float.
"""
from __future__ import annotations

import math
from fractions import Fraction

ALPHA = 0.05


def _log_binom_pmf(k: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 0.0 if k == 0 else -math.inf
    if p >= 1.0:
        return 0.0 if k == n else -math.inf
    return (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
            + k * math.log(p) + (n - k) * math.log1p(-p))


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k), X ~ Bin(n, p)."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    logs = [_log_binom_pmf(j, n, p) for j in range(0, k + 1)]
    m = max(logs)
    if m == -math.inf:
        return 0.0
    return min(1.0, math.exp(m) * math.fsum(math.exp(x - m) for x in logs))


def binom_sf(k: int, n: int, p: float) -> float:
    """P(X >= k)."""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    logs = [_log_binom_pmf(j, n, p) for j in range(k, n + 1)]
    m = max(logs)
    if m == -math.inf:
        return 0.0
    return min(1.0, math.exp(m) * math.fsum(math.exp(x - m) for x in logs))


def cp_upper(k: int, n: int, alpha: float = ALPHA) -> float:
    """Односторонняя верхняя граница уровня 1 − alpha: наибольшее p с P(X <= k | n, p) >= alpha.
    При n = 0 — 1.0 (знаменателя нет)."""
    if n == 0:
        return 1.0
    if k >= n:
        return 1.0
    lo, hi = k / n, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if binom_cdf(k, n, mid) >= alpha:
            lo = mid
        else:
            hi = mid
    return lo


def cp_lower(k: int, n: int, alpha: float = ALPHA) -> float:
    """Односторонняя нижняя граница уровня 1 − alpha: наименьшее p с P(X >= k | n, p) >= alpha.
    При k = 0 или n = 0 — 0.0."""
    if n == 0 or k == 0:
        return 0.0
    lo, hi = 0.0, k / n
    for _ in range(200):
        mid = (lo + hi) / 2
        if binom_sf(k, n, mid) >= alpha:
            hi = mid
        else:
            lo = mid
    return hi


def share(k: int, n: int, alpha: float = ALPHA) -> dict:
    """Доля для отчёта: число случаев, знаменатель, обе односторонние границы."""
    return {"k": k, "n": n, "ratio": (k / n) if n else None,
            "cp_upper_95": cp_upper(k, n, alpha), "cp_lower_95": cp_lower(k, n, alpha)}


# ---------------------------------------------------------------- гипергеометрия (точно)

def hyper_pmf(j: int, N: int, M: int, n: int) -> Fraction:
    if j < 0 or j > n or j > M or n - j > N - M:
        return Fraction(0)
    return Fraction(math.comb(M, j) * math.comb(N - M, n - j), math.comb(N, n))


def hyper_cdf(k: int, N: int, M: int, n: int) -> Fraction:
    """P(K <= k) точно."""
    lo = max(0, n - (N - M))
    if k < lo:
        return Fraction(0)
    hi = min(n, M)
    if k >= hi:
        return Fraction(1)
    den = math.comb(N, n)
    num = sum(math.comb(M, j) * math.comb(N - M, n - j) for j in range(lo, k + 1))
    return Fraction(num, den)


def hyper_sf(k: int, N: int, M: int, n: int) -> Fraction:
    """P(K >= k) точно."""
    return 1 - hyper_cdf(k - 1, N, M, n)


def m_star(T1: int, tau: float) -> int:
    """Порог числа пропусков: FNR = M/(M+T1) <= tau  <=>  M <= floor(tau*T1/(1-tau)).
    tau читается как десятичный литерал (Fraction(str(tau)))."""
    t = Fraction(str(tau))
    if t >= 1:
        raise ValueError("tau >= 1")
    return math.floor(t * T1 / (1 - t))


def support_p(N0: int, n: int, k: int, ms: int) -> Fraction:
    """P(K <= k | M = m* + 1): поддержка утверждения M <= m*."""
    if ms + 1 > N0:
        return Fraction(0)  # утверждение верно при любом M: «M = m*+1» невозможно
    return hyper_cdf(k, N0, ms + 1, n)


def refute_p(N0: int, n: int, k: int, ms: int) -> Fraction:
    """P(K >= k | M = m*): опровержение утверждения M <= m*."""
    return hyper_sf(k, N0, min(ms, N0), n)


def min_n_support(N0: int, ms: int, level: float, k: int = 0) -> int | None:
    """Наименьший n: P(K <= k | M = m*+1, n) <= level. None — недостижимо (n <= N0)."""
    if ms + 1 > N0:
        return None
    lv = Fraction(str(level))
    lo, hi = k, N0
    if hyper_cdf(k, N0, ms + 1, hi) > lv:
        return None
    # P(K <= k | n) не возрастает по n — бисекция
    while lo < hi:
        mid = (lo + hi) // 2
        if hyper_cdf(k, N0, ms + 1, mid) <= lv:
            hi = mid
        else:
            lo = mid + 1
    return lo
