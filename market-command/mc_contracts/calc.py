"""Реестр чистых детерминированных функций расчёта, версия 0.2.0.

Правила реестра:
- функция зависит только от упорядоченного списка входов и параметров;
- арифметика точная (Fraction, целые), перевод в float один раз на выходе;
- гипергеометрические функции считаются в целых числах без приближений;
- новая функция или изменение поведения = новая версия реестра.
"""
from __future__ import annotations

from fractions import Fraction
from math import comb, exp, lgamma, log, log1p

VERSION = "0.2.0"
REL_TOL = 1e-9


class CalcError(ValueError):
    """Расчёт невыполним на данных входах."""


def _q(x) -> Fraction:
    if isinstance(x, bool):
        raise CalcError("булево значение не является числом")
    if isinstance(x, int):
        return Fraction(x)
    if isinstance(x, float):
        return Fraction(str(x))
    raise CalcError(f"нечисловой вход: {x!r}")


def _args(inputs, n, name):
    if len(inputs) != n:
        raise CalcError(f"{name}: ожидается входов: {n}, получено: {len(inputs)}")
    return [_q(x) for x in inputs]


def _int(x, name) -> int:
    q = _q(x)
    if q.denominator != 1:
        raise CalcError(f"{name}: ожидается целое, получено {x!r}")
    return int(q)


def _alpha(params) -> Fraction:
    if "alpha" not in params:
        raise CalcError("не задан параметр alpha")
    a = _q(params["alpha"])
    if not 0 < a < 1:
        raise CalcError("alpha вне (0, 1)")
    return a


# ---------- описательные величины ----------

def difference(inputs, params):
    """[x1, x0] -> x1 - x0"""
    x1, x0 = _args(inputs, 2, "difference")
    return float(x1 - x0)


def pct_change(inputs, params):
    """[x1, x0] -> (x1 - x0) / x0 * 100"""
    x1, x0 = _args(inputs, 2, "pct_change")
    if x0 == 0:
        raise CalcError("pct_change: база равна нулю")
    return float((x1 - x0) / x0 * 100)


def ratio(inputs, params):
    """[a, b] -> a / b"""
    a, b = _args(inputs, 2, "ratio")
    if b == 0:
        raise CalcError("ratio: деление на ноль")
    return float(a / b)


def mean(inputs, params):
    """[x1..xn] -> среднее арифметическое"""
    if not inputs:
        raise CalcError("mean: пустой список")
    xs = [_q(x) for x in inputs]
    return float(sum(xs) / len(xs))


def pass_through(inputs, params):
    """[p1, p0, c1, c0] -> (p1 - p0) / (c1 - c0), абсолютный перенос издержек в цену"""
    p1, p0, c1, c0 = _args(inputs, 4, "pass_through")
    if c1 == c0:
        raise CalcError("pass_through: издержки не изменились")
    return float((p1 - p0) / (c1 - c0))


def jevons_index(inputs, params):
    """[p1_1, p0_1, p1_2, p0_2, ...] -> base * (prod p1_i / p0_i) ** (1 / n)

    Невзвешенный индекс Джевонса по элементарному агрегату; base по умолчанию 100.
    """
    if not inputs or len(inputs) % 2:
        raise CalcError("jevons_index: нужен непустой список пар [p1, p0]")
    xs = [_q(x) for x in inputs]
    prod = Fraction(1)
    for p1, p0 in zip(xs[0::2], xs[1::2]):
        if p0 <= 0 or p1 <= 0:
            raise CalcError("jevons_index: цены должны быть положительными")
        prod *= p1 / p0
    n = len(xs) // 2
    base = float(_q(params.get("base", 100)))
    return base * float(prod) ** (1.0 / n)


# ---------- перевод числа в множество исходов ----------

SIGN_BITS = {"down": 1, "flat": 2, "up": 4}


