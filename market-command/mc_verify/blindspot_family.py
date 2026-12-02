"""python -m mc_verify.blindspot_family → evidence/w7/blindspot_family_recalc.json

Независимый пересчёт (точная арифметика, целые числа и Fraction) для семейства из двух прогонов BLINDSPOT:
минимальный объём при alpha / family_size, p-значения обоих прогонов и вероятность неверного определённого
вердикта процедуры «прогон 1; при отказе — прогон 2» по всем M = 0..N0.

Размеры берутся из записей handoffs_real/w5/*.json (или каталога --dir). Числа W5 для сравнения — из
handoffs_real_context/w5_exact_error.json, если файл есть; код W5 не читается.

Модель процедуры (по описанию W5_PROTOCOL.md и правилу S1 README): в прогоне с объёмом n и уровнем a
решение по k: поддержка при P(K <= k | m*+1) <= a, иначе опровержение при P(K >= k | m*) <= a, иначе отказ.
Неверный определённый вердикт: опровержение при M <= m* или поддержка при M > m*. Выборки прогонов
независимы, второй прогон идёт только после отказа первого:
P(неверно | M) = w1(M) + r1(M) * w2(M), где r1 — вероятность отказа первого прогона.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

from . import calc as C

ROOT = Path(__file__).resolve().parent.parent


def decision_sets(N0, n, m_star, a: Fraction):
    """(k_s, k_r): поддержка при k <= k_s (None — никогда), опровержение при k >= k_r (None — никогда)."""
    k_s = None
    k = 0
    while k <= n and C.support_pvalue_exact(N0, n, k, m_star) <= a:
        k_s = k
        k += 1
    k_r = None
    for k in range(0, n + 1):
        if (k_s is None or k > k_s) and C.refute_pvalue_exact(N0, n, k, m_star) <= a:
            k_r = k
            break
    return k_s, k_r


class HyperColumn:
    """P(K <= j | N0, M, n) для j <= J и всех M = 0..N0 по возрастанию M, целочисленно и точно."""

    def __init__(self, N0, n, J):
        self.N0, self.n, self.J = N0, n, J
        self.total = C.math.comb(N0, n)

    def cdfs(self):
        N0, n, J = self.N0, self.n, self.J
        # A[j] = comb(N0 - M, n - j); при M = 0
        A = [C.math.comb(N0, n - j) if n - j >= 0 else 0 for j in range(J + 1)]
        for M in range(0, N0 + 1):
            pm, s, out = 1, 0, []
            for j in range(J + 1):
                # comb(M, j) считаем по ходу: pm = comb(M, j)
                if j > 0:
                    pm = pm * (M - j + 1) // j if M - j + 1 > 0 else 0
                s += pm * A[j]
                out.append(s)
            yield M, out
            # переход M -> M+1: comb(x-1, r) = comb(x, r) * (x - r) / x, x = N0 - M
            x = N0 - M
            if x > 0:
                A = [A[j] * (x - (n - j)) // x if n - j >= 0 and x - (n - j) > 0 else 0 for j in range(J + 1)]
            else:
                A = [0] * (J + 1)


def run_probabilities(N0, n, m_star, a):
    """Для каждого M: (P(поддержка), P(опровержение)) как целые числители над comb(N0, n)."""
    k_s, k_r = decision_sets(N0, n, m_star, a)
    J = max(x for x in (k_s, (k_r - 1) if k_r is not None else None, 0) if x is not None)
    col = HyperColumn(N0, n, J)
    res = []
    for M, cdf in col.cdfs():
        sup = cdf[k_s] if k_s is not None else 0
        ref = (col.total - cdf[k_r - 1] if k_r > 0 else col.total) if k_r is not None else 0
        res.append((sup, ref))
    return {"k_s": k_s, "k_r": k_r, "total": col.total, "per_M": res}


def family_error(N0, m_star, runs):
    """runs: [(n, a)]; возвращает максимум P(неверно) по M, argmax и значения при m* и m*+1."""
    pr = [run_probabilities(N0, n, m_star, a) for n, a in runs]
    best, arg, at = Fraction(-1), None, {}
    best_true, arg_true, best_false, arg_false = Fraction(-1), None, Fraction(-1), None
    for M in range(N0 + 1):
        p_wrong, p_reach = Fraction(0), Fraction(1)
        for r in pr:
            sup, ref = r["per_M"][M]
            sup, ref = Fraction(sup, r["total"]), Fraction(ref, r["total"])
            wrong = ref if M <= m_star else sup
            p_wrong += p_reach * wrong
            p_reach *= (1 - sup - ref)
        if M in (m_star, m_star + 1):
            at[M] = p_wrong
        if p_wrong > best:
            best, arg = p_wrong, M
        if M <= m_star and p_wrong > best_true:
            best_true, arg_true = p_wrong, M
        if M > m_star and p_wrong > best_false:
            best_false, arg_false = p_wrong, M
    return {
        "runs": [{"n": n, "level": str(a), "support_if_k_at_most": p["k_s"], "refute_if_k_at_least": p["k_r"]} for (n, a), p in zip(runs, pr)],
        "max_wrong_definite": float(best), "argmax_M": arg,
        "claim_true_max": float(best_true), "claim_true_argmax_M": arg_true,
        "claim_false_max": float(best_false), "claim_false_argmax_M": arg_false,
        "at_M": {str(k): float(v) for k, v in at.items()},
        "values_of_M_enumerated": N0 + 1,
    }


def _rel(p):
    """Путь относительно корня рабочего каталога; абсолютные пути в доказательства не пишутся."""
    p = Path(p).resolve()
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return p.name


def _rec(d, rid):
    return next(r for r in d["records"] if r["id"] == rid)


def linkage_probes(doc, use_blackbox=True):
    """Правки файла второго прогона: выражена ли связь прогонов в правилах (mc_verify и чёрный ящик)."""
    import copy
    from .canon import rehash_records
    from .checker import check_document

    def pre(d, name, st):
        for q in _rec(d, "vrd_detector_fnr_r2")["error_control"]["preconditions"]:
            if q["name"] == name:
                q["status"] = st

    def drop_pre(d):
        ec = _rec(d, "vrd_detector_fnr_r2")["error_control"]
        ec["preconditions"] = [q for q in ec["preconditions"] if q["name"] != "prior_runs_counted_in_family"]

    def drop_run1(d):
        d["records"] = [r for r in d["records"] if r["id"] != "vrd_detector_fnr"]
        _rec(d, "vrd_detector_fnr_r2")["supersedes"] = None

    edits = {
        "prior_runs_violated": ("prior_runs_counted_in_family второго прогона = violated", lambda d: pre(d, "prior_runs_counted_in_family", "violated")),
        "prior_runs_not_checked": ("prior_runs_counted_in_family второго прогона = not_checked", lambda d: pre(d, "prior_runs_counted_in_family", "not_checked")),
        "prior_runs_removed": ("пятая предпосылка удалена", drop_pre),
        "run1_family_size_1": ("family_size первого прогона = 1 (вариант first_run_at_full_alpha, вероятность семейства 0.0547)",
                               lambda d: _rec(d, "vrd_detector_fnr")["error_control"].__setitem__("family_size", 1)),
        "run2_family_size_1": ("family_size второго прогона = 1", lambda d: _rec(d, "vrd_detector_fnr_r2")["error_control"].__setitem__("family_size", 1)),
        "run1_not_presented": ("вердикт первого прогона удалён, supersedes = null", drop_run1),
    }
    out = {}
    for k, (desc, fn) in edits.items():
        d = copy.deepcopy(doc)
        fn(d)
        rehash_records(d)
        mine = [f.line() for f in check_document(d).findings] or ["OK"]
        bb = None
        if use_blackbox:
            from .blackbox import run_validator_doc
            bb = run_validator_doc(d)[2]
        out[k] = {"change": desc, "mc_verify": mine, "validator": bb}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m mc_verify.blindspot_family")
    ap.add_argument("--dir", default=str(ROOT / "handoffs_real" / "w5"))
    ap.add_argument("--claims", default=str(ROOT / "handoffs_real_context" / "w5_exact_error.json"))
    ap.add_argument("--out", default=str(ROOT / "evidence" / "w7" / "blindspot_family_recalc.json"))
    ap.add_argument("--no-blackbox", action="store_true")
    a = ap.parse_args(argv)
    d = Path(a.dir)
    f1, f2 = d / "detector_insufficient.json", d / "detector_supported.json"
    r1, r2 = json.loads(f1.read_text(encoding="utf-8")), json.loads(f2.read_text(encoding="utf-8"))
    N0 = int(_rec(r2, "obs_audit_frame_n0")["value"])
    T1 = int(_rec(r2, "obs_flagged_positive_t1")["value"])
    tau = _rec(r2, "calc_m_star")["params"]["tau"]
    v1, v2 = _rec(r1, "vrd_detector_fnr"), _rec(r2, "vrd_detector_fnr_r2")
    n1, k1 = int(_rec(r1, "obs_audit_sample_n")["value"]), int(_rec(r1, "obs_audit_positive_k")["value"])
    n2, k2 = int(_rec(r2, "obs_audit_sample_n_run2")["value"]), int(_rec(r2, "obs_audit_positive_k_run2")["value"])
    alpha = C.dec(v2["error_control"]["alpha"])
    fs1, fs2 = v1["error_control"]["family_size"], v2["error_control"]["family_size"]
    m_star = C.fnr_threshold_count([T1], {"tau": tau})
    lvl1, lvl2 = alpha / fs1, alpha / fs2
    nmin = C.min_n_support_exact(N0, m_star, lvl2, 0)
    nmin_full = C.min_n_support_exact(N0, m_star, alpha, 0)
    p = {
        "run1": {"n": n1, "k": k1, "support_pvalue": float(C.support_pvalue_exact(N0, n1, k1, m_star)),
                 "refute_pvalue": float(C.refute_pvalue_exact(N0, n1, k1, m_star)),
                 "upper_bound_M_U_at_level": C.hypergeom_upper_bound_exact(N0, n1, k1, lvl1)},
        "run2": {"n": n2, "k": k2, "support_pvalue": float(C.support_pvalue_exact(N0, n2, k2, m_star)),
                 "support_pvalue_exact_30": str(C.support_pvalue_exact(N0, n2, k2, m_star).limit_denominator(10 ** 30)),
                 "refute_pvalue": float(C.refute_pvalue_exact(N0, n2, k2, m_star)),
                 "upper_bound_M_U_at_level": C.hypergeom_upper_bound_exact(N0, n2, k2, lvl2)},
    }
    p["run2"]["support_at_level"] = Fraction(p["run2"]["support_pvalue"]) <= lvl2
    p["run2"]["margin_to_level"] = float(lvl2 - C.support_pvalue_exact(N0, n2, k2, m_star))
    p["run2"]["support_pvalue_at_n_minus_1"] = float(C.support_pvalue_exact(N0, n2 - 1, 0, m_star))
    declared = {
        "required_n_run1": _rec(r1, "calc_required_n")["output"]["value"],
        "support_pvalue_run1": _rec(r1, "calc_support_pvalue")["output"]["value"],
        "refute_pvalue_run1": _rec(r1, "calc_refute_pvalue")["output"]["value"],
        "support_pvalue_run2": _rec(r2, "calc_support_pvalue_r2")["output"]["value"],
        "refute_pvalue_run2": _rec(r2, "calc_refute_pvalue_r2")["output"]["value"],
        "m_upper_run1": _rec(r1, "calc_m_upper")["output"]["value"], "m_upper_run2": _rec(r2, "calc_m_upper_r2")["output"]["value"],
    }
    variants = {
        "family_of_two": [(n1, alpha / 2), (n2, alpha / 2)],
        "first_run_at_full_alpha": [(n1, alpha), (n2, alpha / 2)],
        "both_runs_at_full_alpha": [(n1, alpha), (nmin_full, alpha)],
    }
    fam = {k: family_error(N0, m_star, v) for k, v in variants.items()}
    claims = {}
    cp = Path(a.claims)
    if cp.exists():
        cj = json.loads(cp.read_text(encoding="utf-8"))
        for f in cj.get("families", []):
            mw = f.get("max_wrong_definite", {})
            claims[f["variant"]] = {"argmax_M": mw.get("argmax_M"), "max": (mw.get("probability") or {}).get("output"),
                                    "runs": [(r["n"], r["family_size"]) for r in f["runs"]]}
    comparison = {}
    for k, v in fam.items():
        c = claims.get(k)
        comparison[k] = {"mc_verify_max": v["max_wrong_definite"], "mc_verify_argmax_M": v["argmax_M"],
                         "w5_max": c["max"] if c else None, "w5_argmax_M": c["argmax_M"] if c else None,
                         "match": bool(c) and c["argmax_M"] == v["argmax_M"] and abs(c["max"] - v["max_wrong_definite"]) <= 1e-9,
                         "w5_runs_n_family_size": c["runs"] if c else None}
    out = {
        "what": "Независимый пересчёт семейства из двух прогонов BLINDSPOT (точная арифметика mc_verify.calc)",
        "command": "python -m mc_verify.blindspot_family",
        "inputs": {"files": {_rel(f): hashlib.sha256(f.read_bytes()).hexdigest() for f in (f1, f2)},
                   "N0": N0, "T1": T1, "tau": tau, "alpha": str(alpha), "family_size_run1": fs1, "family_size_run2": fs2,
                   "w5_numbers_from": _rel(cp) if cp.exists() else None},
        "model": __doc__.split("Модель процедуры")[1].strip(),
        "m_star": m_star,
        "min_n_support_at_level_run2": nmin, "min_n_support_at_full_alpha": nmin_full,
        "pvalues": p, "declared_in_records": declared,
        "declared_match": {
            "required_n": declared["required_n_run1"] == nmin,
            "support_pvalue_run1": C.values_match(declared["support_pvalue_run1"], p["run1"]["support_pvalue"], "x"),
            "refute_pvalue_run1": C.values_match(declared["refute_pvalue_run1"], p["run1"]["refute_pvalue"], "x"),
            "support_pvalue_run2": C.values_match(declared["support_pvalue_run2"], p["run2"]["support_pvalue"], "x"),
            "refute_pvalue_run2": C.values_match(declared["refute_pvalue_run2"], p["run2"]["refute_pvalue"], "x"),
            "m_upper_run1": declared["m_upper_run1"] == p["run1"]["upper_bound_M_U_at_level"],
            "m_upper_run2": declared["m_upper_run2"] == p["run2"]["upper_bound_M_U_at_level"],
        },
        "family_error": fam,
        "comparison_with_w5": comparison,
        "linkage_probes": linkage_probes(r2, use_blackbox=not a.no_blackbox),
        "caveat": "Пересчёт проверяет арифметику при выполненных предпосылках (простая случайная выборка, один просмотр, "
                  "независимые прогоны, безошибочная эталонная процедура). Он не проверяет, что предпосылки выполнены, и не "
                  "покрывает случай непредъявленного прежнего прогона. Совпадение с W5 — согласие двух реализаций одной модели процедуры.",
    }
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"min_n": nmin, "declared_match": out["declared_match"],
                      "comparison": {k: (v["mc_verify_max"], v["mc_verify_argmax_M"], v["w5_max"], v["w5_argmax_M"], v["match"]) for k, v in comparison.items()}},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
