"""Регрессия с распределённым лагом, статистика асимметрии и p-значение (SPEC, разделы 5–7)."""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass

from .linalg import Design, dot
from .prep import Series

EXACT_FIT_EPS = 1e-18        # остаточная сумма квадратов считается нулевой, если RSS <= EPS · Σ dp²
ZERO_ASYMMETRY = 1e-9        # |A| не больше этого при точной подгонке считается нулём
TIE_TOL = 1e-9               # допуск сравнения T* >= T
NEAR_TIE_BAND = 1e-6         # полоса, в которой повтор считается «почти равным» наблюдаемой статистике


@dataclass(frozen=True)
class Fit:
    n: int
    p: int                       # число параметров полной модели, 2K + 3
    beta: list[float]            # [a, b⁺_0..b⁺_K, b⁻_0..b⁻_K]
    cpt_up: float
    cpt_down: float
    asymmetry: float
    rss: float                   # остаточная сумма квадратов полной модели
    t_stat: float                # может быть ±inf при точной подгонке
    beta_sym: list[float]        # симметричная модель: [a, b_0..b_K]
    fitted_sym: list[float]
    resid_sym: list[float]
    rss_sym: float
    degenerate: str | None       # None | "symmetric_exact" | "exact_fit"
    min_tau: float
    design: Design
    g: list[float]               # A = g · (Qᵀy)
    v: float                     # cᵀ(XᵀX)⁻¹c


def asymmetric_columns(s: Series) -> list[list[float]]:
    k1 = s.lag_k + 1
    ones = [1.0] * len(s.rows)
    up = [[max(s.dc[t - k], 0.0) for t in s.rows] for k in range(k1)]
    down = [[min(s.dc[t - k], 0.0) for t in s.rows] for k in range(k1)]
    return [ones, *up, *down]


def symmetric_columns(s: Series) -> list[list[float]]:
    return [[1.0] * len(s.rows), *([s.dc[t - k] for t in s.rows] for k in range(s.lag_k + 1))]


def _t_ratio(a: float, rss: float, zero_rss: float, scale: float) -> float:
    """T = A / sqrt(RSS · scale); при RSS, неотличимой от нуля, — 0 или ±inf по знаку A."""
    if rss <= zero_rss:
        return 0.0 if abs(a) <= ZERO_ASYMMETRY else math.copysign(math.inf, a)
    return a / math.sqrt(rss * scale)


def fit(s: Series) -> Fit:
    """Оценивает полную и симметричную модели. Поднимает linalg.CollinearError при вырожденной матрице."""
    y = [s.dp[t] for t in s.rows]
    n, k1 = len(y), s.lag_k + 1
    design = Design(asymmetric_columns(s))
    beta = design.solve(y)
    resid = [a - b for a, b in zip(y, design.fitted(beta))]
    rss = dot(resid, resid)
    cpt_up, cpt_down = math.fsum(beta[1:1 + k1]), math.fsum(beta[1 + k1:])
    asymmetry = cpt_up - cpt_down
    g, v = design.functional([0.0] + [1.0] * k1 + [-1.0] * k1)

    sym = Design(symmetric_columns(s))
    beta_sym = sym.solve(y)
    fitted_sym = sym.fitted(beta_sym)
    resid_sym = [a - b for a, b in zip(y, fitted_sym)]
    rss_sym = dot(resid_sym, resid_sym)

    total = dot(y, y)
    p = design.p
    if rss_sym <= EXACT_FIT_EPS * total:
        degenerate, t_stat = "symmetric_exact", 0.0
    elif rss <= EXACT_FIT_EPS * total:
        degenerate, t_stat = "exact_fit", _t_ratio(asymmetry, 0.0, 0.0, 1.0)
    else:
        degenerate, t_stat = None, asymmetry / math.sqrt(rss / (n - p) * v)
    return Fit(n=n, p=p, beta=beta, cpt_up=cpt_up, cpt_down=cpt_down, asymmetry=asymmetry, rss=rss,
               t_stat=t_stat, beta_sym=beta_sym, fitted_sym=fitted_sym, resid_sym=resid_sym, rss_sym=rss_sym,
               degenerate=degenerate, min_tau=min(design.min_tau, sym.min_tau), design=design, g=g, v=v)


