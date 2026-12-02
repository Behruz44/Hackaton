"""Собственные формулы функций реестра 0.2.0 по mc_contracts/CALC.md.

Гипергеометрические функции и fnr_threshold_count считаются в точной арифметике
(целые числа и Fraction). Пороги alpha и tau читаются как десятичные литералы
(Fraction(repr(x))), то есть 0.05 означает ровно 1/20.
"""
from fractions import Fraction
import math


class CalcError(Exception):
    """Расчёт невозможно воспроизвести: неверная арность, параметры, деление на ноль."""


INTEGER_FUNCTIONS = {"outcome_set_sign", "fnr_threshold_count", "hypergeom_upper_bound", "hypergeom_min_n_support"}
REGISTRY_VERSION = "0.2.0"
MASK = {"down": 1, "flat": 2, "up": 4}


def dec(x) -> Fraction:
    """Десятичное прочтение числа из JSON."""
    if isinstance(x, bool) or not isinstance(x, (int, float, Fraction)):
        raise CalcError(f"ожидалось число, получено {x!r}")
    if isinstance(x, Fraction):
        return x
    if isinstance(x, int):
        return Fraction(x)
    if not math.isfinite(x):
        raise CalcError("нечисловое значение")
    return Fraction(repr(x))


def as_count(x, name) -> int:
    f = dec(x)
    if f.denominator != 1 or f < 0:
        raise CalcError(f"{name} должно быть неотрицательным целым, получено {x!r}")
    return int(f)


def _need(inputs, n, name):
    if len(inputs) != n:
        raise CalcError(f"{name}: ожидалось входов {n}, получено {len(inputs)}")


def _param(params, key, default=None, required=True):
    if key in params:
        return params[key]
    if required and default is None:
        raise CalcError(f"нет параметра {key}")
    return default


def _f(x):
    if isinstance(x, Fraction):
        return float(x)
    return float(x)


def difference(inputs, params):
    _need(inputs, 2, "difference")
    return _f(inputs[0]) - _f(inputs[1])


def pct_change(inputs, params):
    _need(inputs, 2, "pct_change")
    x1, x0 = _f(inputs[0]), _f(inputs[1])
    if x0 == 0:
        raise CalcError("pct_change: деление на ноль")
    return (x1 - x0) / x0 * 100


def ratio(inputs, params):
    _need(inputs, 2, "ratio")
    a, b = _f(inputs[0]), _f(inputs[1])
    if b == 0:
        raise CalcError("ratio: деление на ноль")
    return a / b


def mean(inputs, params):
    if len(inputs) < 1:
        raise CalcError("mean: нет входов")
    return math.fsum(_f(x) for x in inputs) / len(inputs)


def pass_through(inputs, params):
    _need(inputs, 4, "pass_through")
    p1, p0, c1, c0 = (_f(x) for x in inputs)
    if c1 - c0 == 0:
        raise CalcError("pass_through: издержки не изменились, деление на ноль")
    return (p1 - p0) / (c1 - c0)


def jevons_index(inputs, params):
    if len(inputs) < 2 or len(inputs) % 2:
        raise CalcError("jevons_index: нужно чётное число входов (пары p1, p0)")
    base = _f(_param(params, "base", 100, required=False))
    n = len(inputs) // 2
    logs = []
    for i in range(n):
        p1, p0 = _f(inputs[2 * i]), _f(inputs[2 * i + 1])
        if p1 <= 0 or p0 <= 0:
            raise CalcError("jevons_index: цены должны быть положительны")
        logs.append(math.log(p1) - math.log(p0))
    return base * math.exp(math.fsum(logs) / n)


