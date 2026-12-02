"""Канал B (PROTOCOL.md 0.1): песочница с подменённым снимком и вызов функций продукта в отдельном процессе.

- песочница — `git archive HEAD` ветки испытаний во временный каталог (продукт видит только своё дерево);
- какие файлы открывает функция — аудит-хук `open` при вызове (наблюдение за вводом, код не читается);
- синтетический снимок — тот же CSV (mc_data/TIDY.md): меняются только значения выбранных рядов и, где задано,
  удаляются строки;
- вызовы идут в отдельном процессе `python -I` с корнем песочницы в sys.path; каждый вызов — с пределом времени;
  сбой процесса — провал всех его случаев.
"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import common

RUNNER = r'''
import json, sys, os, signal, time, traceback, importlib, math
root = os.path.realpath(sys.argv[1]); spec = json.load(open(sys.argv[2], encoding="utf-8")); out_path = sys.argv[3]
sys.path.insert(0, root); os.chdir(root)
opened = []
if spec.get("observe_opens"):
    def hook(ev, args):
        if ev == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
            p = os.fspath(args[0]); p = p.decode() if isinstance(p, bytes) else p
            ap = os.path.abspath(p)
            if ap.startswith(root + os.sep) and "__pycache__" not in ap and not ap.endswith((".py", ".pyc")):
                rel = os.path.relpath(ap, root)
                if rel not in opened: opened.append(rel)
    sys.addaudithook(hook)
class TO(Exception): pass
def alarm(s, f): raise TO()
signal.signal(signal.SIGALRM, alarm)
def clean(o):
    if isinstance(o, float) and not math.isfinite(o): return repr(o)
    if isinstance(o, dict): return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)): return [clean(v) for v in o]
    if isinstance(o, (str, int, float, bool)) or o is None: return o
    return repr(o)
res = []
for c in spec["calls"]:
    t0 = time.perf_counter(); signal.alarm(int(c.get("timeout", 120)))
    try:
        mod = importlib.import_module(c["module"]); fn = getattr(mod, c["func"])
        r = fn(*c.get("args", []), **c.get("kwargs", {}))
        res.append({"ok": True, "result": clean(r), "seconds": time.perf_counter() - t0})
    except TO:
        res.append({"ok": False, "error": "timeout", "seconds": time.perf_counter() - t0})
    except BaseException as e:
        res.append({"ok": False, "error": type(e).__name__ + ": " + str(e)[:500],
                    "trace": traceback.format_exc()[-1500:], "seconds": time.perf_counter() - t0})
    finally:
        signal.alarm(0)
json.dump({"results": res, "opened": opened}, open(out_path, "w", encoding="utf-8"), ensure_ascii=False)
'''


def make_sandbox(base: Path | None = None) -> Path:
    """Копия дерева HEAD ветки испытаний во временном каталоге."""
    d = Path(tempfile.mkdtemp(prefix="w2_sandbox_", dir=base))
    arch = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=common.ROOT, check=True,
                          capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(d)], input=arch, check=True)
    return d


def drop_sandbox(d: Path) -> None:
    shutil.rmtree(d, ignore_errors=True)


def read_csv_rows(path: Path) -> tuple[list[str], list[dict]]:
    with open(path, encoding="utf-8", newline="") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames), list(r)


def fmt_value(x: float) -> str:
    """Десятичная запись без экспоненты, 2 знака (формат TIDY: 12345 или 12345.67)."""
    s = f"{x:.2f}"
    return s


def synthetic_csv(real_csv: Path, replace: dict[str, dict[str, float | None]]) -> bytes:
    """replace: {товар: {"ГГГГ-ММ": значение | None (строку удалить)}}. Остальные строки — без изменений."""
    header, rows = read_csv_rows(real_csv)
    out = io.StringIO(newline="")
    w = csv.DictWriter(out, fieldnames=header, lineterminator="\n")
    w.writeheader()
    for r in rows:
        rep = replace.get(r["product"])
        m = r["period_start"][:7]
        if rep is not None and m in rep:
            v = rep[m]
            if v is None:
                continue
            r = dict(r, value=fmt_value(v))
        w.writerow(r)
    return out.getvalue().encode("utf-8")


def parsed_values(csv_bytes: bytes, product: str) -> dict[str, float]:
    """Значения ряда так, как их увидит читатель снимка (float от текстовой записи)."""
    r = csv.DictReader(io.StringIO(csv_bytes.decode("utf-8")))
    return {row["period_start"][:7]: float(row["value"]) for row in r if row["product"] == product}


def run_calls(sandbox: Path, calls: list[dict], observe_opens: bool = False, timeout_total: int = 1200) -> dict:
    """Вызовы в отдельном процессе. Сбой процесса — {"crash": ...}, все вызовы — провал."""
    with tempfile.TemporaryDirectory(prefix="w2_calls_") as td:
        spec_p, out_p, run_p = Path(td) / "spec.json", Path(td) / "out.json", Path(td) / "runner.py"
        spec_p.write_text(json.dumps({"calls": calls, "observe_opens": observe_opens}, ensure_ascii=False,
                                     default=str), encoding="utf-8")
        run_p.write_text(RUNNER, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        try:
            p = subprocess.run([sys.executable, "-I", str(run_p), str(sandbox), str(spec_p), str(out_p)],
                               cwd=str(sandbox), capture_output=True, text=True, timeout=timeout_total, env=env)
        except subprocess.TimeoutExpired:
            return {"crash": f"процесс вызовов превысил {timeout_total} с",
                    "results": [{"ok": False, "error": "process timeout", "seconds": None}] * len(calls)}
        if p.returncode != 0 or not out_p.exists():
            return {"crash": f"код {p.returncode}: {p.stderr[-1500:]}",
                    "results": [{"ok": False, "error": "process crash", "seconds": None}] * len(calls)}
        return json.loads(out_p.read_text(encoding="utf-8"))


def install_csv(sandbox: Path, csv_bytes: bytes) -> str:
    p = sandbox / common.SNAPSHOT_CSV
    p.write_bytes(csv_bytes)
    return common.sha256_bytes(csv_bytes)
