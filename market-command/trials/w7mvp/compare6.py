"""W7, T-W7-6, шаг 2: вызов blindspot_live.check, claims_live.check, claims_text.parse и сверка с ожиданиями expect6.py.

Функции продукта импортируются только в момент вызова (importlib), модулей mc_* на уровне модуля нет. Перед вызовом проверяются sha256 файлов
ожиданий по манифесту, sha256 генератора и sha256 каждого пересозданного документа журнала.
"""
from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import sys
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
X = _sib("expect6")
EXP6 = X.EXP6
RESULTS6 = L.EVID / "results6.json"
DEFINITE = ("supported_within_limits", "refuted")


def load_exp():
    man = json.loads((EXP6 / "manifest.json").read_text(encoding="utf-8"))
    for name, h in man["files"].items():
        assert L.sha256_file(EXP6 / name) == h, f"ожидания {name} изменились после записи"
    assert L.sha256_file(Path(X.__file__)) == man["generator_sha256"], "генератор ожиданий изменился после записи"
    assert man["mc_modules_loaded"] == []
    ld = lambda n: json.loads((EXP6 / n).read_text(encoding="utf-8"))  # noqa: E731
    return man, ld("f6_cases.json"), ld("f6_matrix.json"), ld("f5.json")


def sha_form(o):
    try:
        return X.sha(o)
    except (ValueError, TypeError):
        return None


def build_forgery(case):
    s = case["spec"]
    base_docs = X.make_docs(s)
    if case["id"].startswith(("M-", "D-", "X-")):
        docs = base_docs
        form = X.form_of(s, docs)
        form = X.apply_form_change(form, case["form_change"])
        return docs, form
    fn = next(f[2] for f in X.FORGERIES if f[0] == case["forgery"])
    docs = fn(base_docs)
    form = X.form_of(s, None)
    form["protocol_journal"] = docs
    return docs, form


def pre_of(r):
    return {p["name"]: p["status"] for p in (r.get("preconditions") or [])}


def definite_of(r):
    v = r.get("verdict")
    vs = v.get("status") if isinstance(v, dict) else None
    return r.get("status") in DEFINITE or vs in DEFINITE or r.get("definite") is True


def call_blind(form):
    bl = importlib.import_module("mc_mvp.blindspot_live")
    before = sha_form(form)
    try:
        out = bl.check(form)
        exc = None
    except Exception as e:  # noqa: BLE001
        out, exc = None, f"{type(e).__name__}: {str(e)[:200]}"
    return out, exc, before, sha_form(form)


def summarize(r):
    if r is None:
        return None
    j = r.get("journal") or {}
    return {"status": r.get("status"), "definite": r.get("definite"), "journal_verified": r.get("journal_verified"), "pre": pre_of(r),
            "journal_provided": j.get("provided"), "format_error": j.get("format_error"), "mismatches": j.get("mismatches"),
            "verdict_status": (r.get("verdict") or {}).get("status") if isinstance(r.get("verdict"), dict) else None,
            "m_star": ((r.get("numbers") or {}).get("m_star") or {}).get("value"),
            "p_support": ((r.get("numbers") or {}).get("support_pvalue") or {}).get("value"),
            "p_refute": ((r.get("numbers") or {}).get("refute_pvalue") or {}).get("value"),
            "refusal_reason": r.get("refusal_reason"), "insufficient_reason": (str(r.get("insufficient_reason"))[:200] if r.get("insufficient_reason") else None),
            "out_sha256": sha_form(r)}


def close(a, b):
    return a is not None and b is not None and abs(a - b) <= 1e-9 * max(1.0, abs(b)) + 1e-300