def pair_seed(seed: int, pair_id: str) -> int:
    """Зерно пары: первые 8 байт sha256 от строки «<seed>:<pair_id>» как целое, старший байт первым."""
    return int.from_bytes(hashlib.sha256(f"{seed}:{pair_id}".encode("utf-8")).digest()[:8], "big")


def block_indices(rng: random.Random, n: int, block_length: int) -> list[int]:
    """Индексы одного повтора кругового блочного бутстрапа. Единственное место, где расходуются случайные числа."""
    idx: list[int] = []
    for _ in range(-(-n // block_length)):
        start = rng.randrange(n)
        idx.extend((start + i) % n for i in range(block_length))
    return idx[:n]


@dataclass(frozen=True)
class BootstrapResult:
    p_value: float
    replicates: int
    count_ge: int        # число повторов с T* >= T − допуск
    near_ties: int       # число повторов в полосе NEAR_TIE_BAND вокруг T
    seed_int: int | None
    skipped: str | None  # причина, по которой повторы не выполнялись


def bootstrap_pvalue(f: Fit, replicates: int, block_length: int, seed_int: int) -> BootstrapResult:
    """Одностороннее p-значение для A > 0: круговой блочный бутстрап остатков симметричной модели.

    Отклик повтора y* = подгонка симметричной модели + u*. Подгонка лежит в пространстве столбцов полной
    модели, поэтому A(y*) = A(u*) и RSS(y*) = RSS(u*): достаточно спроецировать u* на ортонормированный базис.
    Медленная запись «в лоб» — в tests/reference.py; тесты сверяют обе.
    """
    if f.degenerate == "symmetric_exact":
        return BootstrapResult(1.0, replicates, replicates, 0, None, "symmetric_exact")
    if f.degenerate == "exact_fit":
        count = 0 if f.t_stat == math.inf else replicates
        return BootstrapResult((1 + count) / (replicates + 1), replicates, count, 0, None, "exact_fit")
    n, length = f.n, block_length
    if length > n:
        raise ValueError("длина блока больше числа пригодных месяцев")
    rng = random.Random(seed_int)
    randrange = rng.randrange
    doubled = f.resid_sym + f.resid_sym
    blocks = range(-(-n // length))
    q, g = f.design.q, f.g
    scale = f.v / (n - f.p)
    zero_rss = EXACT_FIT_EPS * f.rss_sym
    threshold = f.t_stat - TIE_TOL * max(1.0, abs(f.t_stat))
    band = NEAR_TIE_BAND * max(1.0, abs(f.t_stat))
    count = near = 0
    for _ in range(replicates):
        u: list[float] = []
        for _b in blocks:
            start = randrange(n)
            u += doubled[start:start + length]
        del u[n:]
        z = [dot(qi, u) for qi in q]
        t_star = _t_ratio(dot(g, z), max(dot(u, u) - dot(z, z), 0.0), zero_rss, scale)
        if t_star >= threshold:
            count += 1
        if abs(t_star - f.t_stat) <= band:
            near += 1
    return BootstrapResult((1 + count) / (replicates + 1), replicates, count, near, seed_int, None)


def holm(p_values: list[float | None], family_size: int) -> list[float | None]:
    """Поправка Холма. None (пара без p-значения) занимает место в семействе, но значения не получает."""
    if family_size < sum(p is not None for p in p_values):
        raise ValueError("размер семейства меньше числа p-значений")
    adjusted: list[float | None] = [None] * len(p_values)
    running = 0.0
    ordered = sorted((p, i) for i, p in enumerate(p_values) if p is not None)
    for rank, (p, i) in enumerate(ordered):
        running = max(running, min(1.0, (family_size - rank) * p))
        adjusted[i] = running
    return adjusted