def outcome_set_sign(inputs, params):
    """[x], dead_zone, noise_halfwidth -> битовая маска исходов: down=1, flat=2, up=4.

    Истинное значение лежит в [x - e, x + e]. Исход up возможен, если x + e > d;
    down — если x - e < -d; flat — если интервал пересекает [-d, d].
    Оба порога объявляются в записи измерения до получения данных.
    """
    (x,) = _args(inputs, 1, "outcome_set_sign")
    for key in ("dead_zone", "noise_halfwidth"):
        if key not in params:
            raise CalcError(f"не задан параметр {key}")
    d, e = _q(params["dead_zone"]), _q(params["noise_halfwidth"])
    if d < 0 or e < 0:
        raise CalcError("outcome_set_sign: пороги не могут быть отрицательными")
    mask = 0
    if x - e < -d:
        mask |= SIGN_BITS["down"]
    if x - e <= d and x + e >= -d:
        mask |= SIGN_BITS["flat"]
    if x + e > d:
        mask |= SIGN_BITS["up"]
    return mask


def decode_sign_mask(mask) -> set:
    m = int(mask)
    return {label for label, bit in SIGN_BITS.items() if m & bit}


# ---------- граница для доли по результатам испытаний ----------

def _binom_cdf(x: int, n: int, p: float) -> float:
    """P(X <= x), X ~ Binomial(n, p). Слагаемые считаются через логарифмы: прямое произведение
    (1 - p) ** n теряет значимость при больших n, и граница вырождалась в точечную долю (находка W5)."""
    if x >= n or p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 0.0
    lp, lq = log(p), log1p(-p)
    total = 0.0
    for j in range(x + 1):
        total += exp(lgamma(n + 1) - lgamma(j + 1) - lgamma(n - j + 1) + j * lp + (n - j) * lq)
    return min(1.0, total)


