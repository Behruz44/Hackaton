"""Agent 04 QA: F9 self-check must detect a changed data file and a changed frozen-core file (on a COPY of the unpack).

usage: python -I -X utf8 tamper.py <market-command dir (source)> <python exe> <work dir> <out dir> [port]
"""
import json, os, re, shutil, subprocess, sys, time, urllib.request
from pathlib import Path

SRC, PY, WORK, OUT = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
PORT = int(sys.argv[5]) if len(sys.argv) > 5 else 8773
OUT.mkdir(parents=True, exist_ok=True)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results = []


def run_variant(name, mutate):
    dst = WORK / name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("journal", "__pycache__"))
    what = mutate(dst)
    log = OUT / f"tamper_{name}_server.log"
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        p = subprocess.Popen([PY, "-m", "mc_demo.serve", "--port", str(PORT), "--no-journal"], cwd=dst,
                             env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"), stdout=fh,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            up = False
            for _ in range(240):
                try:
                    up = opener.open(f"http://127.0.0.1:{PORT}/health", timeout=2).read() == b"ok"
                    break
                except Exception:
                    if p.poll() is not None:
                        break
                    time.sleep(0.5)
            pages = {}
            if up:
                for key, q in (("status", "w.fn=status"), ("inv", "w.fn=inv")):
                    body = opener.open(f"http://127.0.0.1:{PORT}/?screen=workbench&{q}", timeout=120).read().decode("utf-8")
                    (OUT / f"tamper_{name}_{key}.html").write_text(body, encoding="utf-8")
                    pages[key] = body
        finally:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
    text = log.read_text(encoding="utf-8", errors="replace")
    line = next((l for l in text.splitlines() if "самопроверка" in l), "нет строки")
    st = pages.get("status", "")
    banner = "alarmline" in pages.get("inv", "")
    ok = ("самопроверка FAIL" in line or "самопроверка не пройдена" in text) and banner
    results.append({"variant": name, "mutation": what, "server_line": line, "warning_line": next(
        (l for l in text.splitlines() if "ВНИМАНИЕ" in l), ""), "inv_banner": banner, "detected": ok})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {what} -> {line} ; banner on F4: {banner}", flush=True)
    shutil.rmtree(dst, ignore_errors=True)


def data_file(d):
    f = d / "data" / "tidy" / "siat_1329_20261125.csv"
    b = f.read_bytes()
    f.write_bytes(b.replace(b"\n", b"\r\n", 1))      # one line ending changed: what Windows text-mode writes do
    return "data/tidy/siat_1329_20261125.csv: первый LF заменён на CRLF"


def core_file(d):
    man = json.loads((d / "protocol" / "freeze" / "core_freeze_1_0.json").read_text(encoding="utf-8"))
    files = man.get("files") or {}
    rel = None
    for r in sorted(files):
        if r.startswith("mc_core/") and r.endswith(".py") and (d / r).is_file():
            rel = r
            break
    if rel is None:
        return "файл ядра не найден в манифесте: " + str(list(man)[:10])
    f = d / rel
    f.write_bytes(f.read_bytes() + b"\n# tampered by QA\n")
    return f"{rel}: добавлена строка комментария"


run_variant("data", data_file)
run_variant("core", core_file)
(OUT / "tamper_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
sys.exit(0 if all(r["detected"] for r in results) else 1)
