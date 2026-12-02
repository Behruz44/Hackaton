"""Эталон W2 для F3: независимая реализация процедуры mc_screen/SPEC.md 0.1.1 (разделы 5–9) по тексту SPEC.

Код mc_screen не импортируется и не читается. МНК — модифицированный Грам–Шмидт с повторным проходом;
бутстрап — §8 с генератором и порядком случайных чисел §8.2; Холм — §9. B1, B2, эпизоды и тексты не нужны
испытаниям и не реализованы.
"""
from __future__ import annotations

import hashlib
import math
import random
from operator import mul

DECLARED = {"lag_k": 3, "replicates": 999, "block_length": 4, "seed": 20261126, "alpha": 0.05,
            "rows": 36, "input_up": 12, "input_down": 12, "dead_zone": 0.005}
EPS_FIT = 1e-18
TAU_MIN = 1e-6


def _dot(a, b) -> float:
    return math.fsum(map(mul, a, b))


def _fdot(a, b) -> float:
    return sum(map(mul, a, b))


def seed_int(seed: int, pair_id: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}:{pair_id}".encode("utf-8")).digest()[:8], "big")


def prepare(output_price, input_price, K: int):
    """§5: приросты логарифмов, пригодные месяцы (индексы t)."""
    N = len(output_price)
    lp = [math.log(x) if x is not None else None for x in output_price]
    lc = [math.log(x) if x is not None else None for x in input_price]
    dp = [None] + [lp[t] - lp[t - 1] if lp[t] is not None and lp[t - 1] is not None else None for t in range(1, N)]
    dc = [None] + [lc[t] - lc[t - 1] if lc[t] is not None and lc[t - 1] is not None else None for t in range(1, N)]
    usable = [t for t in range(K + 1, N) if dp[t] is not None and all(dc[t - k] is not None for k in range(K + 1))]
    return dp, dc, usable


class QR:
    """Ортонормированный базис столбцов (МГШ с повторным проходом) и R."""

    def __init__(self, cols: list[list[float]]):
        self.p = len(cols)
        self.n = len(cols[0]) if cols else 0
        self.Q: list[list[float]] = []
        self.R = [[0.0] * self.p for _ in range(self.p)]
        self.rank_ok = True
        for j, a in enumerate(cols):
            v = list(a)
            for _pass in range(2):
                for i, q in enumerate(self.Q):
                    r = _dot(q, v)
                    self.R[i][j] += r
                    v = [vi - r * qi for vi, qi in zip(v, q)]
            nv = math.sqrt(_dot(v, v))
            self.R[j][j] = nv
            if nv == 0.0 or not math.isfinite(nv):
                self.rank_ok = False
                self.Q.append([0.0] * self.n)
            else:
                self.Q.append([vi / nv for vi in v])

    def rinv(self) -> list[list[float]]:
        p = self.p
        Ri = [[0.0] * p for _ in range(p)]
        for j in range(p - 1, -1, -1):
            Ri[j][j] = 1.0 / self.R[j][j]
            for i in range(j - 1, -1, -1):
                s = math.fsum(self.R[i][k] * Ri[k][j] for k in range(i + 1, j + 1))
                Ri[i][j] = -s / self.R[i][i]
        return Ri


def min_tau(cols: list[list[float]]) -> float:
    """§7.3: τ_j = 1/sqrt([(X̃ᵀX̃)⁻¹]_jj) по нормированным столбцам; 0 при вырожденности."""
    norms = [math.sqrt(_dot(c, c)) for c in cols]
    if any(nm == 0.0 for nm in norms) or len(cols[0]) < len(cols):
        return 0.0
    qr = QR([[x / nm for x in c] for c, nm in zip(cols, norms)])
    if not qr.rank_ok or any(abs(qr.R[j][j]) < 1e-300 for j in range(qr.p)):
        return 0.0
    Ri = qr.rinv()
    taus = []
    for j in range(qr.p):
        d = math.fsum(x * x for x in Ri[j])
        if not math.isfinite(d) or d <= 0:
            return 0.0
        taus.append(1.0 / math.sqrt(d))
    return min(taus)


