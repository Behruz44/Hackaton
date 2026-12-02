"""W7, T-W7-9, шаг 1: ожидания для F6 через страницу рабочего места (w.fn=det, w.d.journal из demo/journals). Пишутся ДО обращения к странице.

Не импортирует mc_*. Журналы из demo/journals я читаю как файлы и проверяю своим верификатором по PROTOCOL.md (expect6.my_verify); вердикты — моя
точная гипергеометрия (expect6.expected_verdict). Форма задаётся явными полями w.d.* (как у образца 0 из examples: claimed_share 0.2, flagged_positive 100,
alpha 0.05, family_size 2, synthetic), число записей и промахов берётся из самого журнала.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from fractions import Fraction
from pathlib import Path


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
X6 = _sib("expect6")
EXP9 = L.EVID / "expectations9"
JDIR = L.REPO / "demo" / "journals"
JOURNALS = ("detector_supported", "detector_insufficient", "forged_sample_replaced")
TAU, T1 = 0.2, 100


def form_for(counts, design, **over):
    f = {**X6.X1.F6_BASE, "claimed_share": TAU, "unflagged_records": counts["N0"], "flagged_positive": T1, "alpha": design["alpha"], "family_size": design["family_size"],
         "sample_size": counts["n"], "observed_misses": counts["k"], "prior_runs": 1}
    f.update(over)
    return f


def build():
    out = {"journals": [], "mismatch": [], "declared": [], "no_journal": [], "bad_names": []}
    base = {}
    for name in JOURNALS:
        p = JDIR / f"{name}.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        v = X6.my_verify(d["frame"], d["log"], d["results"])
        assert v["format_error"] is None
        c, des = v["counts"], v["design"]
        ev = X6.expected_verdict(TAU, T1, c["N0"], c["n"], c["k"], des["alpha"], des["family_size"])
        level = Fraction(str(des["alpha"])) / des["family_size"]
        ms = L.m_star(TAU, T1)
        req = L.min_n_support(c["N0"], ms, level, 0)
        mu = L.m_upper(c["N0"], c["n"], c["k"], level)
        pre = X6.pre_status(v)
        all_ok = all(s == "verified" for s in pre.values())
        base[name] = (c, des)
        out["journals"].append({
            "name": name, "file_sha256": L.sha256_file(p), "my_counts": c, "my_design": des, "my_preconditions": pre, "form": form_for(c, des),
            "expect": {"journal_verified": all_ok, "status": ev["status"] if all_ok else "insufficient_evidence", "definite": all_ok and ev["status"] != "insufficient_evidence",
                       "if_verified_status": ev["status"], "numbers": {"m_star": ms, "support_pvalue": ev["p_support"], "refute_pvalue": ev["p_refute"], "level_per_check": float(level),
                                                                         "required_n": req[0], "m_upper": mu[0] if isinstance(mu, tuple) else mu,
                                                                         "N0": c["N0"], "n": c["n"], "k": c["k"]},
                       "note": "числа на странице показываются и при verified, и при нарушении; проверяются те, что страница показывает (по моему разбору), на равенство моим"}})
    c, des = base["detector_supported"]
    f0 = form_for(c, des)
    for fid, ch in (("n_plus1", {"sample_size": c["n"] + 1}), ("alpha_looser", {"alpha": 0.1}), ("family_3", {"family_size": 3}), ("k_plus1", {"observed_misses": 1}), ("N0_plus1", {"unflagged_records": c["N0"] + 1})):
        out["mismatch"].append({"id": "mm-" + fid, "journal": "detector_supported", "form": {**f0, **ch}, "expect": {"status": "insufficient_evidence", "definite": False, "journal_verified": False, "some_precondition_violated": True}})
    for fid, ch in (("frame_no", {"frame_committed_before_seed": "no"}), ("draw_no", {"sample_matches_draw": "no"})):
        out["declared"].append({"id": "decl-" + fid, "journal": "detector_supported", "form": {**f0, **ch}, "expect": {"status": "insufficient_evidence", "definite": False}})
    for tag, n, k in (("S", 1255, 0), ("U", 300, 0), ("R", 1255, 12)):
        out["no_journal"].append({"id": "nj-" + tag, "form": form_for({"N0": 9500, "n": n, "k": k}, {"alpha": 0.05, "family_size": 2}),
                                  "expect": {"status": "insufficient_evidence", "definite": False, "journal_provided": False,
                                             "if_journal_were_verified": X6.expected_verdict(TAU, T1, 9500, n, k, 0.05, 2)["status"]}})
    out["bad_names"] = [{"id": "bad-" + str(i), "name": n, "expect": {"http": 400}} for i, n in enumerate(
        ["nonexistent", "DETECTOR_SUPPORTED", "detector_supported.json", "../detector_supported", "detector_supported%00", "", "a" * 200, "detector supported", "detector_supported/../x", "<script>alert(1)</script>"])]
    out["case_step"] = {"rule": "F6-шаг (журнал detector_supported) добавляется в дело; hash шага в /case.json равен хешу, показанному на странице F6 (мой разбор: 64-значный hex на странице); "
                                 "выгрузка проходит правила E4 из T-W7-8; числа шага в JSON: m* = 25, p опоры, n и k журнала = мои"}
    out["recheck_T_INV_2"] = {"D22": "F4 с введёнными числами при отказе ядра: на странице и в деле цена товара 6282.9 -> 6403.2 (+1.9147 %) и цена входа 6800.8 -> 7019.1 (+3.2099 %) = мои ожидания E1 (expectations5 I1)",
                              "D23": "хеш результата F4 показан на странице (compare8b E2)"}
    return {"rules_version": "w7-expect-9", "tau": TAU, "T1": T1, **out}


def main():
    EXP9.mkdir(parents=True, exist_ok=True)
    doc = build()
    p = EXP9 / "e9.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    man = {"files": {"e9.json": L.sha256_file(p)}, "generator_sha256": L.sha256_file(Path(__file__)), "mc_modules_loaded": sorted(m for m in sys.modules if m.startswith("mc_")),
           "journals_sha256": {n: L.sha256_file(JDIR / f"{n}.json") for n in JOURNALS}}
    (EXP9 / "manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for j in doc["journals"]:
        print(j["name"], j["my_preconditions"], j["expect"]["status"], j["expect"]["numbers"])
    print(man["mc_modules_loaded"])


if __name__ == "__main__":
    main()
