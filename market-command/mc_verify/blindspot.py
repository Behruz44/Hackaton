"""python -m mc_verify.blindspot → evidence/w7/blindspot_recalc.json

Независимый пересчёт контрольных чисел BLINDSPOT собственной точной реализацией (mc_verify.calc)
и сравнение со значениями в fixtures/valid/bundle_valid.json и bundle_blindspot_supported.json.
"""
import json
import sys
from decimal import Decimal, getcontext
from fractions import Fraction

from . import calc as C
from .blackbox import ROOT

OUT = ROOT / "evidence" / "w7" / "blindspot_recalc.json"
N0, T1, TAU, ALPHA, K = 9500, 100, 0.2, 0.05, 0


def _dec(fr: Fraction, digits=30):
    getcontext().prec = digits
    return str(Decimal(fr.numerator) / Decimal(fr.denominator))


def recompute():
    a = C.dec(ALPHA)
    m_star = C.fnr_threshold_count([T1], {"tau": TAU})
    res = {"inputs": {"N0": N0, "T1": T1, "tau": TAU, "alpha": ALPHA, "k": K},
           "m_star": m_star,
           "m_star_formula": "floor(tau * T1 / (1 - tau)), tau читается как 1/5"}
    for n in (300, 1033):
        mu = C.hypergeom_upper_bound_exact(N0, n, K, a)
        ps = C.support_pvalue_exact(N0, n, K, m_star)
        pr = C.refute_pvalue_exact(N0, n, K, m_star)
        res[f"n={n}"] = {
            "upper_bound_M_U": mu,
            "fnr_upper_bound": mu / (mu + T1),
            "P_K_le_k_at_M_U": _dec(C.hyper_cdf_le(N0, mu, n, K)),
            "P_K_le_k_at_M_U_plus_1": _dec(C.hyper_cdf_le(N0, mu + 1, n, K)),
            "support_pvalue": float(ps), "support_pvalue_30_digits": _dec(ps),
            "refute_pvalue": float(pr), "refute_pvalue_30_digits": _dec(pr),
            "support_at_alpha": ps <= a, "refute_at_alpha": pr <= a,
        }
    nmin = C.min_n_support_exact(N0, m_star, a, K)
    res["min_n_support_k0"] = nmin
    res["min_n_check"] = {
        f"P(K<=0 | M={m_star + 1}, n={nmin - 1})": _dec(C.hyper_cdf_le(N0, m_star + 1, nmin - 1, K)),
        f"P(K<=0 | M={m_star + 1}, n={nmin})": _dec(C.hyper_cdf_le(N0, m_star + 1, nmin, K)),
    }
    return res


def fixture_values(name):
    d = json.loads((ROOT / "fixtures" / "valid" / name).read_text(encoding="utf-8"))
    calcs = {r["id"]: r for r in d["records"] if r["type"] == "calculation"}
    obs = {r["id"]: r["value"] for r in d["records"] if r["type"] == "observation"}
    return {
        "n": obs.get("obs_audit_sample_n"), "k": obs.get("obs_audit_positive_k"), "N0": obs.get("obs_audit_frame_n0"),
        "T1": obs.get("obs_flagged_positive_t1"),
        "m_star": calcs["calc_m_star"]["output"]["value"], "tau": calcs["calc_m_star"]["params"].get("tau"),
        "upper_bound_M_U": calcs["calc_m_upper"]["output"]["value"],
        "support_pvalue": calcs["calc_support_pvalue"]["output"]["value"],
        "refute_pvalue": calcs["calc_refute_pvalue"]["output"]["value"],
        "min_n_support_k0": calcs["calc_required_n"]["output"]["value"],
    }


def compare(mine, fx):
    n = fx["n"]
    key = f"n={n}"
    rows = []

    def row(name, m, f, fn):
        rows.append({"quantity": name, "mc_verify": m, "fixture": f, "match": C.values_match(f, m, fn),
                     "rule": "целые — точное равенство; иначе |a-b| <= 1e-9*max(1,|a|,|b|) (CALC.md)"})
    row("m_star", mine["m_star"], fx["m_star"], "fnr_threshold_count")
    if key in mine:
        row("upper_bound_M_U", mine[key]["upper_bound_M_U"], fx["upper_bound_M_U"], "hypergeom_upper_bound")
        row("support_pvalue", mine[key]["support_pvalue"], fx["support_pvalue"], "hypergeom_support_pvalue")
        row("refute_pvalue", mine[key]["refute_pvalue"], fx["refute_pvalue"], "hypergeom_refute_pvalue")
    row("min_n_support_k0", mine["min_n_support_k0"], fx["min_n_support_k0"], "hypergeom_min_n_support")
    return rows


def main():
    mine = recompute()
    out = {
        "what": "Независимый пересчёт контрольных чисел BLINDSPOT (точная гипергеометрия, mc_verify.calc)",
        "command": "python -m mc_verify.blindspot",
        "recomputed": mine,
        "comparison": {},
        "caveat": "Совпадение с фикстурами показывает согласие двух реализаций одних определений CALC.md; "
                  "правильность самих определений (выбор одностороннего уровня, M = m_star + 1 для поддержки) этим не доказывается.",
    }
    for name in ("bundle_valid.json", "bundle_blindspot_supported.json"):
        fx = fixture_values(name)
        out["comparison"][name] = {"fixture_inputs": {k: fx[k] for k in ("N0", "T1", "tau", "n", "k")}, "rows": compare(mine, fx)}
    out["all_match"] = all(r["match"] for c in out["comparison"].values() for r in c["rows"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out["recomputed"][k] for k in ("m_star", "min_n_support_k0")}, ensure_ascii=False))
    for n in (300, 1033):
        r = out["recomputed"][f"n={n}"]
        print(f"n={n}: M_U={r['upper_bound_M_U']} p_support={r['support_pvalue']!r} p_refute={r['refute_pvalue']!r}")
    print("совпадение с фикстурами:", out["all_match"], "->", OUT)
    return 0 if out["all_match"] else 1


if __name__ == "__main__":
    sys.exit(main())
