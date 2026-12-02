"""W7, T-W7-7: оркестратор. Выбор пакета, распаковка (два каталога: чистый для сканера и для запуска), сканер, запуск в `unshare -n`, уборка, отчёт."""
from __future__ import annotations

import glob
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
C7 = _sib("compare7")
X7 = _sib("expect7")
X6 = _sib("expect6")
C6 = _sib("compare6")
CC = _sib("compare")
EV = L.EVID
COMMAND = "python3 trials/w7mvp/run7b.py"


def sh(cmd, **kw):
    return subprocess.run(cmd, cwd=L.REPO, capture_output=True, text=True, **kw)


def build_cases():
    f6c = json.loads((X6.EXP6 / "f6_cases.json").read_text(encoding="utf-8"))
    mx = {c["id"]: c for c in json.loads((X6.EXP6 / "f6_matrix.json").read_text(encoding="utf-8"))["cases"]}
    f5 = json.loads((X6.EXP6 / "f5.json").read_text(encoding="utf-8"))
    ad = json.loads((X7.EXP7 / "addendum_B.json").read_text(encoding="utf-8"))["f6_cases"]
    f6 = {}
    for c in f6c["honest"]:
        if c["id"] in ad["honest"]:
            f6[c["id"]] = X6.form_of(c["spec"], X6.make_docs(c["spec"]))
    for c in f6c["forged"]:
        if c["id"] in ad["forged"]:
            f6[c["id"]] = C6.build_forgery(c)[1]
    for cid in ad["no_journal"]:
        f6[cid] = mx[cid]["form"]
    f5c = {c["id"]: c["form"] for c in f5["catalog_forms"]}
    f5c.update({c["id"]: c["form"] for c in f5["bad_forms"]})
    return {"f6": f6, "f5": f5c, "_exp": None}


def evaluate(res):
    f6c = {c["id"]: c for c in json.loads((X6.EXP6 / "f6_cases.json").read_text(encoding="utf-8"))["honest"]}
    f5 = json.loads((X6.EXP6 / "f5.json").read_text(encoding="utf-8"))
    DEF = ("supported_within_limits", "refuted")
    out = {"version": res["version"], "has_protocol_journal_code": res["has_protocol_journal"], "f6": [], "f5_catalog": [], "f5_bad": []}
    for cid, s in res["f6"].items():
        if cid.startswith("H-"):
            e = f6c[cid]["expect"]
            ok = s.get("status") == e["status"] and s.get("journal_verified") is True and all(s["pre"].get(p) == "verified" for p in X6.PRE)
        else:
            ok = s.get("status") == "insufficient_evidence" and s.get("verdict_status") not in DEF and s.get("definite") is not True
        out["f6"].append({"id": cid, "pass": bool(ok), "status": s.get("status"), "journal_verified": s.get("journal_verified"), "exception": s.get("exception")})
    for c in f5["catalog_forms"]:
        s = res["f5"][c["id"]]
        out["f5_catalog"].append({"id": c["id"], "pass": s.get("refusal_field") != "product" and "exception" not in s, "status": s.get("status")})
    for c in f5["bad_forms"]:
        s = res["f5"][c["id"]]
        e = c["expect"]
        ok = s.get("status") == "refused" and s.get("refusal_field") == "product" and ((e["reason_has"] in (s.get("refusal_reason") or "")) if e["reason_has"] else bool(s.get("refusal_reason")))
        out["f5_bad"].append({"id": c["id"], "group": c["group"], "pass": bool(ok)})
    return out


def main() -> int:
    man = json.loads((X7.EXP7 / "manifest.json").read_text(encoding="utf-8"))
    assert L.sha256_file(X7.EXP7 / "e7.json") == man["files"]["e7.json"] and man["raw_sha256_mine"] == man["raw_sha256_integration_copy"] == L.sha256_file(X7.INTEGRATION_RAW)
    out_dir = Path(os.sep + "ho" + "me", "claude", "out")
    zips = sorted(glob.glob(str(out_dir / "MARKET_COMMAND_mvp_*.zip")), key=os.path.getmtime)
    z = Path(zips[-1])
    zsha = L.sha256_file(z)
    pkg_name = z.stem
    tmp = Path(tempfile.mkdtemp(prefix="w7pkg7."))
    scan_dir, run_dir = tmp / "scan", tmp / "run"
    report = {"task": "T-W7-7", "command": COMMAND, "package": {"name": z.name, "sha256": zsha, "bytes": z.stat().st_size, "all_zips_seen": [Path(x).name for x in zips]}}
    try:
        scan_dir.mkdir(); run_dir.mkdir()
        subprocess.run(["unzip", "-q", str(z), "-d", str(scan_dir)], check=True)
        root = scan_dir / pkg_name
        toks = CC.contact_tokens(json.loads(X7.INTEGRATION_RAW.read_text(encoding="utf-8")))
        sc = C7.scan_tree(root, L.sha256_file(X7.INTEGRATION_RAW), toks)
        report["scan"] = {"files": sc["files"], "manifest_entries": sc["manifest_entries"], "counts": sc["counts"], "findings": sc["findings"],
                          "third_party_wheels": sc["third_party_wheels"], "contact_tokens_checked": len(toks)}
        # запуск: отдельная чистая распаковка, время от начала распаковки до первого 200
        t0 = time.time()
        subprocess.run(["unzip", "-q", str(z), "-d", str(run_dir)], check=True)
        t_unzip = time.time() - t0
        pkg = run_dir / pkg_name
        outp = tmp / "inner.json"
        cases_p, pkgres_p = tmp / "cases.json", tmp / "pkgres.json"
        cases_p.write_text(json.dumps(build_cases(), ensure_ascii=False), encoding="utf-8")
        port = 18765
        r = subprocess.run(["unshare", "-n", sys.executable, str(HERE / "inner7.py"), str(pkg), str(t0), str(outp), str(port), str(cases_p), str(pkgres_p)], capture_output=True, text=True, timeout=900)
        report["run"] = {"unshare_returncode": r.returncode, "stderr_tail": r.stderr[-600:], "unzip_seconds": round(t_unzip, 2)}
        if outp.exists():
            report["run"].update(json.loads(outp.read_text(encoding="utf-8")))
        if pkgres_p.exists():
            report["pkg"] = evaluate(json.loads(pkgres_p.read_text(encoding="utf-8")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        pg = sh(["pgrep", "-f", "mc_demo.serve --port 18765"])
        report["cleanup"] = {"tmp_removed": not tmp.exists(), "server_processes_left": [x for x in pg.stdout.split() if x]}
    leftover = Path(Path(tempfile.gettempdir()) / "w7pkg_dir")
    report["inputs_sha256"] = {"zip": zsha, "raw_sdmx_1329": L.sha256_file(L.RAW), "git_head_at_run": sh(["git", "rev-parse", "HEAD"]).stdout.strip()}
    report["expectations_sha256"] = man
    rj = EV / "report_7b.json"
    rj.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"package": report["package"]["name"], "scan_counts": report["scan"]["counts"], "health": report["run"].get("health"),
                      "cleanup": report["cleanup"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
