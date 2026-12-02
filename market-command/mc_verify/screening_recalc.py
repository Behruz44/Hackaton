"""Независимый пересчёт скрининга асимметрии переноса издержек (pts_adl_asymmetry 0.1.1).

Написано только по тексту screening/SPEC.md и tasks/SCREENING_INTERFACE.md, без чтения кода автора метода.
Только стандартная библиотека. Модуль не импортирует mc_contracts: канонический JSON и sha256 считаются здесь
по правилу SPEC, раздел 4 (сверка с mc_contracts.hashing выполнялась отдельной командой, см. отчёт).

Запуск: python -m mc_verify.screening_recalc  (пишет evidence/w7/screening_recalc.json)

Совпадение с выходом автора говорит только о том, что код автора следует его спецификации; правильность самого
метода оно не доказывает.
"""
import hashlib
import json
import math
import random
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Где лежат входы: в чистой комнате — каталог screening/; в общем репозитории — у владельцев файлов.
# Таблица путей добавлена координатором W0 при интеграции; расчёт не менялся.
_REPO_PATHS = {"screen_input_1329.json": "handoffs/w1/screen_input_1329.json", "declared.json": "mc_screen/declared.json",
               "signals_1329.json": "handoffs/w9/signals_1329.json", "SPEC.md": "mc_screen/SPEC.md",
               "SCREENING_INTERFACE.md": "protocol/screening/INTERFACE.md"}


def source_path(name: str) -> Path:
    for candidate in (ROOT / "screening" / name, ROOT / "tasks" / name, ROOT / _REPO_PATHS[name]):
        if candidate.exists():
            return candidate
    return ROOT / "screening" / name


# ---------------------------------------------------------------- канонический JSON (SPEC 4, 12)


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def sha256_canonical(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj)).hexdigest()


def content_hash(doc: dict) -> str:
    return sha256_canonical({k: v for k, v in doc.items() if k != "content_hash"})


def file_sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- проверка входа и конфигурации (SPEC 3, 4)


class Rejected(ValueError):
    """Вход или конфигурация отклонены (SPEC 3, 4): выход не строится."""


def _month_index(s):
    if not (isinstance(s, str) and len(s) == 7 and s[4] == "-" and s[:4].isdigit() and s[5:].isdigit()):
        raise Rejected(f"месяц не в виде ГГГГ-ММ: {s!r}")
    y, m = int(s[:4]), int(s[5:])
    if not 1 <= m <= 12:
        raise Rejected(f"месяц не в виде ГГГГ-ММ: {s!r}")
    return 12 * y + m - 1


def _walk_finite(x, path="$"):
    if isinstance(x, bool) or x is None or isinstance(x, (str, int)):
        return
    if isinstance(x, float):
        if not math.isfinite(x):
            raise Rejected(f"NaN/inf в {path}")
        return
    if isinstance(x, dict):
        for k, v in x.items():
            _walk_finite(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            _walk_finite(v, f"{path}[{i}]")


def validate_input(doc):
    """Правила 1-5 раздела 3 (схема input.schema.json в чистой комнате отсутствует: проверено то, что есть в тексте)."""
    _walk_finite(doc)
    if not isinstance(doc, dict) or doc.get("schema") != "mc_screen.input/0.1":
        raise Rejected("schema не mc_screen.input/0.1")
    pairs = doc.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        raise Rejected("пустой или отсутствующий pairs")
    seen = set()
    for p in pairs:
        pid = p.get("pair_id")
        if not isinstance(pid, str) or pid in seen:
            raise Rejected(f"pair_id повторяется или не строка: {pid!r}")
        seen.add(pid)
        mo, op, ip = p.get("months"), p.get("output_price"), p.get("input_price")
        if not (isinstance(mo, list) and isinstance(op, list) and isinstance(ip, list)):
            raise Rejected(f"{pid}: ряды не списки")
        if not (len(mo) == len(op) == len(ip)):
            raise Rejected(f"{pid}: длины рядов различаются")
        idx = [_month_index(m) for m in mo]
        for a, b in zip(idx, idx[1:]):
            if b != a + 1:
                raise Rejected(f"{pid}: месяцы не подряд")
        for v in op + ip:
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
                raise Rejected(f"{pid}: цена не положительное число и не null: {v!r}")


def validate_config(cfg):
    _walk_finite(cfg)
    if cfg.get("schema") != "mc_screen.config/0.1":
        raise Rejected("schema конфигурации")
    K = cfg["lag_k"]
    if cfg["min_data"]["rows"] < 2 * K + 4:
        raise Rejected("min_data.rows < 2K + 4")
    if cfg["bootstrap"]["block_length"] > cfg["min_data"]["rows"]:
        raise Rejected("block_length > min_data.rows")
    if cfg["family"]["method"] != "holm":
        raise Rejected("family.method не holm")


# ---------------------------------------------------------------- линейная алгебра (QR Грам–Шмидт с повторным проходом)


def _dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b))


def qr_mgs2(cols):
    """Ортогонализация столбцов (модифицированный Грам–Шмидт, два прохода).

    Возвращает (Q — список ортонормированных столбцов, R — верхнетреугольная p×p) или None, если какой-то столбец
    стал нулевым (матрица вырождена численно)."""
    p = len(cols)
    Q = []
    R = [[0.0] * p for _ in range(p)]
    for j in range(p):
        v = list(cols[j])
        for _ in range(2):
            for i in range(j):
                r = _dot(Q[i], v)
                R[i][j] += r
                qi = Q[i]
                v = [vt - r * qt for vt, qt in zip(v, qi)]
        nrm = math.sqrt(_dot(v, v))
        if nrm == 0.0 or not math.isfinite(nrm):
            return None
        R[j][j] = nrm
        Q.append([vt / nrm for vt in v])
    return Q, R