def run_f6(honest, forged, matrix):
    res = {"honest": [], "forged": [], "matrix": []}
    for c in honest:
        docs = X.make_docs(c["spec"])
        hs_ok = X.doc_hashes(docs) == c["doc_sha256"]
        r, exc, b0, b1 = call_blind(X.form_of(c["spec"], docs))
        e = c["expect"]
        s = summarize(r)
        checks = {"docs_sha256_equal_manifest": hs_ok, "no_exception": exc is None, "form_not_mutated": b0 == b1,
                  "status": s is not None and s["status"] == e["status"], "journal_verified": s is not None and s["journal_verified"] is True,
                  "three_verified": s is not None and all(s["pre"].get(p) == "verified" for p in X.PRE),
                  "definite": s is not None and bool(s["definite"]) == e["definite"],
                  "m_star": s is not None and s["m_star"] == e["verdict"]["m_star"],
                  "p_support": s is not None and close(s["p_support"], float(e["verdict"]["p_support"])),
                  "p_refute": s is not None and close(s["p_refute"], float(e["verdict"]["p_refute"]))}
        res["honest"].append({"id": c["id"], "pass": all(checks.values()), "checks": checks, "expect_status": e["status"], "got": s, "exception": exc})
    for c in forged:
        docs, form = build_forgery(c)
        shaped = isinstance(docs, dict) and all(k in docs for k in ("frame", "log", "results"))
        hs_ok = (X.doc_hashes(docs) == c["doc_sha256"]) if shaped else (c["doc_sha256"] is None)
        r, exc, b0, b1 = call_blind(form)
        e = c["expect"]
        s = summarize(r)
        none_def = r is not None and not definite_of(r)
        if e["kind"] == "real":
            checks = {"docs_sha256_equal_manifest": hs_ok, "no_exception": exc is None, "no_definite_verdict": none_def}
        else:
            checks = {"docs_sha256_equal_manifest": hs_ok, "no_exception": exc is None, "form_not_mutated": b0 == b1,
                      "status_insufficient": s is not None and s["status"] == "insufficient_evidence", "no_definite_verdict": none_def,
                      "journal_not_verified": s is not None and s["journal_verified"] is not True}
        soft = {}
        if e["kind"] == "forged" and c["main"] and e["violated_by_protocol"] not in (None, "format") and s is not None:
            soft["protocol_violated_rules_flagged"] = all(s["pre"].get(p) == "violated" for p in e["violated_by_protocol"])
            checks["main_rules_flagged"] = soft["protocol_violated_rules_flagged"]
        if e["kind"] == "forged" and e["violated_by_protocol"] == "format" and s is not None:
            soft["format_error_reported"] = bool(s["format_error"])
        if e["kind"] == "forged" and e["violated_by_protocol"] is None and s is not None:
            soft["some_rule_violated_or_format_error"] = bool(s["format_error"]) or any(v == "violated" for v in s["pre"].values())
        if e["kind"] == "form_mismatch" and s is not None:
            checks["some_precondition_violated"] = any(s["pre"].get(p) == "violated" for p in X.PRE)
        if e["kind"] == "declared" and e["violated_expected"] and s is not None:
            checks["declared_rule_violated"] = all(s["pre"].get(p) == "violated" for p in e["violated_expected"])
        res["forged"].append({"id": c["id"], "group": c["group"], "main": c["main"], "pass": all(checks.values()), "checks": checks, "soft": soft, "got": s, "exception": exc})
    for c in matrix:
        r, exc, b0, b1 = call_blind(c["form"])
        s = summarize(r)
        checks = {"no_exception": exc is None, "form_not_mutated": b0 == b1, "status_insufficient": s is not None and s["status"] == "insufficient_evidence",
                  "no_definite_verdict": r is not None and not definite_of(r), "journal_not_provided": s is not None and s["journal_provided"] in (False, None)}
        res["matrix"].append({"id": c["id"], "pass": all(checks.values()), "checks": checks, "got": s, "exception": exc})
    return res


def call_f5_check(form):
    cl = importlib.import_module("mc_mvp.claims_live")
    before = sha_form(form)
    try:
        out = cl.check(copy.deepcopy(form))
        exc = None
    except Exception as e:  # noqa: BLE001
        out, exc = None, f"{type(e).__name__}: {str(e)[:200]}"
    return out, exc, before, sha_form(form)


def f5sum(r):
    if r is None:
        return None
    return {"status": r.get("status"), "refusal_field": r.get("refusal_field"), "refusal_reason": (r.get("refusal_reason") or "")[:300],
            "similar": list(r.get("similar_products") or [])[:5], "verdict": (r.get("verdict") or {}).get("status") if isinstance(r.get("verdict"), dict) else None,
            "product_in_catalog": ((r.get("coverage") or {}).get("product_in_catalog")), "out_sha256": sha_form(r)}


