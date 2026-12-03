"""Agent 04 QA: F9 self-check must detect a changed data file and a changed frozen-core file (on a COPY of the unpack).

usage: python -I -X utf8 tamper.py <market-command dir (source)> <python exe> <work dir> <out dir> [port]
"""
# ruff: noqa: INP001 - a standalone script run by path, not part of a package
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

SRC, PY, WORK, OUT = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
PORT_ARG = 5
PORT = int(sys.argv[PORT_ARG]) if len(sys.argv) > PORT_ARG else 8773
OUT.mkdir(parents=True, exist_ok=True)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results: list[dict[str, Any]] = []


def _serve_pages(dst: Path, log: Path) -> dict[str, str]:
    """Start the server on the copy, fetch the status and investigation pages, stop the server."""
    pages: dict[str, str] = {}
    with log.open("w", encoding="utf-8", errors="replace") as fh:
        p = subprocess.Popen([PY, "-m", "mc_demo.serve", "--port", str(PORT), "--no-journal"], cwd=dst,  # noqa: S603
                             env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"), stdout=fh,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            up = False
            for _ in range(240):
                try:
                    up = opener.open(f"http://127.0.0.1:{PORT}/health", timeout=2).read() == b"ok"
                    break
                except OSError:
                    if p.poll() is not None:
                        break
                    time.sleep(0.5)
            if up:
                for key, q in (("status", "w.fn=status"), ("inv", "w.fn=inv")):
                    url = f"http://127.0.0.1:{PORT}/?screen=workbench&{q}"
                    body = opener.open(url, timeout=120).read().decode("utf-8")
                    (OUT / f"tamper_{dst.name}_{key}.html").write_text(body, encoding="utf-8")
                    pages[key] = body
        finally:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, check=False)  # noqa: S603, S607
    return pages


def run_variant(name: str, mutate: Callable[[Path], str]) -> None:
    """Copy the unpack, apply one mutation, start the server and record whether the self-check caught it."""
    dst = WORK / name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("journal", "__pycache__"))
    what = mutate(dst)
    log = OUT / f"tamper_{name}_server.log"
    pages = _serve_pages(dst, log)
    text = log.read_text(encoding="utf-8", errors="replace")
    line = next((s for s in text.splitlines() if "самопроверка" in s), "нет строки")
    banner = "alarmline" in pages.get("inv", "")
    ok = ("самопроверка FAIL" in line or "самопроверка не пройдена" in text) and banner
    results.append({"variant": name, "mutation": what, "server_line": line, "warning_line": next(
        (s for s in text.splitlines() if "ВНИМАНИЕ" in s), ""), "inv_banner": banner, "detected": ok})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {what} -> {line} ; banner on F4: {banner}", flush=True)  # noqa: T201
    shutil.rmtree(dst, ignore_errors=True)


def data_file(d: Path) -> str:
    """Change one line ending of the snapshot data file."""
    f = d / "data" / "tidy" / "siat_1329_20261125.csv"
    b = f.read_bytes()
    f.write_bytes(b.replace(b"\n", b"\r\n", 1))      # one line ending changed: what Windows text-mode writes do
    return "data/tidy/siat_1329_20261125.csv: первый LF заменён на CRLF"


def core_file(d: Path) -> str:
    """Append a comment line to the first frozen-core file of the manifest."""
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