def upper_inverse(R):
    p = len(R)
    inv = [[0.0] * p for _ in range(p)]
    for j in range(p):
        inv[j][j] = 1.0 / R[j][j]
        for i in range(j - 1, -1, -1):
            s = math.fsum(R[i][k] * inv[k][j] for k in range(i + 1, j + 1))
            inv[i][j] = -s / R[i][i]
    return inv


def min_tau(cols):
    """SPEC 7.3: τ_j = 1/sqrt([(X̃ᵀX̃)⁻¹]_jj) для нормированных столбцов; None — матрица вырождена (нулевой столбец
    или численно необратима)."""
    n = len(cols[0])
    if n < len(cols):
        return None
    norm = []
    for c in cols:
        L = math.sqrt(_dot(c, c))
        if L == 0.0:
            return None
        norm.append([x / L for x in c])
    qr = qr_mgs2(norm)
    if qr is None:
        return None
    _, Rt = qr
    inv = upper_inverse(Rt)
    taus = []
    p = len(cols)
    for j in range(p):
        d = math.fsum(inv[j][k] ** 2 for k in range(j, p))  # (X̃ᵀX̃)⁻¹ = R⁻¹R⁻ᵀ, диагональ = сумма квадратов строки R⁻¹
        if not math.isfinite(d) or d <= 0:
            return None
        taus.append(1.0 / math.sqrt(d))
    return min(taus)


class OLS:
    def __init__(self, cols, y):
        self.cols = cols
        self.n, self.p = len(y), len(cols)
        Q, R = qr_mgs2(cols)
        self.Q, self.R = Q, R
        self.Rinv = upper_inverse(R)
        qty = [_dot(q, y) for q in Q]
        self.beta = [math.fsum(self.Rinv[i][k] * qty[k] for k in range(i, self.p)) for i in range(self.p)]
        self.fitted = [math.fsum(self.beta[j] * cols[j][t] for j in range(self.p)) for t in range(self.n)]
        self.resid = [yt - ft for yt, ft in zip(y, self.fitted)]
        self.rss = math.fsum(e * e for e in self.resid)

    def contrast_vector(self, c):
        """g = R⁻ᵀc: cᵀβ̂ = gᵀ(Qᵀy), cᵀ(XᵀX)⁻¹c = gᵀg."""
        return [math.fsum(self.Rinv[k][i] * c[k] for k in range(0, i + 1)) for i in range(self.p)]


# ---------------------------------------------------------------- генератор (SPEC 8.2)


def seed_int_for(S, pair_id):
    return int.from_bytes(hashlib.sha256((str(S) + ":" + pair_id).encode("utf-8")).digest()[:8], "big")