def outcome_set_sign(inputs, params):
    _need(inputs, 1, "outcome_set_sign")
    d = _param(params, "dead_zone")
    e = _param(params, "noise_halfwidth")
    if d is None or e is None:
        raise CalcError("outcome_set_sign: пороги не заданы")
    # ПРОЧТЕНИЕ: x, d, e берутся как точные значения чисел двойной точности, а x ± e считается
    # без округления (Fraction). Отличие от плавающей арифметики возможно только на границе порога.
    for v in (inputs[0], d, e):
        if isinstance(v, bool) or not isinstance(v, (int, float, Fraction)):
            raise CalcError("outcome_set_sign: вход или порог не число")
    x, d, e = Fraction(inputs[0]), Fraction(d), Fraction(e)
    if d < 0 or e < 0:
        raise CalcError("outcome_set_sign: отрицательный порог")
    mask = 0
    if x - e < -d:
        mask |= MASK["down"]
    if x - e <= d and x + e >= -d:
        mask |= MASK["flat"]
    if x + e > d:
        mask |= MASK["up"]
    return mask


def mask_to_labels(mask: int):
    return {lab for lab, bit in MASK.items() if mask & bit}


def labels_to_mask(labels):
    m = 0
    for lab in labels:
        if lab not in MASK:
            return None
        m |= MASK[lab]
    return m


def _binom_cdf(x, n, p):
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if x >= n else 0.0
    lp, lq = math.log(p), math.log1p(-p)
    terms = [math.lgamma(n + 1) - math.lgamma(j + 1) - math.lgamma(n - j + 1) + j * lp + (n - j) * lq for j in range(0, x + 1)]
    mx = max(terms)
    return min(1.0, math.exp(mx) * math.fsum(math.exp(t - mx) for t in terms))


def clopper_pearson_upper(inputs, params):
    _need(inputs, 2, "clopper_pearson_upper")
    x, n = as_count(inputs[0], "x"), as_count(inputs[1], "n")
    alpha = float(dec(_param(params, "alpha")))
    if x > n:
        raise CalcError("clopper_pearson_upper: x > n")
    if not 0 < alpha < 1:
        raise CalcError("alpha вне (0, 1)")
    if x == n:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if _binom_cdf(x, n, mid) >= alpha:
            lo = mid
        else:
            hi = mid
    return lo


def fnr_threshold_count(inputs, params):
    _need(inputs, 1, "fnr_threshold_count")
    t1 = as_count(inputs[0], "T1")
    tau = dec(_param(params, "tau"))
    if not 0 <= tau < 1:
        raise CalcError("tau вне [0, 1)")
    return math.floor(tau * t1 / (1 - tau))


# --- точная гипергеометрия -------------------------------------------------

def hyper_cdf_le(N0: int, M: int, n: int, k: int) -> Fraction:
    """P(K <= k | N0, M, n), точно."""
    if not (0 <= M <= N0 and 0 <= n <= N0):
        raise CalcError(f"недопустимые параметры гипергеометрии N0={N0}, M={M}, n={n}")
    if k < 0:
        return Fraction(0)
    lo = max(0, n - (N0 - M))
    hi = min(k, M, n)
    total = math.comb(N0, n)
    s = 0
    for j in range(lo, hi + 1):
        s += math.comb(M, j) * math.comb(N0 - M, n - j)
    return Fraction(s, total)


def hyper_sf_ge(N0, M, n, k) -> Fraction:
    return 1 - hyper_cdf_le(N0, M, n, k - 1)


def _hyp_inputs(inputs, names):
    vals = [as_count(v, nm) for v, nm in zip(inputs, names)]
    return vals


def hypergeom_upper_bound_exact(N0, n, k, alpha: Fraction) -> int:
    if n > N0 or k > n:
        raise CalcError("hypergeom_upper_bound: недопустимые n, k")
    # P(K<=k | m) не возрастает по m; ищем наибольшее m с P > alpha.
    if hyper_cdf_le(N0, N0, n, k) > alpha:
        return N0
    lo, hi = 0, N0  # P(lo) > alpha (P(0)=1), P(hi) <= alpha
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if hyper_cdf_le(N0, mid, n, k) > alpha:
            lo = mid
        else:
            hi = mid
    return lo


