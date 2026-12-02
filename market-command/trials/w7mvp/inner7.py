"""W7, T-W7-7: выполняется ВНУТРИ `unshare -n`: поднимает loopback, запускает run_demo.sh пакета, ждёт /health, прогоняет страницы."""
from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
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
C5 = _sib("compare5")
C4 = _sib("compare4")


class Srv:
    def __init__(self, port):
        self.port = port

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=180) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")


def loopback_up():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    fcntl.ioctl(s, 0x8914, struct.pack("16sH14s", b"lo", 0x1 | 0x40, b""))     # SIOCSIFFLAGS: IFF_UP | IFF_RUNNING
    s.close()


def no_network():
    out = {}
    for host in ("1.1.1.1", "8.8.8.8"):
        s = socket.socket()
        s.settimeout(3)
        try:
            s.connect((host, 443))
            out[host] = "connected"
        except OSError as e:
            out[host] = type(e).__name__ + ":" + str(e.errno)
        s.close()
    return out


def main():
    pkg, t0, outp, port = Path(sys.argv[1]), float(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])
    res = {"offline": no_network()}
    loopback_up()
    log = outp.with_suffix(".stdout.txt")
    with log.open("wb") as lf:
        p = subprocess.Popen(["bash", "run_demo.sh"], cwd=str(pkg), env=dict(os.environ, PORT=str(port)), stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
        t_start_run = time.time()
        health = None
        try:
            for _ in range(600):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                        health = r.status
                        break
                except Exception:  # noqa: BLE001
                    if p.poll() is not None:
                        break
                    time.sleep(0.5)
            t_health = time.time()
            res["health"] = {"http": health, "seconds_from_unpack_start": round(t_health - t0, 2), "seconds_from_run_demo_start": round(t_health - t_start_run, 2),
                             "run_demo_exited_early": p.poll() is not None and health is None}
            if health == 200:
                res["checks"] = run_checks(Srv(port))
                if len(sys.argv) > 6:
                    mc_dir = pkg / "market-command"
                    rp = subprocess.run([str(pkg / ".venv/bin/python"), str(Path(__file__).resolve().parent / "pkgcheck7.py"), sys.argv[5], sys.argv[6]], cwd=str(mc_dir),
                                        env=dict(os.environ, PYTHONPATH=str(mc_dir), PYTHONDONTWRITEBYTECODE="1"), capture_output=True, text=True, timeout=600)
                    res["pkgcheck_rc"] = rp.returncode
                    res["pkgcheck_stderr"] = rp.stderr[-500:]
        finally:
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=15)
            except Exception:  # noqa: BLE001
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except Exception:  # noqa: BLE001
                    pass
    out_txt = log.read_text(encoding="utf-8", errors="replace")
    res["stdout_selfcheck_lines"] = [ln[:200] for ln in out_txt.splitlines() if "самопровер" in ln]
    res["stdout_has_pass"] = any("PASS" in ln for ln in res["stdout_selfcheck_lines"])
    res["stdout_lines"] = len(out_txt.splitlines())
    outp.write_text(json.dumps(res, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    log.unlink()


def run_checks(srv):
    exp = C5.load()
    exp["screens"] = [s for s in exp["screens"] if s["label"] == "S1_bread_full"]
    exp["invs"] = [i for i in exp["invs"] if i["label"] == "I1_bread_12m_end_2026-10"]
    pairs17 = json.loads((L.EVID / "expectations2/pairs17.json").read_text(encoding="utf-8"))["pairs"]
    out = {}
    b = C5.block("catalog")
    ids = C5.p1_catalog(srv, exp, b)
    out["catalog"] = b
    # обзор пар: на странице каталога
    st, html = srv.get("/view/workbench?w.fn=catalog")
    root_, _ = C4.parse_html(html)
    found = set()
    for t in root_.find("table"):
        rows = C4.cells_of(t)
        if rows and rows[0] and rows[0][0].text().strip() == "Пара":
            for tr in rows[1:]:
                code = tr[0].find("code")
                if code:
                    found.add(re.sub(r"\s+", "", code[-1].text()))
    want = {p["id"] for p in pairs17}
    out["pairs_overview"] = {"http": st, "expected_ids": sorted(want), "found": sorted(found), "n_found": len(found), "missing": sorted(want - found), "extra": sorted(found - want),
                             "pass": st == 200 and found == want and len(want) == 17}
    b = C5.block("screen")
    rec = []
    C5.p2_screens(srv, exp, ids, b, rec)
    out["f3"] = b
    out["f3_rec"] = rec
    b = C5.block("inv")
    rec = []
    C5.p3_invs(srv, exp, b, rec)
    out["f4"] = b
    out["f4_rec"] = rec
    st, html = srv.get("/view/workbench?w.fn=status")
    txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    m = re.search(r"корень манифеста\s+([0-9a-f]{64})", txt)
    root_exp = "82738d8125d3666f420e4bb21603c900112a882f6a346c35735b7250c80923da"
    out["status_page"] = {"http": st, "says_passed": "Самопроверка пройдена" in txt, "says_not_passed": "не пройдена" in txt, "freeze_root_on_page": m.group(1) if m else None,
                          "freeze_root_expected": root_exp, "pass": st == 200 and "Самопроверка пройдена" in txt and bool(m) and m.group(1) == root_exp}
    return out


if __name__ == "__main__":
    main()