def clopper_pearson_upper(inputs, params):
    """[x, n], alpha -> односторонняя верхняя граница Клоппера–Пирсона уровня 1 - alpha.

    x — число событий среди n независимых испытаний. Наибольшее p, при котором
    P(X <= x | n, p) >= alpha. Бисекция, 200 шагов.
    """
    if len(inputs) != 2:
        raise CalcError("clopper_pearson_upper: ожидаются входы [x, n]")
    x, n = _int(inputs[0], "x"), _int(inputs[1], "n")
    alpha = float(_alpha(params))
    if not (0 <= x <= n) or n == 0:
        raise CalcError("clopper_pearson_upper: требуется 0 <= x <= n, n > 0")
    if x == n:
        return 1.0
    lo, hi = x / n, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if _binom_cdf(x, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


# ---------- BLINDSPOT: конечная совокупность, выборка без возвращения ----------

def _hyper_cdf(N: int, M: int, n: int, k: int) -> Fraction:
    """P(K <= k), K ~ Hypergeometric(N, M, n). Точная рациональная арифметика."""
    if not (0 <= M <= N and 0 <= n <= N):
        raise CalcError("гипергеометрическое распределение: параметры вне области")
    lo = max(0, n - (N - M))
    hi = min(k, M, n)
    if hi < lo:
        return Fraction(0)
    num = sum(comb(M, j) * comb(N - M, n - j) for j in range(lo, hi + 1))
    return Fraction(num, comb(N, n))


def fnr_threshold_count(inputs, params):
    """[T1], tau -> m* = floor(tau * T1 / (1 - tau)).

    FNR = M / (M + T1) <= tau  <=>  M <= m*.
    """
    (t1,) = inputs if len(inputs) == 1 else (None,)
    if t1 is None:
        raise CalcError("fnr_threshold_count: ожидается один вход [T1]")
    T1 = _int(t1, "T1")
    if "tau" not in params:
        raise CalcError("не задан параметр tau")
    tau = _q(params["tau"])
    if not 0 < tau < 1 or T1 < 0:
        raise CalcError("fnr_threshold_count: параметры вне области")
    return int((tau * T1 / (1 - tau)).__floor__())


def hypergeom_upper_bound(inputs, params):
    """[N0, n, k], alpha -> M_U = max{m : P(K <= k | N0, m, n) > alpha}.

    Односторонняя верхняя граница уровня 1 - alpha для числа положительных
    в неотобранной совокупности размера N0.
    """
    if len(inputs) != 3:
        raise CalcError("hypergeom_upper_bound: ожидаются входы [N0, n, k]")
    N0, n, k = (_int(x, s) for x, s in zip(inputs, ("N0", "n", "k")))
    alpha = _alpha(params)
    if not (0 <= k <= n <= N0):
        raise CalcError("hypergeom_upper_bound: требуется 0 <= k <= n <= N0")
    lo, hi = k, N0 - (n - k)  # допустимые значения M при наблюдённом k
    # cdf не возрастает по M; при M = k она равна 1 > alpha
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _hyper_cdf(N0, mid, n, k) > alpha:
            lo = mid
        else:
            hi = mid - 1
    return lo


def hypergeom_support_pvalue(inputs, params):
    """[N0, n, k, m_star] -> P(K <= k | M = m_star + 1).

    Утверждение M <= m_star поддержано на уровне alpha, если значение <= alpha.
    """
    if len(inputs) != 4:
        raise CalcError("hypergeom_support_pvalue: ожидаются входы [N0, n, k, m_star]")
    N0, n, k, m_star = (_int(x, s) for x, s in zip(inputs, ("N0", "n", "k", "m_star")))
    if not (0 <= k <= n <= N0) or not (0 <= m_star < N0):
        raise CalcError("hypergeom_support_pvalue: параметры вне области")
    return float(_hyper_cdf(N0, m_star + 1, n, k))


def hypergeom_refute_pvalue(inputs, params):
    """[N0, n, k, m_star] -> P(K >= k | M = m_star).

    Утверждение M <= m_star опровергнуто на уровне alpha, если значение <= alpha.
    """
    if len(inputs) != 4:
        raise CalcError("hypergeom_refute_pvalue: ожидаются входы [N0, n, k, m_star]")
    N0, n, k, m_star = (_int(x, s) for x, s in zip(inputs, ("N0", "n", "k", "m_star")))
    if not (0 <= k <= n <= N0) or not (0 <= m_star <= N0):
        raise CalcError("hypergeom_refute_pvalue: параметры вне области")
    if k == 0:
        return 1.0
    return float(1 - _hyper_cdf(N0, m_star, n, k - 1))


def hypergeom_min_n_support(inputs, params):
    """[N0, m_star], alpha, k -> min n : P(K <= k | M = m_star + 1, n) <= alpha.

    Минимальный объём простой случайной выборки без возвращения, при котором
    k положительных в выборке достаточно, чтобы поддержать M <= m_star.
    """
    if len(inputs) != 2:
        raise CalcError("hypergeom_min_n_support: ожидаются входы [N0, m_star]")
    N0, m_star = _int(inputs[0], "N0"), _int(inputs[1], "m_star")
    alpha = _alpha(params)
    k = _int(params.get("k", 0), "k")
    if not (0 <= m_star < N0) or k < 0:
        raise CalcError("hypergeom_min_n_support: параметры вне области")
    if m_star + 1 <= k:
        raise CalcError("hypergeom_min_n_support: при таком k поддержка невозможна")
    lo, hi = k, N0  # cdf не возрастает по n; при n = N0 она равна 0
    while lo < hi:
        mid = (lo + hi) // 2
        if _hyper_cdf(N0, m_star + 1, mid, k) <= alpha:
            hi = mid
        else:
            lo = mid + 1
    return lo


REGISTRY = {
    "difference": difference,
    "pct_change": pct_change,
    "ratio": ratio,
    "mean": mean,
    "pass_through": pass_through,
    "jevons_index": jevons_index,
    "outcome_set_sign": outcome_set_sign,
    "clopper_pearson_upper": clopper_pearson_upper,
    "fnr_threshold_count": fnr_threshold_count,
    "hypergeom_upper_bound": hypergeom_upper_bound,
    "hypergeom_support_pvalue": hypergeom_support_pvalue,
    "hypergeom_refute_pvalue": hypergeom_refute_pvalue,
    "hypergeom_min_n_support": hypergeom_min_n_support,
}


def known(name: str, version: str) -> bool:
    return version == VERSION and name in REGISTRY


def compute(name: str, version: str, inputs: list, params: dict):
    if not known(name, version):
        raise CalcError(f"неизвестная функция {name}@{version}")
    return REGISTRY[name](list(inputs), dict(params))


def close(a, b) -> bool:
    """Сравнение заявленного и пересчитанного значения."""
    if isinstance(a, bool) or isinstance(b, bool):
        return False
    if isinstance(a, int) and isinstance(b, int):
        return a == b
    a, b = float(a), float(b)
    return abs(a - b) <= REL_TOL * max(1.0, abs(a), abs(b))
