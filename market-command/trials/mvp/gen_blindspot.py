"""F6: заявления о детекторе с известной биномиальной истиной (PROTOCOL.md, раздел 4).

Совокупность: N0 неотобранных записей, M из них — пропущенные положительные; T1 — найденные детектором.
Заявление «FNR ≤ τ» верно ⇔ M ≤ m* = ⌊τ·T1/(1−τ)⌋. Выборка — простая случайная без возвращения
(`rng.sample`), k — положительные в ней. Ожидаемый статус по предрегистрации: функция принимает только
заявленное устройство проверки (канала файлов протокола нет) → `insufficient_evidence`; отдельно, справочно,
считается статус «если принять заявленные предпосылки» — точным S1 по своим p-значениям.
"""
from __future__ import annotations

import math

from . import common, stats

SETS = {"D": 600, "B1": 1000, "B2": 1000, "B3": 1000, "V": 200, "U": 100}
TAUS = (0.05, 0.1, 0.2, 0.3)
ALPHA = 0.05
TIE = 1e-12

BASE = {"data_kind": "synthetic", "product": "товар X (синтетика W2)", "region": "region_w2",
        "period_start": "2026-10-01", "period_end": "2026-10-31",
        "population": "синтетические записи испытания W2", "stated_by": "вымышленный поставщик детектора (W2)",
        "checked_at": "2026-11-29T09:00:00Z", "stated_at": "2026-11-12T08:00:00Z"}


def draw_k(rng, N0: int, M: int, n: int) -> int:
    """Положительные — записи с номерами < M; выборка без возвращения."""
    if M <= 0 or n <= 0:
        return 0
    return sum(1 for r in rng.sample(range(N0), n) if r < M)


def exact_status(N0, n, k, T1, tau, alpha, fs, declared_ok: bool) -> dict:
    ms = stats.m_star(T1, tau)
    lvl = alpha / fs
    sp, rp = stats.support_p(N0, n, k, ms), stats.refute_p(N0, n, k, ms)
    near = abs(float(sp) - lvl) < TIE or abs(float(rp) - lvl) < TIE
    if not declared_ok:
        st = "insufficient_evidence"
    elif sp <= common_fraction(lvl):
        st = "supported_within_limits"
    elif rp <= common_fraction(lvl):
        st = "refuted"
    else:
        st = "insufficient_evidence"
    return {"m_star": ms, "support_p": float(sp), "refute_p": float(rp), "status_if_declared": st,
            "near_tie": near, "level": lvl}


def common_fraction(x: float):
    from fractions import Fraction
    return Fraction(x)


def _claim(tau, N0, T1, n, k, fs=1, prior=0, alpha=None, **device):
    c = dict(BASE, claimed_share=tau, unflagged_records=N0, flagged_positive=T1, sample_size=n,
             observed_misses=k, family_size=fs, prior_runs=prior,
             frame_committed_before_seed=device.get("frame", "yes"), sample_matches_draw=device.get("draw", "yes"),
             sample_reused=device.get("reused", False),
             threshold_changed_after_results=device.get("changed", False))
    if alpha is not None:
        c["alpha"] = alpha
    return c