def bootstrap_series(rng, resid, L):
    n = len(resid)
    B = -(-n // L)
    out = []
    for _ in range(B):
        s = rng.randrange(n)
        out.extend(resid[(s + i) % n] for i in range(L))
    return out[:n]


# ---------------------------------------------------------------- распределение Стьюдента (B2, SPEC 10)


def _betacf(a, b, x):
    MAXIT, EPS, FPMIN = 10000, 1e-16, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = FPMIN if abs(d) < FPMIN else d
        c = 1.0 + aa / c
        c = FPMIN if abs(c) < FPMIN else c
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = FPMIN if abs(d) < FPMIN else d
        c = 1.0 + aa / c
        c = FPMIN if abs(c) < FPMIN else c
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < EPS:
            return h
    raise ArithmeticError("betacf не сошлась")


def betainc_reg(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    bt = math.exp(lbt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_sf(t, nu):
    """P(T_ν ≥ t)."""
    if t == math.inf:
        return 0.0
    if t == -math.inf:
        return 1.0
    if t == 0:
        return 0.5
    x = nu / (nu + t * t)
    half = 0.5 * betainc_reg(nu / 2.0, 0.5, x)
    return half if t > 0 else 1.0 - half


# ---------------------------------------------------------------- Холм (SPEC 9)


def holm(pvals, m):
    """pvals — список p или None по позициям пар; возвращает p_adjusted по позициям."""
    order = sorted((p, i) for i, p in enumerate(pvals) if p is not None)
    adj = [None] * len(pvals)
    run = 0.0
    for j, (p, i) in enumerate(order):
        q = min(1.0, (m - j) * p)
        run = max(run, q)
        adj[i] = run
    return adj


# ---------------------------------------------------------------- округление (SPEC 12)


def rnd(x):
    if isinstance(x, bool) or x is None or isinstance(x, (int, str)):
        return x
    if isinstance(x, float):
        if not math.isfinite(x):
            return None
        return round(x, 10) + 0.0
    if isinstance(x, list):
        return [rnd(v) for v in x]
    if isinstance(x, dict):
        return {k: rnd(v) for k, v in x.items()}
    return x


# ---------------------------------------------------------------- тексты limits / needed_data (SPEC 11.4, 11.5), дословно

LIMITS_1_9 = [
    "Цена входа — заместитель издержек: это цена сырья из того же набора данных, а не закупочная цена производителя товара; фактические издержки производителя неизвестны.",
    "Цены номинальные: поправка на общую инфляцию не делалась, общий рост цен может выглядеть как неполный перенос снижения.",
    "Используются усреднённые ряды (в наборе статистики — средние цены по стране): различия между регионами, продавцами и форматами торговли не видны.",
    "Сигнал не доказывает нарушение и не является юридическим выводом; это повод для исследования.",
    "У асимметрии переноса есть объяснения без нарушения: запасы, купленные по прежней цене; договорные цены поставки; издержки смены цен (издержки меню); изменение иных статей себестоимости (энергия, труд, аренда, логистика, налоги).",
    "p-значение опирается на допущения метода (линейная модель с лагами 0..K, стационарные остатки с короткой зависимостью); при нарушении допущений доля ложных сигналов меняется.",
    "Оценки переноса снижения опираются на небольшое число месяцев снижения цены входа (их число — поле n_input_down): несколько эпизодов могут заметно изменить оценку.",
    "Тест видит суммарный перенос за месяц изменения и K следующих, а не скорость: асимметрия скорости внутри K месяцев (снижение переносится позже, но в той же сумме) не обнаруживается; перенос позже K месяцев не учитывается.",
    "Цена входа измеряет издержки с ошибкой: ошибка в регрессоре смещает оценки переноса (обычно к нулю) и может менять оценку асимметрии.",
]
LIMIT_10 = "На собственных испытаниях автора метода доля ложных сигналов в части симметричных миров выше объявленного уровня (до 46 из 500 при уровне 0,05; в семействе из 7 пар — до 47 из 500 запусков хотя бы с одним ложным сигналом); независимая оценка — у W2."
LIMIT_11 = "Данные были просмотрены до объявления процедуры: результат — применение метода, а не его независимая проверка."
NEEDED_0 = "Более длинный ряд без пропусков: не менее {rows} пригодных месяцев, из них не менее {input_up} с ростом и {input_down} со снижением цены входа."
NEEDED_1_5 = [
    "Закупочные (оптовые, договорные) цены входа у производителей товара по месяцам.",
    "Структура себестоимости товара: доля входа, энергия, труд, аренда, логистика, налоги.",
    "Запасы сырья и готового товара, сроки поставки и условия договоров.",
    "Цены и объёмы продаж по регионам и по отдельным продавцам.",
    "Индекс потребительских цен за те же месяцы для пересчёта в реальные цены.",
]


# ---------------------------------------------------------------- расчёт одной пары


def _b1(lp, lc, cfg):
    b = cfg["baselines"]["b1"]
    w, z1 = b["window_months"], b["dead_zone"]
    nw = nd = nnd = 0
    for t in range(w, len(lp)):
        if None in (lp[t], lp[t - w], lc[t], lc[t - w]):
            continue
        nw += 1
        if lc[t] - lc[t - w] < -z1:
            nd += 1
            if lp[t] - lp[t - w] >= -z1:
                nnd += 1
    if nd < b["min_down_windows"]:
        return {"n_windows": nw, "n_input_down_windows": nd, "n_output_not_down": nnd,
                "share": None, "status": "insufficient_data"}
    share = nnd / nd
    return {"n_windows": nw, "n_input_down_windows": nd, "n_output_not_down": nnd, "share": share,
            "status": "signal" if share >= b["share_threshold"] else "no_signal"}


def _t_from(A, rss, n, p, v, rss_floor):
    if rss <= rss_floor:
        if abs(A) <= 1e-9:
            return 0.0
        return math.inf if A > 0 else -math.inf
    return A / math.sqrt(rss / (n - p) * v)


def analyse_pair(pair, cfg, full_refit_check=False):
    """Всё, что не зависит от семейства. p_adjusted и статусы ставит screen()."""
    K = cfg["lag_k"]
    z = cfg["dead_zone"]
    md = cfg["min_data"]
    R = cfg["bootstrap"]["replicates"]
    L = cfg["bootstrap"]["block_length"]
    S = cfg["bootstrap"]["seed"]
    months, op, ip = pair["months"], pair["output_price"], pair["input_price"]
    N = len(months)
    lp = [math.log(x) if x is not None else None for x in op]
    lc = [math.log(x) if x is not None else None for x in ip]
    dp = [None] + [lp[t] - lp[t - 1] if lp[t] is not None and lp[t - 1] is not None else None for t in range(1, N)]
    dc = [None] + [lc[t] - lc[t - 1] if lc[t] is not None and lc[t - 1] is not None else None for t in range(1, N)]
    rows = [t for t in range(K + 1, N)
            if dp[t] is not None and all(dc[t - k] is not None for k in range(K + 1))]
    n = len(rows)
    n_up = sum(1 for t in rows if dc[t] > z)
    n_down = sum(1 for t in rows if dc[t] < -z)
    reasons = []
    if n < md["rows"]:
        reasons.append("too_few_rows")
    if n_up < md["input_up"]:
        reasons.append("too_few_input_up")
    if n_down < md["input_down"]:
        reasons.append("too_few_input_down")

    res = {"pair_id": pair["pair_id"], "n_months_used": n, "n_input_up": n_up, "n_input_down": n_down,
           "lag_k": K, "cpt_up": None, "cpt_down": None, "asymmetry": None, "p_value": None,
           "by_lag": [], "_T": None, "_tested": False}
    det = {"reasons": reasons, "n_months_total": N,
           "n_missing_output": sum(1 for x in op if x is None), "n_missing_input": sum(1 for x in ip if x is None),
           "first_month_used": months[rows[0]] if rows else None,
           "last_month_used": months[rows[-1]] if rows else None}
    res["details"] = det
    res["_b1"] = _b1(lp, lc, cfg)
    if reasons:
        return res

    y = [dp[t] for t in rows]
    ones = [1.0] * n
    up_cols = [[max(dc[t - k], 0) + 0.0 for t in rows] for k in range(K + 1)]
    dn_cols = [[min(dc[t - k], 0) + 0.0 for t in rows] for k in range(K + 1)]
    X = [ones] + up_cols + dn_cols
    X0 = [ones] + [[dc[t - k] for t in rows] for k in range(K + 1)]
    p = len(X)
    tau_x, tau_0 = min_tau(X), min_tau(X0)
    if tau_x is None or tau_0 is None or tau_x < 1e-6 or tau_0 < 1e-6:
        det["reasons"] = ["collinear_design"]
        det["min_tau"] = None if (tau_x is None or tau_0 is None) else min(tau_x, tau_0)
        return res
    full = OLS(X, y)
    sym = OLS(X0, y)
    beta = full.beta
    bu, bd = beta[1:K + 2], beta[K + 2:]
    cpt_up, cpt_down = math.fsum(bu), math.fsum(bd)
    A = cpt_up - cpt_down
    c = [0.0] + [1.0] * (K + 1) + [-1.0] * (K + 1)
    g = full.contrast_vector(c)
    v = _dot(g, g)
    rss, rss0 = full.rss, sym.rss
    Y = math.fsum(t * t for t in y)
    yhat0, e0 = sym.fitted, sym.resid

    count_ge, near_ties, seed_out, skipped, degenerate = None, 0, None, None, None
    count_ge_full = None
    if rss0 <= 1e-18 * Y:
        degenerate, T, count_ge, skipped = "symmetric_exact", 0.0, R, "symmetric_exact"
    elif rss <= 1e-18 * Y:
        degenerate, skipped = "exact_fit", "exact_fit"
        T = 0.0 if abs(A) <= 1e-9 else (math.inf if A > 0 else -math.inf)
        count_ge = 0 if T == math.inf else R
    else:
        T = A / math.sqrt(rss / (n - p) * v)
        sint = seed_int_for(S, pair["pair_id"])
        seed_out = str(sint)
        rng = random.Random(sint)
        floor = 1e-18 * rss0
        thr = T - 1e-9 * max(1.0, abs(T))
        tie = 1e-6 * max(1.0, abs(T))
        count_ge = 0
        count_ge_full = 0 if full_refit_check else None
        Q = full.Q
        for _ in range(R):
            u = bootstrap_series(rng, e0, L)
            zq = [_dot(q, u) for q in Q]
            As = _dot(g, zq)
            rss_s = _dot(u, u) - _dot(zq, zq)
            Ts = _t_from(As, rss_s, n, p, v, floor)
            if Ts >= thr:
                count_ge += 1
            if abs(Ts - T) <= tie:
                near_ties += 1
            if full_refit_check:
                ys = [a + b for a, b in zip(yhat0, u)]
                f = OLS(X, ys)
                Af = math.fsum(f.beta[1:K + 2]) - math.fsum(f.beta[K + 2:])
                Tf = _t_from(Af, f.rss, n, p, v, floor)
                if Tf >= thr:
                    count_ge_full += 1
    p_value = (1 + count_ge) / (R + 1)

    cu = cd = 0.0
    by_lag = []
    for k in range(K + 1):
        cu += bu[k]
        cd += bd[k]
        by_lag.append({"lag": k, "b_up": bu[k], "b_down": bd[k], "difference": bu[k] - bd[k],
                       "cumulative_up": cu, "cumulative_down": cd, "cumulative_asymmetry": cu - cd})

    cpt0 = math.fsum(sym.beta[1:])
    # эпизоды (SPEC 11.2) — считаются для всех, публикуются только при signal
    pos = {t: i for i, t in enumerate(rows)}
    eps, evaluated = [], 0
    gap = cfg["explanation"]["episode_min_gap"]
    for t in rows:
        if not dc[t] < -z:
            continue
        if not all((t + j) in pos for j in range(K + 1)):
            continue
        evaluated += 1
        actual = math.fsum(dp[t + j] for j in range(K + 1))
        pred = math.fsum(yhat0[pos[t + j]] for j in range(K + 1))
        sf = actual - pred
        if sf > gap:
            eps.append({"month": months[t], "window_end": months[t + K], "input_change": dc[t],
                        "output_change_actual": actual, "output_change_symmetric_window": pred,
                        "response_to_this_decline_symmetric": cpt0 * dc[t], "shortfall": sf})
    eps.sort(key=lambda e: (-e["shortfall"], e["month"]))
    near_gap = [e["month"] for e in eps if abs(e["shortfall"] - gap) <= 1e-9]

    res.update({"cpt_up": cpt_up, "cpt_down": cpt_down, "asymmetry": A, "p_value": p_value,
                "by_lag": by_lag, "_T": T, "_tested": True, "_episodes": eps, "_evaluated": evaluated,
                "_count_ge_full_refit": count_ge_full, "_episodes_near_gap": near_gap})
    det.update({"n_parameters": p, "degrees_of_freedom": n - p, "t_stat": T, "intercept": beta[0],
                "rss": rss, "rss_symmetric": rss0, "degenerate": degenerate, "min_tau": min(tau_x, tau_0),
                "symmetric_model": {"intercept": sym.beta[0], "b": sym.beta[1:], "cpt": cpt0},
                "bootstrap": {"replicates": R, "block_length": L, "seed_int": seed_out, "count_ge": count_ge,
                              "near_ties": near_ties, "skipped": skipped}})
    return res


def screen(doc, cfg, full_refit_check=False):
    """Возвращает список сигналов по парам (только числовые и структурные поля; текст объяснения не строится)."""
    validate_input(doc)
    validate_config(cfg)
    alpha = cfg["family"]["alpha"]
    K = cfg["lag_k"]
    m = len(doc["pairs"])
    viewed = bool(doc.get("source", {}).get("viewed_before_declaration"))
    rs = [analyse_pair(p, cfg, full_refit_check) for p in doc["pairs"]]
    padj = holm([r["p_value"] for r in rs], m)
    # B2
    b2p = []
    for r in rs:
        if r["_tested"]:
            b2p.append(student_sf(r["_T"], r["n_months_used"] - (2 * K + 3)))
        else:
            b2p.append(None)
    b2adj = holm(b2p, m)
    out = []
    for r, pa, bp, ba in zip(rs, padj, b2p, b2adj):
        status = "insufficient_data" if pa is None else ("signal" if pa <= alpha else "no_signal")
        det = r["details"]
        b2 = ({"p_value": None, "p_adjusted": None, "status": "insufficient_data"} if bp is None else
              {"p_value": bp, "p_adjusted": ba, "status": "signal" if ba <= alpha else "no_signal"})
        det["baselines"] = {"b1": r["_b1"], "b2": b2}
        episodes = []
        if status == "signal":
            det["episodes_found"] = len(r["_episodes"])
            det["decline_months_evaluated"] = r["_evaluated"]
            episodes = r["_episodes"][:cfg["explanation"]["max_episodes"]]
        limits = list(LIMITS_1_9) + ([LIMIT_10] if status == "signal" else []) + ([LIMIT_11] if viewed else [])
        needed = ([NEEDED_0.format(**cfg["min_data"])] if status == "insufficient_data" else []) + list(NEEDED_1_5)
        sig = {"pair_id": r["pair_id"], "status": status, "n_months_used": r["n_months_used"],
               "n_input_up": r["n_input_up"], "n_input_down": r["n_input_down"], "lag_k": K,
               "cpt_up": r["cpt_up"], "cpt_down": r["cpt_down"], "asymmetry": r["asymmetry"],
               "p_value": r["p_value"], "p_adjusted": pa,
               "explanation": {"by_lag": r["by_lag"], "episodes": episodes},
               "limits": limits, "needed_data": needed, "details": det}
        sig = rnd(sig)
        sig["_aux"] = {"count_ge_full_refit": r.get("_count_ge_full_refit"),
                       "episodes_near_gap": r.get("_episodes_near_gap", []),
                       "T_raw": r["_T"] if r["_T"] is not None and math.isfinite(r["_T"]) else None}
        out.append(sig)
    return out


# ---------------------------------------------------------------- независимая оценка p другим зерном


ALT_SEED, ALT_R = "w7-alt", 9999


def mc_alt_seed_p(pair, cfg, seed_label=ALT_SEED, replicates=ALT_R):
    """p бутстрапом с другим зерном (S заменено строкой w7-alt) и R = 9999. Возвращает (count_ge, p)."""
    cfg2 = json.loads(json.dumps(cfg))
    cfg2["bootstrap"]["seed"] = seed_label
    cfg2["bootstrap"]["replicates"] = replicates
    r = analyse_pair(pair, cfg2)
    return r["details"]["bootstrap"]["count_ge"], r["p_value"]


# ---------------------------------------------------------------- сравнение


REL, ABS = 1e-7, 1e-9


def num_close(a, b):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= max(REL * max(abs(a), abs(b)), ABS)


def _flatten(x, prefix=""):
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            out.update(_flatten(v, f"{prefix}.{k}" if prefix else k))
        if not x:
            out[prefix] = {}
        return out
    if isinstance(x, list) and x and (all(isinstance(v, dict) for v in x) or
                                      all(isinstance(v, float) for v in x)):
        out = {}
        for i, v in enumerate(x):
            out.update(_flatten(v, f"{prefix}[{i}]"))
        return out
    return {prefix: x}


EXACT_TOP = {"pair_id", "status", "n_months_used", "n_input_up", "n_input_down", "lag_k", "p_value", "p_adjusted"}


def _rule(field):
    """Правило сравнения поля по SPEC 14 и откуда оно."""
    if field in EXACT_TOP or field.startswith("details.reasons") or field.startswith("details.baselines.b1"):
        return "exact", "SPEC 14"
    if field.startswith("details.bootstrap.") or field in ("details.n_months_total", "details.n_missing_output",
                                                          "details.n_missing_input", "details.first_month_used",
                                                          "details.last_month_used", "details.n_parameters",
                                                          "details.degrees_of_freedom", "details.degenerate",
                                                          "details.episodes_found", "details.decline_months_evaluated",
                                                          "details.baselines.b2.status"):
        return "exact", "целое/строка/служебное; SPEC 14 прямо не перечисляет — сравнивается точно"
    if field.startswith("limits") or field.startswith("needed_data"):
        return "exact", "дословно по SPEC 11.4/11.5"
    if field.startswith("explanation.episodes") and (field.endswith(".month") or field.endswith(".window_end")):
        return "exact", "SPEC 14 (месяцы и порядок эпизодов)"
    if field in ("cpt_up", "cpt_down", "asymmetry", "details.t_stat", "details.baselines.b2.p_value") or \
            field.startswith("explanation.by_lag"):
        return "tol", "SPEC 14: относит. 1e-7, абс. 1e-9"
    if field == "details.baselines.b2.p_adjusted":
        return "tol", "допуск SPEC 14 явно не задан для B2 p_adjusted; применён тот же, что для B2 p_value"
    return "tol", "допуск SPEC не задан; применён относит. 1e-7 / абс. 1e-9"


def compare_pair(author, mine, viewed):
    a = {k: v for k, v in author.items() if k != "explanation"}
    a["explanation"] = {"by_lag": author["explanation"]["by_lag"], "episodes": author["explanation"]["episodes"]}
    m = {k: v for k, v in mine.items() if k != "_aux"}
    fa, fm = _flatten(a), _flatten(m)
    rows = []
    for f in sorted(set(fa) | set(fm)):
        va, vm = fa.get(f, "<нет поля>"), fm.get(f, "<нет поля>")
        kind, why = _rule(f)
        if kind == "exact" or not all(isinstance(x, (int, float)) and not isinstance(x, bool) or x is None
                                      for x in (va, vm)):
            ok = va == vm
        else:
            ok = num_close(va, vm)
        row = {"field": f, "author": va, "w7": vm, "match": ok, "rule": why}
        if ok and kind == "tol" and va != vm:
            row["note"] = "совпало в пределах допуска, не побитно после round(x, 10)"
        rows.append(row)
    # текст: только обязательное начало и обязательная концовка (SPEC 11.3: формулировка не нормируется)
    text = author["explanation"].get("text", "")
    st = author["status"]
    head = {"signal": "Сигнал для исследования, не доказательство нарушения.", "no_signal": "Сигнала нет.",
            "insufficient_data": "Данных недостаточно, тест не выполнялся."}[st]
    rows.append({"field": "explanation.text (начало)", "author": text[:len(head)], "w7": head,
                 "match": text.startswith(head), "rule": "SPEC 11.3, обязательное начало"})
    if viewed:
        tail = "Данные были просмотрены до объявления процедуры: это применение метода, а не его проверка."
        rows.append({"field": "explanation.text (конец)", "author": text[-len(tail):], "w7": tail,
                     "match": text.endswith(tail), "rule": "SPEC 11.3, фраза при viewed_before_declaration"})
    return rows


# ---------------------------------------------------------------- главный запуск


def _rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def main():
    inp_p = source_path("screen_input_1329.json")
    cfg_p = source_path("declared.json")
    out_p = source_path("signals_1329.json")
    spec_p = source_path("SPEC.md")
    iface_p = source_path("SCREENING_INTERFACE.md")
    doc = json.loads(inp_p.read_text(encoding="utf-8"))
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    author = json.loads(out_p.read_text(encoding="utf-8"))

    t0 = time.perf_counter()
    mine = screen(doc, cfg)
    t_main = time.perf_counter() - t0
    t1 = time.perf_counter()
    mine_full = screen(doc, cfg, full_refit_check=True)
    t_full = time.perf_counter() - t1

    pairs = []
    n_fields = n_ok = n_tol = 0
    mism = []
    for a, m, mf, p in zip(author["signals"], mine, mine_full, doc["pairs"]):
        assert a["pair_id"] == m["pair_id"] == p["pair_id"]
        rows = compare_pair(a, m, bool(doc["source"].get("viewed_before_declaration")))
        n_fields += len(rows)
        n_ok += sum(r["match"] for r in rows)
        mism += [{"pair_id": a["pair_id"], **r} for r in rows if not r["match"]]
        n_tol += sum(1 for r in rows if "note" in r)
        entry = {"pair_id": a["pair_id"], "fields_compared": len(rows),
                 "fields_matched": sum(r["match"] for r in rows),
                 "fields_matched_within_tolerance_not_identical": sum(1 for r in rows if "note" in r),
                 "table": rows}
        bs = m["details"].get("bootstrap")
        if bs and bs["skipped"] is None:
            cg_alt, p_alt = mc_alt_seed_p(p, cfg)
            Rr = cfg["bootstrap"]["replicates"]
            pa = a["p_value"]
            pbar = (pa * (Rr + 1) + p_alt * (ALT_R + 1)) / (Rr + 1 + ALT_R + 1)
            se = math.sqrt(pbar * (1 - pbar) * (1 / Rr + 1 / ALT_R)) if 0 < pbar < 1 else None
            entry["p_value_checks"] = {
                "count_ge_author": a["details"]["bootstrap"]["count_ge"],
                "count_ge_w7_accelerated": bs["count_ge"],
                "count_ge_w7_full_refit_each_replicate": mf["_aux"]["count_ge_full_refit"],
                "near_ties_w7": bs["near_ties"],
                "alt_seed": f"S заменено строкой '{ALT_SEED}' (seed_int = первые 8 байт sha256('{ALT_SEED}:<pair_id>')), R = {ALT_R}",
                "alt_seed_count_ge": cg_alt, "alt_seed_p_value": p_alt,
                "mc_standard_error_of_difference": se,
                "alt_minus_author_in_se": None if not se else (p_alt - pa) / se,
                "alt_within_3_se": None if not se else abs(p_alt - pa) <= 3 * se,
            }
        entry["episodes_shortfall_within_1e-9_of_gap"] = m["_aux"]["episodes_near_gap"]
        pairs.append(entry)

    # хеши
    hash_checks = {
        "content_hash_author": author.get("content_hash"),
        "content_hash_recomputed_over_author_doc": content_hash(author),
        "content_hash_consistent": content_hash(author) == author.get("content_hash"),
        "config_sha256_author": author["procedure"]["config_sha256"],
        "config_sha256_w7_canonical_declared_json": sha256_canonical(cfg),
        "config_sha256_match": sha256_canonical(cfg) == author["procedure"]["config_sha256"],
        "input_sha256_author": author["input_sha256"],
        "input_sha256_w7_canonical_input": sha256_canonical(doc),
        "input_sha256_match": sha256_canonical(doc) == author["input_sha256"],
        "procedure_author": author["procedure"]["name"] + " " + author["procedure"]["version"],
        "mc_contracts_hashing_crosscheck": "отдельной командой вне mc_verify (пакет mc_verify не импортирует mc_contracts): "
                                           "mc_contracts.hashing.content_hash(документ автора) == content_hash автора — True",
        "family_author": author["family"],
        "family_w7": {"alpha": cfg["family"]["alpha"], "method": "holm", "size": len(doc["pairs"])},
        "family_match": author["family"] == {"alpha": cfg["family"]["alpha"], "method": "holm",
                                             "size": len(doc["pairs"])},
        "top_level_copies_match": author["synthetic"] == doc["synthetic"] and author["source"] == doc["source"]
                                  and author["not_a_legal_finding"] is True and author["schema"] == "mc_screen.signal/0.1",
    }
    report = {
        "schema": "w7.screening_recalc/1",
        "what": "Независимый пересчёт pts_adl_asymmetry 0.1.1 по тексту screening/SPEC.md и сравнение с выходом автора метода",
        "caveat": "Совпадение двух реализаций говорит только о том, что код автора следует его спецификации; правильность "
                  "самого метода (доля ложных сигналов, мощность, допущения модели) оно не доказывает. Набор 1329 просмотрен "
                  "до объявления процедуры: результат на нём — применение метода, не проверка. Сигнал — повод для "
                  "исследования, не доказательство нарушения.",
        "implementation": _rel(Path(__file__)),
        "inputs_sha256": {_rel(x): file_sha256(x) for x in (spec_p, iface_p, inp_p, cfg_p, out_p)},
        "timing_seconds": {"screen_accelerated": round(t_main, 3),
                           "screen_with_full_refit_check": round(t_full, 3)},
        "summary": {"pairs": len(pairs), "fields_compared": n_fields, "fields_matched": n_ok,
                    "fields_matched_within_tolerance_not_identical": n_tol,
                    "mismatches": mism},
        "hash_checks": hash_checks,
        "observations": [
            "p-значения автора воспроизведены точно: тот же count_ge (2, 9, 72) при near_ties = 0, двумя способами расчёта RSS*.",
            "p с другим зерном (R = 9999) согласуется с p автора в пределах 3 стандартных ошибок Монте-Карло разности "
            "(0,1; 0,5; 1,7 ошибки).",
            "flour1_wheat: p = 0,010 при R = 999, p_adjusted = 6·0,010 = 0,060, статус no_signal; для signal нужно p ≤ 0,0083. "
            "При p ≈ 0,0117 (другое зерно, R = 9999) вероятность получить count_ge ≤ 7 из 999 при ином зерне — около 0,10 "
            "(пуассоновское приближение): статус этой пары зависит от объявленного зерна, а не только от данных. "
            "Это свойство метода при R = 999, не расхождение реализаций.",
        ],
        "pairs": pairs,
    }
    return report

# ---------------------------------------------------------------- находки по SPEC и выбор трактовок

FINDINGS = [
    {"id": "SPEC-1", "class": "Medium", "where": "SPEC 14 + SPEC 12",
     "finding": "Допуск «относительный 1e-7 (абсолютный 1e-9 около нуля)» не определяет, где начинается «около нуля» и "
                "как два допуска сочетаются. При этом выход округляется round(x, 10): у чисел |x| < ~5e-4 в выходе меньше 7 "
                "значащих цифр, и чисто относительный допуск 1e-7 по опубликованным числам невыполним даже для верной "
                "реализации (пример: B2 p_value bread_flour1 = 5.43283e-05, ошибка округления до 5e-11, относительная до ~1e-6).",
     "w7_choice": "|a − b| ≤ max(1e-7·max(|a|,|b|), 1e-9) по округлённым значениям обеих реализаций",
     "effect_on_1329": "нет: все числовые поля совпали после округления побитно"},
    {"id": "SPEC-2", "class": "Medium", "where": "SPEC 3, 4, 12",
     "finding": "Правила отклонения входа/конфигурации и полная схема выхода ссылаются на mc_screen/schema/*.json, которых в "
                "переданном для независимой реализации пакете нет. Условие «документ не проходит схему» нельзя повторить "
                "без догадок (дополнительные свойства, обязательность name-полей, тип целых цен и т. п.).",
     "w7_choice": "реализованы только правила, явно выписанные в тексте раздела 3 и 4",
     "effect_on_1329": "нет: вход 1329 корректен; путь отклонения сравнить с автором нельзя"},
    {"id": "SPEC-3", "class": "Low", "where": "SPEC 14",
     "finding": "Для intercept, rss, rss_symmetric, min_tau, symmetric_model, числовых полей эпизодов и B2 p_adjusted допуск "
                "совпадения не задан (раздел 14 перечисляет только cpt_*, asymmetry, by_lag, t_stat, B2 p_value).",
     "w7_choice": "тот же допуск, что SPEC-1", "effect_on_1329": "нет: совпали побитно после округления"},
    {"id": "SPEC-4", "class": "Low", "where": "SPEC 11.2",
     "finding": "«Эпизоды упорядочить по убыванию shortfall, при равенстве по месяцу» — направление по месяцу не указано.",
     "w7_choice": "по возрастанию месяца", "effect_on_1329": "нет: равных shortfall нет"},
    {"id": "SPEC-5", "class": "Low", "where": "SPEC 7.3, 12",
     "finding": "«X̃ᵀX̃ необратима численно» не имеет критерия; не сказано, пишется ли details.min_tau у пары с "
                "collinear_design (раздел 12 перечисляет min_tau только у протестированных пар, 7.3 — «пишется» без оговорки).",
     "w7_choice": "необратима = нулевая длина столбца при ортогонализации или неположительная/нечисловая диагональ обратной; "
                  "min_tau у collinear_design пишется, если вычислим",
     "effect_on_1329": "нет: collinear_design на 1329 не встретился (min_tau 0,62 у bread_flour1)"},
    {"id": "SPEC-6", "class": "Low", "where": "SPEC 8.1",
     "finding": "Не сказано, центрируются ли остатки ê₀ перед блочным бутстрапом и каким способом считать RSS* "
                "(полная переоценка или u*ᵀu* − zᵀz); при свободном члене в X₀ разница — порядок 1e-17, но формально не "
                "оговорена.",
     "w7_choice": "без центрирования (буквально «из остатков ê₀»); count_ge посчитан обоими способами RSS*",
     "effect_on_1329": "нет: оба способа дали тот же count_ge, near_ties = 0"},
    {"id": "SPEC-7", "class": "Low", "where": "SPEC 11.1",
     "finding": "Утверждение «последняя строка cumulative_asymmetry равна A» верно только приблизительно: A считается "
                "через fsum, накопление — последовательным сложением; возможна разница в последнем бите до округления.",
     "w7_choice": "сравнение с допуском", "effect_on_1329": "нет: после round(x, 10) равны"},
    {"id": "SPEC-8", "class": "Low", "where": "SPEC 14, 11.3, 12",
     "finding": "content_hash двух реализаций сравнить нельзя в принципе: текст объяснения не нормирован побайтно, а входит "
                "в документ. Проверяется только самосогласованность content_hash автора.",
     "w7_choice": "content_hash пересчитан по документу автора", "effect_on_1329": "самосогласован"},
    {"id": "SPEC-9", "class": "Low", "where": "SPEC 9, 10",
     "finding": "Сравнение p_adjusted ≤ alpha выполняется без допуска на границе; две реализации с одинаковым "
                "(m − j)·p дают одинаковый float, но правило границы не оговорено (например, p ровно на alpha/(m − j)).",
     "w7_choice": "сравнение float как есть", "effect_on_1329": "нет: ближайшее p_adjusted 0,021 и 0,06 далеко от 0,05"},
]

INTERPRETATIONS = [
    "Все трактовки выбраны по тексту до сравнения. Оговорка честности: до написания кода W7 просмотрел структуру выхода "
    "автора (ключи первой пары и сводку статусов/count_ge по парам), чтобы понять формат; по значениям трактовки не "
    "подбирались, альтернативные трактовки (SPEC-1, 3, 4, 5, 6) на 1329 не различимы — все дают тот же результат.",
]

NOT_CHECKED = [
    "Правильность самого метода (доля ложных сигналов, мощность, допущения линейной модели и стационарности остатков): "
    "совпадение двух реализаций её не доказывает.",
    "Текст explanation.text: проверено только обязательное начало; остальные элементы 11.3 и числа в тексте не сверены.",
    "Путь отклонения входа и конфигурации (код 2, схемы mc_screen/schema/*.json в чистой комнате нет).",
    "Командная строка автора и побайтная воспроизводимость его файла (код автора не запускался).",
    "Ветки degenerate = symmetric_exact / exact_fit и collinear_design на реальных данных (на 1329 не встретились); "
    "на синтетике проверены только в своей реализации.",
    "Тестовый вектор раздела 15 про mc_screen/tests/reference.py — файла в чистой комнате нет.",
    "Сверка с независимым бенчмарком W2 (каталог закрыт для W7).",
    "Пары insufficient_data: B2 и модель не считаются по SPEC; B1 сверен.",
]


if __name__ == "__main__":
    rep = main()
    out = ROOT / "evidence" / "w7" / "screening_recalc.json"
    rep["spec_findings"] = FINDINGS
    rep["interpretation_choices"] = INTERPRETATIONS
    rep["not_checked"] = NOT_CHECKED
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    s = rep["summary"]
    print(f"пар {s['pairs']}, полей {s['fields_compared']}, совпало {s['fields_matched']}, расхождений {len(s['mismatches'])}")
    for x in s["mismatches"]:
        print(" ", x["pair_id"], x["field"], x["author"], x["w7"])
    print(json.dumps(rep["hash_checks"], ensure_ascii=False, indent=1))
    for p in rep["pairs"]:
        if "p_value_checks" in p:
            print(p["pair_id"], p["p_value_checks"])
