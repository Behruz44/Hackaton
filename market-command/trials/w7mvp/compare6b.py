"""W7, T-W7-6: повторный прогон по приложению A (A1, A2). Сверка sha256 приложения по манифесту перед вызовом."""
from __future__ import annotations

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
C = _sib("compare6")
X = C.X
OUT = L.EVID / "results6b.json"


def main():
    man = json.loads((X.EXP6 / "addendum_A_manifest.json").read_text(encoding="utf-8"))
    assert L.sha256_file(X.EXP6 / "addendum_A.json") == man["files"]["addendum_A.json"]
    _, f6, mx, f5 = C.load_exp()
    res = {"A1_matrix": [], "A1_declared": [], "A2": None}
    for c in mx["cases"]:
        if not (c["id"].endswith("-reused") or c["id"].endswith("-thr")):
            continue
        form = dict(c["form"])
        for k in ("sample_reused", "threshold_changed_after_results"):
            if form.get(k) == "yes":
                form[k] = True
        r, exc, b0, b1 = C.call_blind(form)
        s = C.summarize(r)
        checks = {"no_exception": exc is None, "status_insufficient": s is not None and s["status"] == "insufficient_evidence",
                  "no_definite_verdict": r is not None and not C.definite_of(r), "journal_not_provided": s is not None and s["journal_provided"] in (False, None)}
        res["A1_matrix"].append({"id": c["id"], "pass": all(checks.values()), "checks": checks, "got": s})
    for c in f6["forged"]:
        if not c["id"].startswith("D-") or not (c["id"].endswith("declared_sample_reused") or c["id"].endswith("declared_threshold_changed")):
            continue
        docs = X.make_docs(c["spec"])
        form = X.apply_form_change(X.form_of(c["spec"], docs), {k: True for k in c["form_change"]})
        r, exc, b0, b1 = C.call_blind(form)
        s = C.summarize(r)
        checks = {"no_exception": exc is None, "status_insufficient": s is not None and s["status"] == "insufficient_evidence",
                  "no_definite_verdict": r is not None and not C.definite_of(r), "journal_not_verified": s is not None and s["journal_verified"] is not True}
        res["A1_declared"].append({"id": c["id"], "pass": all(checks.values()), "checks": checks, "got": s})
    c = next(x for x in f5["bad_forms"] if x["id"] == "B-hostile-57")
    r, exc, _, _ = C.call_f5_check(c["form"])
    full = (r or {}).get("refusal_reason") or ""
    res["A2"] = {"id": c["id"], "pass": r is not None and r.get("status") == "refused" and r.get("refusal_field") == "product" and "нет в каталоге" in full,
                 "reason_length": len(full), "status": (r or {}).get("status")}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print("A1 matrix", sum(x["pass"] for x in res["A1_matrix"]), "/", len(res["A1_matrix"]), "| A1 declared", sum(x["pass"] for x in res["A1_declared"]), "/", len(res["A1_declared"]), "| A2", res["A2"])
    for x in res["A1_matrix"] + res["A1_declared"]:
        if not x["pass"]:
            print(x["id"], [k for k, v in x["checks"].items() if not v], x["got"]["status"], x["got"]["refusal_reason"])


if __name__ == "__main__":
    sys.path.insert(0, str(L.REPO))
    main()
