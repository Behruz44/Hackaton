"""W7: собственные средства пересчёта. Не импортирует mc_mvp и пакеты mc_* (проверяется в expect.py и run.py)."""
from __future__ import annotations

import hashlib
import json
import re
from fractions import Fraction
from math import comb
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "data/raw/siat_1329_20261125/sdmx_data_1329.json"
EVID = REPO / "evidence/w7/mvp"
EXP_DIR = EVID / "expectations"
KEY_RE = re.compile(r"^(\d{4})-[МM](\d{2})$")        # в файле встречаются кириллическая «М» (2021) и латинская «M»


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p) -> str:
    return sha256_bytes(Path(p).read_bytes())


def load_raw(path=RAW):
    """(метаданные, {название_ru: {'code','name_uz','name_en','vals': {'ГГГГ-ММ': Fraction|None}}}, порядок названий).

    Значение 0 в файле означает «цены нет» (сезонный пропуск, см. примечание в метаданных): кладём None."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    assert isinstance(doc, list) and len(doc) == 1
    meta, rows = doc[0]["metadata"], doc[0]["data"]
    out, order = {}, []
    for r in rows:
        vals = {}
        for k, v in r.items():
            m = KEY_RE.match(k)
            if m:
                key = f"{m.group(1)}-{m.group(2)}"
                assert key not in vals, "повтор месяца"
                vals[key] = None if v == 0 else Fraction(repr(v))
        name = r["Klassifikator_ru"]
        assert name not in out
        out[name] = {"code": r["Code"], "name_uz": r["Klassifikator"], "name_en": r["Klassifikator_en"], "vals": vals}
        order.append(name)
    return meta, out, order


def month_range(a: str, b: str):
    y, m = int(a[:4]), int(a[5:])
    while f"{y:04d}-{m:02d}" <= b:
        yield f"{y:04d}-{m:02d}"
        y, m = y + (m == 12), m % 12 + 1


def decimals_of(x) -> int:
    """Число знаков после запятой, как число названо (число или строка с запятой/точкой)."""
    s = x.strip().replace(",", ".") if isinstance(x, str) else repr(x)
    return len(s.split(".")[1]) if "." in s else 0


def fr(x) -> Fraction:
    return Fraction(x.strip().replace(",", ".")) if isinstance(x, str) else Fraction(repr(x))


# ---------- гипергеометрия: точная ----------

def hyp_cdf(N: int, M: int, n: int, k: int) -> Fraction:
    """P(K <= k), K — число «положительных» в выборке n без возвращения из N, где M положительных."""
    lo = max(0, n - (N - M))
    hi = min(k, M, n)
    if hi < lo:
        return Fraction(0)
    return Fraction(sum(comb(M, j) * comb(N - M, n - j) for j in range(lo, hi + 1)), comb(N, n))


def m_star(tau, t1: int) -> int:
    t = Fraction(str(tau))
    return int((t * t1 / (1 - t)) // 1)


def p_support(N0, n, k, ms) -> Fraction:
    return hyp_cdf(N0, ms + 1, n, k)


def p_refute(N0, n, k, ms) -> Fraction:
    """P(K >= k | M = m*)."""
    if k == 0:
        return Fraction(1)
    return 1 - hyp_cdf(N0, ms, n, k - 1)


def min_n_support(N0, ms, level: Fraction, k: int, scan_limit: int = 800):
    """Минимальный n >= k с P(K<=k | M=m*+1, n) <= level. Возвращает (n, как найден).

    При N0 <= scan_limit — полный перебор n от k до N0 (монотонность не предполагается);
    иначе — двоичный поиск и затем проверка соседей: p(n) <= level и p(n-1) > level."""
    if N0 <= scan_limit:
        for n in range(k, N0 + 1):
            if hyp_cdf(N0, ms + 1, n, k) <= level:
                return n, "перебор"
        return None, "перебор"
    lo, hi = k, N0
    while lo < hi:
        mid = (lo + hi) // 2
        if hyp_cdf(N0, ms + 1, mid, k) <= level:
            hi = mid
        else:
            lo = mid + 1
    n = lo
    assert hyp_cdf(N0, ms + 1, n, k) <= level and (n == k or hyp_cdf(N0, ms + 1, n - 1, k) > level)
    return n, "двоичный поиск + проверка соседей"


def m_upper(N0, n, k, level: Fraction, scan_limit: int = 800):
    """max{m : P(K<=k | N0, m, n) > level}."""
    top = N0 - (n - k)
    if N0 <= scan_limit:
        best = None
        for m in range(k, top + 1):
            if hyp_cdf(N0, m, n, k) > level:
                best = m
        return best, "перебор"
    lo, hi = k, top
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if hyp_cdf(N0, mid, n, k) > level:
            lo = mid
        else:
            hi = mid - 1
    assert hyp_cdf(N0, lo, n, k) > level and (lo == top or hyp_cdf(N0, lo + 1, n, k) <= level)
    return lo, "двоичный поиск + проверка соседей"
