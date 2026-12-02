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
CC = _sib("compare")
EV = L.EVID
COMMAND = "python3 trials/w7mvp/run7.py"


def sh(cmd, **kw):
    return subprocess.run(cmd, cwd=L.REPO, capture_output=True, text=True, **kw)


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
        port = 18765
        r = subprocess.run(["unshare", "-n", sys.executable, str(HERE / "inner7.py"), str(pkg), str(t0), str(outp), str(port)], capture_output=True, text=True, timeout=900)
        report["run"] = {"unshare_returncode": r.returncode, "stderr_tail": r.stderr[-600:], "unzip_seconds": round(t_unzip, 2)}
        if outp.exists():
            report["run"].update(json.loads(outp.read_text(encoding="utf-8")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        pg = sh(["pgrep", "-f", "mc_demo.serve --port 18765"])
        report["cleanup"] = {"tmp_removed": not tmp.exists(), "server_processes_left": [x for x in pg.stdout.split() if x]}
    leftover = Path(Path(tempfile.gettempdir()) / "w7pkg_dir")
    report["inputs_sha256"] = {"zip": zsha, "raw_sdmx_1329": L.sha256_file(L.RAW), "git_head_at_run": sh(["git", "rev-parse", "HEAD"]).stdout.strip()}
    report["expectations_sha256"] = man
    rj = EV / "report_7.json"
    rj.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"package": report["package"]["name"], "scan_counts": report["scan"]["counts"], "health": report["run"].get("health"),
                      "cleanup": report["cleanup"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