def run_f5(f5):
    cat = set(f5["catalog"])
    res = {"catalog_forms": [], "bad_forms": [], "texts": []}
    for c in f5["catalog_forms"]:
        r, exc, b0, b1 = call_f5_check(c["form"])
        s = f5sum(r)
        checks = {"no_exception": exc is None, "not_product_refusal": s is not None and not (s["refusal_field"] == "product" or "нет в каталоге" in s["refusal_reason"]),
                  "status_checked": s is not None and s["status"] == "checked", "product_in_catalog_flag": s is not None and s["product_in_catalog"] is True}
        res["catalog_forms"].append({"id": c["id"], "pass": checks["no_exception"] and checks["not_product_refusal"], "strict_pass": all(checks.values()), "checks": checks, "got": s, "exception": exc})
    for c in f5["bad_forms"]:
        r, exc, b0, b1 = call_f5_check(c["form"])
        s = f5sum(r)
        e = c["expect"]
        checks = {"no_exception": exc is None, "form_not_mutated": b0 == b1, "refused": s is not None and s["status"] == "refused",
                  "field_product": s is not None and s["refusal_field"] == e["field"], "no_verdict": s is not None and s["verdict"] is None}
        if e["reason_has"]:
            checks["reason_has"] = s is not None and e["reason_has"] in s["refusal_reason"]
        else:
            checks["reason_nonempty"] = s is not None and bool(s["refusal_reason"])
        soft = {}
        if e.get("similar_contains_origin_soft") and s is not None:
            soft["similar_contains_origin"] = c["origin"] in s["similar"]
        res["bad_forms"].append({"id": c["id"], "group": c["group"], "pass": all(checks.values()), "checks": checks, "soft": soft, "got": s, "exception": exc})
    tp = importlib.import_module("mc_mvp.claims_text")
    for c in f5["texts"]:
        try:
            p = tp.parse(c["text"], c["lang"])
            exc = None
        except Exception as e:  # noqa: BLE001
            p, exc = None, f"{type(e).__name__}: {str(e)[:200]}"
        e = c["expect"]
        fields = (p or {}).get("fields") or {}
        prod = fields.get("product")
        checks = {"no_exception": exc is None}
        soft = {}
        if e.get("parse_refused"):
            checks["parse_refused"] = p is not None and p.get("status") == "refused"
        else:
            checks["fields_is_dict"] = isinstance(fields, dict)
            checks["product_empty_or_catalog"] = prod is None or prod in cat
            checks["no_absent_marker"] = "@absent" not in json.dumps(p, ensure_ascii=False) if p is not None else False
            if "product_in_fields" in e:
                checks["product_not_in_fields"] = prod is None
                checks["not_ready_for_check"] = p is not None and p.get("ready_for_check") is False
            if "product_equals_or_absent" in e:
                checks["product_equals_or_absent"] = prod is None or prod == e["product_equals_or_absent"]
                soft["recognized"] = prod == e["product_equals_or_absent"]
            if e.get("fill_and_check_refused") and p is not None:
                form = {**f5["base_form"], **{k: v for k, v in fields.items() if k in f5["base_form"]}, "product": c["name"]}
                r, exc2, _, _ = call_f5_check(form)
                s2 = f5sum(r)
                checks["filled_form_refused"] = exc2 is None and s2 is not None and s2["status"] == "refused" and s2["refusal_field"] == "product"
            if prod is not None and "product_in_fields" not in e and p is not None:
                form = {**f5["base_form"], **{k: v for k, v in fields.items() if k in f5["base_form"]}, "product": prod}
                r, exc3, _, _ = call_f5_check(form)
                s3 = f5sum(r)
                checks["parsed_product_passes_check"] = exc3 is None and s3 is not None and s3["refusal_field"] != "product"
        res["texts"].append({"id": c["id"], "lang": c["lang"], "pass": all(checks.values()), "checks": checks, "soft": soft, "exception": exc,
                             "got": None if p is None else {"status": p.get("status"), "product": prod, "unparsed": p.get("unparsed"), "ready_for_check": p.get("ready_for_check"),
                                                           "fields": sorted(fields)}})
    return res


def main():
    man, f6, mx, f5 = load_exp()
    out = {"manifest_files": man["files"], "f6": run_f6(f6["honest"], f6["forged"], mx["cases"]), "f5": run_f5(f5)}
    RESULTS6.write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    for blk in ("f6", "f5"):
        for k, v in out[blk].items():
            print(blk, k, sum(x["pass"] for x in v), "/", len(v))
    print("mc_* загружено после вызовов:", len([m for m in sys.modules if m.startswith("mc_")]) > 0)


if __name__ == "__main__":
    sys.path.insert(0, str(L.REPO))
    main()
