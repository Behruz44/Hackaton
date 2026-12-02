"""Простые правила сравнения (SPEC, раздел 9).

B1 — счёт окон «вход подешевел, товар не подешевел» с порогом доли.
B2 — та же регрессия и та же статистика T, но p-значение из распределения Стьюдента,
     то есть без учёта автокорреляции остатков.

Оба правила существуют только для сравнения с основной процедурой. Их результат записывается в
details.baselines и на статус пары не влияет.
"""
from __future__ import annotations

import math

from .prep import Series


# ---------- распределение Стьюдента ----------

def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """Непрерывная дробь неполной бета-функции (модифицированный метод Ленца)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 1000):
        m2 = 2 * m
        for num in (m * (b - m) * x / ((qam + m2) * (a + m2)),
                    -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))):
            d = 1.0 + num * d
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = 1.0 + num / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1.0) < 1e-15:
            return h
    raise ArithmeticError("непрерывная дробь бета-функции не сошлась")


def regularized_beta(a: float, b: float, x: float, x_complement: float) -> float:
    """I_x(a, b); x_complement = 1 − x передаётся отдельно, чтобы не терять точность у границ."""
    if x <= 0.0:
        return 0.0
    if x_complement <= 0.0:
        return 1.0
    log_front = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                 + a * math.log(x) + b * math.log(x_complement))
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(log_front) * _beta_continued_fraction(a, b, x) / a
    return 1.0 - math.exp(log_front) * _beta_continued_fraction(b, a, x_complement) / b


def student_t_sf(t: float, df: int) -> float:
    """P(T_df >= t) для распределения Стьюдента с df степенями свободы."""
    if df < 1:
        raise ValueError("число степеней свободы меньше 1")
    if math.isnan(t):
        raise ValueError("статистика не число")
    if math.isinf(t):
        return 0.0 if t > 0 else 1.0
    denom = df + t * t
    tail = 0.5 * regularized_beta(df / 2.0, 0.5, df / denom, t * t / denom)   # P(T >= |t|)
    return tail if t >= 0 else 1.0 - tail


# ---------- B1 ----------

def b1_window_count(s: Series, cfg: dict) -> dict:
    """Окна длиной w месяцев: изменение ln цены между месяцами t−w и t; нужны только концы окна."""
    w, zone = cfg["window_months"], cfg["dead_zone"]
    windows = down = stuck = 0
    for t in range(w, len(s.lp)):
        ends = (s.lp[t], s.lp[t - w], s.lc[t], s.lc[t - w])
        if any(v is None for v in ends):
            continue
        windows += 1
        if s.lc[t] - s.lc[t - w] < -zone:
            down += 1
            if s.lp[t] - s.lp[t - w] >= -zone:
                stuck += 1
    if down < cfg["min_down_windows"]:
        status, share = "insufficient_data", None
    else:
        share = stuck / down
        status = "signal" if share >= cfg["share_threshold"] else "no_signal"
    return {"status": status, "n_windows": windows, "n_input_down_windows": down,
            "n_output_not_down": stuck, "share": share}


# ---------- B2 ----------

def b2_p_value(t_stat: float, df: int) -> float:
    return student_t_sf(t_stat, df)