def screen_pair(pair: dict, cfg: dict = DECLARED, with_p: bool = True) -> dict:
    """Одна пара: статус до поправки Холма (insufficient_data или tested), статистики, count_ge, p."""
    K, z = cfg["lag_k"], cfg["dead_zone"]
    dp, dc, usable = prepare(pair["output_price"], pair["input_price"], K)
    n = len(usable)
    n_up = sum(1 for t in usable if dc[t] > z)
    n_down = sum(1 for t in usable if dc[t] < -z)
    reasons = []
    if n < cfg["rows"]:
        reasons.append("too_few_rows")
    if n_up < cfg["input_up"]:
        reasons.append("too_few_input_up")
    if n_down < cfg["input_down"]:
        reasons.append("too_few_input_down")
    out = {"pair_id": pair["pair_id"], "n_months_used": n, "n_input_up": n_up, "n_input_down": n_down,
           "lag_k": K, "reasons": reasons, "cpt_up": None, "cpt_down": None, "asymmetry": None,
           "p_value": None, "t_stat": None, "count_ge": None, "near_ties": None, "degenerate": None,
           "first_month_used": usable[0] if usable else None, "last_month_used": usable[-1] if usable else None}
    if reasons:
        out["status"] = "insufficient_data"
        return out
    y = [dp[t] for t in usable]
    ones = [1.0] * n
    up = [[max(dc[t - k], 0.0) for t in usable] for k in range(K + 1)]
    dn = [[min(dc[t - k], 0.0) for t in usable] for k in range(K + 1)]
    sym = [[dc[t - k] for t in usable] for k in range(K + 1)]
    X = [ones] + up + dn
    X0 = [ones] + sym
    p = len(X)
    mt = min(min_tau(X), min_tau(X0))
    out["min_tau"] = mt
    if n < p or mt < TAU_MIN:
        out.update(status="insufficient_data", reasons=["collinear_design"])
        return out
    qr = QR(X)
    qty = [_dot(q, y) for q in qr.Q]
    Ri = qr.rinv()
    beta = [math.fsum(Ri[i][j] * qty[j] for j in range(p)) for i in range(p)]
    cpt_up = math.fsum(beta[1:K + 2])
    cpt_down = math.fsum(beta[K + 2:])
    A = cpt_up - cpt_down
    c = [0.0] + [1.0] * (K + 1) + [-1.0] * (K + 1)
    # g = R⁻ᵀ c: A = gᵀ(Qᵀy), v = gᵀg
    g = [math.fsum(Ri[i][j] * c[i] for i in range(p)) for j in range(p)]
    v = _dot(g, g)
    fit = [math.fsum(qty[j] * qr.Q[j][i] for j in range(p)) for i in range(n)]
    resid = [yi - fi for yi, fi in zip(y, fit)]
    rss = _dot(resid, resid)
    qr0 = QR(X0)
    qty0 = [_dot(q, y) for q in qr0.Q]
    fit0 = [math.fsum(qty0[j] * qr0.Q[j][i] for j in range(len(X0))) for i in range(n)]
    e0 = [yi - fi for yi, fi in zip(y, fit0)]
    rss0 = _dot(e0, e0)
    Y = _dot(y, y)
    R = cfg["replicates"]
    out.update(cpt_up=cpt_up, cpt_down=cpt_down, asymmetry=A, rss=rss, rss_symmetric=rss0,
               intercept=beta[0], degrees_of_freedom=n - p, n_parameters=p, status="tested")
    if rss0 <= EPS_FIT * Y:
        out.update(degenerate="symmetric_exact", t_stat=0.0, count_ge=R, near_ties=0, p_value=1.0)
        return out
    if rss <= EPS_FIT * Y:
        T = 0.0 if abs(A) <= 1e-9 else (math.inf if A > 0 else -math.inf)
        cge = 0 if T == math.inf else R
        out.update(degenerate="exact_fit", t_stat=None if math.isinf(T) else T, count_ge=cge, near_ties=0,
                   p_value=(1 + cge) / (R + 1))
        return out
    T = A / math.sqrt(rss / (n - p) * v)
    out["t_stat"] = T
    if not with_p:
        return out
    L = cfg["block_length"]
    B = -(-n // L)
    rng = random.Random(seed_int(cfg["seed"], pair["pair_id"]))
    thr = T - 1e-9 * max(1.0, abs(T))
    tie = 1e-6 * max(1.0, abs(T))
    Q = qr.Q
    cge = 0
    ties = 0
    for _r in range(R):
        u = []
        for _b in range(B):
            s = rng.randrange(n)
            u.extend(e0[(s + i) % n] for i in range(L))
        del u[n:]
        zz = [_fdot(q, u) for q in Q]
        As = _fdot(g, zz)
        rs = _fdot(u, u) - _fdot(zz, zz)
        if rs <= EPS_FIT * rss0:
            Ts = 0.0 if abs(As) <= 1e-9 else (math.inf if As > 0 else -math.inf)
        else:
            Ts = As / math.sqrt(rs / (n - p) * v)
        if Ts >= thr:
            cge += 1
        if abs(Ts - T) <= tie:
            ties += 1
    out.update(count_ge=cge, near_ties=ties, p_value=(1 + cge) / (R + 1))
    return out


def holm(pvals: list, m: int | None = None) -> list:
    """§9: p (или None) в порядке входа → p_adjusted (None для пар без p)."""
    m = len(pvals) if m is None else m
    idx = sorted((i for i, pv in enumerate(pvals) if pv is not None), key=lambda i: (pvals[i], i))
    out = [None] * len(pvals)
    run = 0.0
    for j, i in enumerate(idx):
        q = min(1.0, (m - j) * pvals[i])
        run = max(run, q)
        out[i] = run
    return out


def screen(pairs: list[dict], cfg: dict = DECLARED, family_size: int | None = None) -> list[dict]:
    res = [screen_pair(p, cfg) for p in pairs]
    adj = holm([r["p_value"] for r in res], family_size if family_size is not None else len(pairs))
    for r, a in zip(res, adj):
        r["p_adjusted"] = a
        if r["status"] != "insufficient_data":
            r["status"] = "signal" if a <= cfg["alpha"] else "no_signal"
    return res