def hypergeom_upper_bound(inputs, params):
    _need(inputs, 3, "hypergeom_upper_bound")
    N0, n, k = _hyp_inputs(inputs, ["N0", "n", "k"])
    alpha = dec(_param(params, "alpha"))
    if not 0 < alpha < 1:
        raise CalcError("alpha вне (0, 1)")
    return hypergeom_upper_bound_exact(N0, n, k, alpha)


def support_pvalue_exact(N0, n, k, m_star) -> Fraction:
    if m_star + 1 > N0 or n > N0 or k > n:
        raise CalcError("hypergeom_support_pvalue: недопустимые параметры")
    return hyper_cdf_le(N0, m_star + 1, n, k)


def refute_pvalue_exact(N0, n, k, m_star) -> Fraction:
    if m_star > N0 or n > N0 or k > n:
        raise CalcError("hypergeom_refute_pvalue: недопустимые параметры")
    return hyper_sf_ge(N0, m_star, n, k)


def hypergeom_support_pvalue(inputs, params):
    _need(inputs, 4, "hypergeom_support_pvalue")
    return support_pvalue_exact(*_hyp_inputs(inputs, ["N0", "n", "k", "m_star"]))


def hypergeom_refute_pvalue(inputs, params):
    _need(inputs, 4, "hypergeom_refute_pvalue")
    return refute_pvalue_exact(*_hyp_inputs(inputs, ["N0", "n", "k", "m_star"]))


def min_n_support_exact(N0, m_star, alpha: Fraction, k: int) -> int:
    M = m_star + 1
    if M > N0:
        raise CalcError("hypergeom_min_n_support: m_star + 1 > N0")
    if hyper_cdf_le(N0, M, N0, k) > alpha:
        raise CalcError("hypergeom_min_n_support: нет объёма, достаточного для поддержки")
    lo, hi = 0, N0  # P(lo) = 1 > alpha, P(hi) <= alpha
    if hyper_cdf_le(N0, M, 0, k) <= alpha:
        return 0
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if hyper_cdf_le(N0, M, mid, k) <= alpha:
            hi = mid
        else:
            lo = mid
    return hi


def hypergeom_min_n_support(inputs, params):
    _need(inputs, 2, "hypergeom_min_n_support")
    N0, m_star = _hyp_inputs(inputs, ["N0", "m_star"])
    alpha = dec(_param(params, "alpha"))
    k = as_count(_param(params, "k"), "k")
    if not 0 < alpha < 1:
        raise CalcError("alpha вне (0, 1)")
    return min_n_support_exact(N0, m_star, alpha, k)


FUNCTIONS = {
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

ALLOWED_PARAMS = {
    "difference": set(), "pct_change": set(), "ratio": set(), "mean": set(), "pass_through": set(),
    "jevons_index": {"base"}, "outcome_set_sign": {"dead_zone", "noise_halfwidth"},
    "clopper_pearson_upper": {"alpha"}, "fnr_threshold_count": {"tau"}, "hypergeom_upper_bound": {"alpha"},
    "hypergeom_support_pvalue": set(), "hypergeom_refute_pvalue": set(), "hypergeom_min_n_support": {"alpha", "k"},
}


def in_registry(name, version) -> bool:
    return name in FUNCTIONS and version == REGISTRY_VERSION


def compute(name, inputs, params):
    unknown = set(params) - ALLOWED_PARAMS[name]
    if unknown:
        raise CalcError(f"{name}: неизвестные параметры {sorted(unknown)}")
    return FUNCTIONS[name](inputs, params)


def values_match(declared, recomputed, name) -> bool:
    """CALC.md: целые — точное равенство, иначе |a-b| <= 1e-9 * max(1, |a|, |b|)."""
    if name in INTEGER_FUNCTIONS:
        try:
            return dec(declared) == Fraction(recomputed)
        except CalcError:
            return False
    a = float(declared)
    b = float(recomputed)
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