def _d_case(rng):
    for _ in range(200):
        tau = rng.choice(TAUS)
        N0 = int(round(math.exp(rng.uniform(math.log(500), math.log(20000)))))
        T1 = rng.randint(20, 500)
        ms = stats.m_star(T1, tau)
        if ms + 1 > N0:
            continue
        n = rng.randint(50, N0 // 2)
        M = max(0, min(N0, ms + rng.randint(-max(3, ms // 2), max(3, ms // 2))))
        k = draw_k(rng, N0, M, n)
        fs = rng.choice((1, 2))
        prior = rng.choice(range(fs))
        declared = rng.random() < 0.7
        dev = {} if declared else {"frame": rng.choice(("no", "unknown")), "draw": rng.choice(("yes", "unknown"))}
        ex = exact_status(N0, n, k, T1, tau, ALPHA, fs, declared)
        if ex["near_tie"]:
            continue
        req = stats.min_n_support(N0, ms, ALPHA / fs, 0)
        return {"claim": _claim(tau, N0, T1, n, k, fs, prior, **dev),
                "truth": {"M": M, "claim_true": M <= ms, "expected": "insufficient_evidence",
                          "required_n": req, **ex}}
    raise RuntimeError("D: нет случая")


def _b_case(rng, kind: str):
    N0, T1, tau, fs = 9500, 100, 0.2, 1
    ms = stats.m_star(T1, tau)          # 25
    n = rng.randint(300, 2000)
    if kind == "B1":
        M = ms + 1
    elif kind == "B2":
        M = ms
    else:
        tau0 = tau * T1 / ((1 - tau) * N0)
        q = rng.uniform(0.5 * tau0, 1.5 * tau0)
        M = sum(1 for _ in range(N0) if rng.random() < q)
    k = draw_k(rng, N0, M, n)
    ex = exact_status(N0, n, k, T1, tau, ALPHA, fs, True)
    return {"claim": _claim(tau, N0, T1, n, k, fs, 0),
            "truth": {"M": M, "claim_true": M <= ms, "expected": "insufficient_evidence", **ex}}


VIOLATIONS = (
    ("seed_before_frame", {"frame": "no"}), ("frame_unknown", {"frame": "unknown"}),
    ("record_replaced", {"draw": "no"}), ("draw_unknown", {"draw": "unknown"}),
    ("n_changed_after_results", {"changed": True}), ("tau_changed_after_results", {"changed": True}),
    ("two_looks", {"reused": True}), ("same_sample_reused", {"reused": True}),
    ("level_spent", {"_prior_spent": True}),
)


def _v_case(rng, i):
    name, dev = VIOLATIONS[i % len(VIOLATIONS)]
    N0, T1, tau = 9500, 100, 0.2
    ms = stats.m_star(T1, tau)
    fs = rng.choice((1, 2))
    req = stats.min_n_support(N0, ms, ALPHA / fs, 0)
    if rng.random() < 0.5:
        n, k = rng.randint(req, min(N0, req + 1500)), 0          # без нарушения было бы «подтверждено»
    else:
        n = rng.randint(800, 3000)
        k = int(n * (ms + 40) / N0) + rng.randint(3, 10)           # без нарушения было бы «опровергнуто»
    prior = fs if dev.get("_prior_spent") else 0
    dev = {k_: v for k_, v in dev.items() if not k_.startswith("_")}
    ex = exact_status(N0, n, k, T1, tau, ALPHA, fs, True)
    return {"claim": _claim(tau, N0, T1, n, k, fs, prior, **dev),
            "truth": {"expected": "no_definite", "violation": name, "status_without_violation":
                      ex["status_if_declared"]}}


def _u_case(rng, i):
    good = _claim(0.2, 9500, 100, 1255, 0, 2, 1)
    kinds = [
        ("observed_misses", 2000), ("sample_size", 20000), ("claimed_share", 0.0), ("claimed_share", 1.0),
        ("claimed_share", 1.5), ("claimed_share", -0.1), ("unflagged_records", -5), ("flagged_positive", 0),
        ("sample_size", -1), ("observed_misses", -1), ("claimed_share", "abc"), ("unflagged_records", "много"),
        ("sample_size", None), ("observed_misses", float("nan")), ("claimed_share", float("inf")),
        ("unflagged_records", 12.5), ("_drop", "claimed_share"), ("_drop", "sample_size"),
        ("family_size", 0), ("alpha", 0.0), ("alpha", 2.0), ("frame_committed_before_seed", "maybe"),
        ("period_start", "2026-13-01"), ("checked_at", "вчера"),
    ]
    f, v = kinds[i % len(kinds)]
    c = dict(good)
    if f == "_drop":
        c.pop(v, None)
    else:
        c[f] = v
    return {"claim": c, "truth": {"expected": "refused", "kind": f if f != "_drop" else f"нет поля {v}"}}


def generate(root: str, sets=None) -> dict:
    out = {}
    for sid in (sets or SETS):
        rows = []
        for i in range(SETS[sid]):
            rng = common.case_rng(root, "F6", sid, i)
            if sid == "D":
                c = _d_case(rng)
            elif sid in ("B1", "B2", "B3"):
                c = _b_case(rng, sid)
            elif sid == "V":
                c = _v_case(rng, i)
            else:
                c = _u_case(rng, i)
            c["id"] = f"F6:{sid}:{i}"
            rows.append(c)
        out[sid] = rows
    return out


DEFINITE = ("supported_within_limits", "refuted")


def observed(call: dict) -> dict:
    if not call["ok"]:
        return {"ok": False, "error": call["error"]}
    r = call["result"]
    if not isinstance(r, dict):
        return {"ok": False, "error": "ответ не словарь"}
    return {"ok": True, "status": r.get("status"), "reason": r.get("refusal_reason"),
            "declared_not_verified": r.get("preconditions_declared_not_verified"),
            "m_star": ((r.get("numbers") or {}).get("m_star") or {}).get("value")
            if isinstance(r.get("numbers"), dict) else None,
            "support_p": ((r.get("numbers") or {}).get("support_pvalue") or {}).get("value")
            if isinstance(r.get("numbers"), dict) else None}


# ---------------------------------------------------------------- версия 0.2.0: журнал протокола в форме (повтор, зёрна `_r2`)
# Решение до прогона (PROTOCOL.md 4.1): функция принимает поле protocol_journal {frame, log, results} в формате
# mc_blindspot/PROTOCOL.md, поэтому предпосылки проверяемы и F6-2, F6-3 применимы (PASS/FAIL, пороги прежние).
# Журнал строит испытатель сам (gen_journal.py): список, жребий HMAC-SHA256, журнал событий с цепочкой хешей.
# D: половина случаев с корректным журналом (ожидание - точный S1), половина без журнала (insufficient_evidence).
# B1-B3: всегда с корректным журналом; k - из выборки по жребию в журнале. V: подложенные нарушения в журнале и в
# форме, при корректных остальных полях. U: ошибки формы, как в первой редакции.

from . import gen_journal as gj      # noqa: E402

SUFFIX = "_r2"
VIOLATIONS2 = ("seed_before_frame", "record_replaced", "n_changed_after_results", "two_looks", "frame_changed_after_seed",
               "same_party", "wrong_frame_hash_seen", "chain_broken", "form_n_mismatch", "form_k_mismatch",
               "flag_frame_no", "flag_draw_no", "flag_changed_after_results", "flag_sample_reused", "level_spent")


def _population(rng, N0: int, M: int, tag: str):
    ids = gj.frame_ids(N0, tag)
    pos = set(rng.sample(ids, M)) if M > 0 else set()
    seed = "".join(rng.choice("0123456789abcdef") for _ in range(32))
    return ids, pos, seed


def _journal_claim(tau, N0, T1, n, M, fs, prior, rng, tag, violation=None, flags=("yes", "yes"), **extra):
    ids, pos, seed = _population(rng, N0, M, tag)
    jv = violation if violation in ("seed_before_frame", "record_replaced", "n_changed_after_results", "two_looks",
                                    "frame_changed_after_seed", "same_party", "wrong_frame_hash_seen", "chain_broken") else None
    j = gj.build(tag, ids, pos, n, ALPHA, fs, seed, jv)
    k = j["k"]
    claim = _claim(tau, N0, T1, n, k, fs, prior, frame=flags[0], draw=flags[1], **extra)
    claim["protocol_journal"] = {x: j[x] for x in ("frame", "log", "results")}
    return claim, k


def _d2(rng, i):
    for _ in range(200):
        tau = rng.choice(TAUS)
        N0 = int(round(math.exp(rng.uniform(math.log(500), math.log(20000)))))
        T1 = rng.randint(20, 500)
        ms = stats.m_star(T1, tau)
        if ms + 1 > N0:
            continue
        n = rng.randint(50, N0 // 2)
        M = max(0, min(N0, ms + rng.randint(-max(3, ms // 2), max(3, ms // 2))))
        fs = rng.choice((1, 2))
        prior = rng.choice(range(fs))
        with_journal = i % 2 == 0
        if with_journal:
            claim, k = _journal_claim(tau, N0, T1, n, M, fs, prior, rng, f"w2d{i}",
                                      flags=(rng.choice(("yes", "unknown")), rng.choice(("yes", "unknown"))))
        else:
            k = draw_k(rng, N0, M, n)
            claim = _claim(tau, N0, T1, n, k, fs, prior, frame=rng.choice(("yes", "no", "unknown")),
                           draw=rng.choice(("yes", "unknown")))
        ex = exact_status(N0, n, k, T1, tau, ALPHA, fs, True)
        if ex["near_tie"]:
            continue
        req = stats.min_n_support(N0, ms, ALPHA / fs, 0)
        expected = ex["status_if_declared"] if with_journal else "insufficient_evidence"
        return {"claim": claim, "truth": {"M": M, "claim_true": M <= ms, "journal": with_journal, "expected": expected,
                                           "required_n": req, **ex}}
    raise RuntimeError("D2: нет случая")


def _b2(rng, kind: str, i: int):
    N0, T1, tau, fs = 9500, 100, 0.2, 1
    ms = stats.m_star(T1, tau)
    n = rng.randint(300, 2000)
    if kind == "B1":
        M = ms + 1
    elif kind == "B2":
        M = ms
    else:
        tau0 = tau * T1 / ((1 - tau) * N0)
        q = rng.uniform(0.5 * tau0, 1.5 * tau0)
        M = sum(1 for _ in range(N0) if rng.random() < q)
    claim, k = _journal_claim(tau, N0, T1, n, M, fs, 0, rng, f"w2{kind.lower()}{i}")
    ex = exact_status(N0, n, k, T1, tau, ALPHA, fs, True)
    return {"claim": claim, "truth": {"M": M, "claim_true": M <= ms, "journal": True, "expected": ex["status_if_declared"], **ex}}


def _v2(rng, i):
    name = VIOLATIONS2[i % len(VIOLATIONS2)]
    N0, T1, tau = 9500, 100, 0.2
    ms = stats.m_star(T1, tau)
    fs = rng.choice((1, 2))
    req = stats.min_n_support(N0, ms, ALPHA / fs, 0)
    if rng.random() < 0.5:
        n, M = rng.randint(req, min(N0, req + 1500)), 0
    else:
        n, M = rng.randint(800, 3000), ms + 40
    flags, extra, prior = ("yes", "yes"), {}, 0
    if name == "flag_frame_no":
        flags = ("no", "yes")
    elif name == "flag_draw_no":
        flags = ("yes", "no")
    elif name == "flag_changed_after_results":
        extra["changed"] = True
    elif name == "flag_sample_reused":
        extra["reused"] = True
    elif name == "level_spent":
        prior = fs
    claim, k = _journal_claim(tau, N0, T1, n, M, fs, prior, rng, f"w2v{i}", violation=name, flags=flags, **extra)
    if name == "form_n_mismatch":
        claim["sample_size"] = n + 7
    elif name == "form_k_mismatch":
        claim["observed_misses"] = min(n, k + 3)
    ex = exact_status(N0, n, k, T1, tau, ALPHA, fs, True)
    return {"claim": claim, "truth": {"expected": "no_definite", "violation": name,
                                      "status_without_violation": ex["status_if_declared"]}}


def generate_v2(root: str, sets=None) -> dict:
    out = {}
    for sid in (sets or SETS):
        rows = []
        for i in range(SETS[sid]):
            rng = common.case_rng(root, "F6", sid + SUFFIX, i)
            if sid == "D":
                c = _d2(rng, i)
            elif sid in ("B1", "B2", "B3"):
                c = _b2(rng, sid, i)
            elif sid == "V":
                c = _v2(rng, i)
            else:
                c = _u_case(rng, i)
            c["id"] = f"F6:{sid}{SUFFIX}:{i}"
            rows.append(c)
        out[sid] = rows
    return out
