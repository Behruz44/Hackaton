"""Оценка скрининга переноса издержек на мирах W2 одной командой.

    python -m mc_devsim.screening.evaluate --worlds <каталог миров> --report <файл>
        [--method-cmd "python -m mc_screen.run" --method-dir <каталог W9> --config <файл конфигурации метода>]

Без --method-cmd оцениваются только простые правила W2 (B1, B2). С --method-cmd для каждого семейства
запускается CLI метода: `<method-cmd> --input <файл> --config <config> -o <выход>` с текущим каталогом и
PYTHONPATH = --method-dir; код метода не импортируется. Метрики — mc_devsim/screening/DESIGN.md.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mc_contracts import calc

from . import baselines

ALPHA = 0.05


def frac(x: int, n: int) -> dict:
    if n == 0:
        return {"numerator": x, "denominator": 0, "value": None, "upper_95": None}
    return {"numerator": x, "denominator": n, "value": x / n,
            "upper_95": calc.compute("clopper_pearson_upper", calc.VERSION, [x, n], {"alpha": ALPHA})}


def run_method(cmd: str, method_dir: Path, config: Path | None, inp: Path, out: Path) -> tuple[dict | None, str | None, float]:
    args = shlex.split(cmd)
    if args[0] == "python":
        args[0] = sys.executable
    args += ["--input", str(inp)] + (["--config", str(config)] if config else []) + ["-o", str(out)]
    env = dict(os.environ, PYTHONPATH=str(method_dir))
    t0 = time.perf_counter()
    try:
        p = subprocess.run(args, cwd=method_dir, env=env, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return None, "timeout", time.perf_counter() - t0
    sec = time.perf_counter() - t0
    if p.returncode != 0 or not out.exists():
        return None, f"код {p.returncode}: {p.stderr[-300:]}", sec
    try:
        return json.loads(out.read_text(encoding="utf-8")), None, sec
    except ValueError as exc:
        return None, f"выход не читается: {exc}", sec


REQUIRED = ("pair_id", "status", "n_months_used", "n_input_up", "n_input_down", "cpt_up", "cpt_down", "asymmetry",
            "p_value", "p_adjusted")


def method_statuses(doc: dict, pair_ids: list) -> tuple[dict, list]:
    problems = []
    if doc.get("schema") != "mc_screen.signal/0.1":
        problems.append("schema")
    if doc.get("not_a_legal_finding") is not True:
        problems.append("not_a_legal_finding")
    sig = {s.get("pair_id"): s for s in doc.get("signals", []) if isinstance(s, dict)}
    out = {}
    for pid in pair_ids:
        s = sig.get(pid)
        if s is None or any(k not in s for k in REQUIRED) or s["status"] not in ("signal", "no_signal", "insufficient_data"):
            problems.append(f"{pid}: нет обязательных полей")
            out[pid] = "malformed"
            continue
        if s["status"] == "insufficient_data" and any(s[k] is not None for k in ("cpt_up", "cpt_down", "asymmetry", "p_value", "p_adjusted")):
            problems.append(f"{pid}: insufficient_data с числами")
        out[pid] = s["status"]
    return out, problems


def summarize(rows: list[dict]) -> dict:
    """rows: по паре {kind, null, family, status, effect}."""
    by_kind: dict = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    res = {}
    for kind, rs in sorted(by_kind.items()):
        fams: dict = {}
        for r in rs:
            fams.setdefault(r["family"], []).append(r)
        n = len(rs)
        sig = sum(r["status"] == "signal" for r in rs)
        ins = sum(r["status"] == "insufficient_data" for r in rs)
        bad = sum(r["status"] in ("malformed", "failure") for r in rs)
        decided = n - ins - bad
        entry = {"null": rs[0]["null"], "pairs": n, "families": len(fams),
                 "insufficient_data": frac(ins, n), "failures_or_malformed": bad}
        if rs[0]["null"]:
            entry["false_signal_per_pair"] = frac(sig, n)
            entry["false_signal_per_pair_with_data"] = frac(sig, decided)
            entry["false_signal_per_family"] = frac(sum(any(r["status"] == "signal" for r in f) for f in fams.values()), len(fams))
        else:
            entry["detection_per_pair"] = frac(sig, n)
            entry["detection_per_pair_with_data"] = frac(sig, decided)
            entry["effect_cpt_up_minus_down_mean"] = sum(r["effect"] for r in rs) / n
        res[kind] = entry
    nulls = [r for r in rows if r["null"]]
    nfam: dict = {}
    for r in nulls:
        nfam.setdefault(r["family"], []).append(r)
    res["all_null"] = {"pairs": len(nulls), "families": len(nfam),
                       "false_signal_per_pair": frac(sum(r["status"] == "signal" for r in nulls), len(nulls)),
                       "false_signal_per_family": frac(sum(any(r["status"] == "signal" for r in f) for f in nfam.values()), len(nfam)),
                       "insufficient_data": frac(sum(r["status"] == "insufficient_data" for r in nulls), len(nulls))}
    return res


def evaluate(worlds: Path, method_cmd: str | None = None, method_dir: Path | None = None, config: Path | None = None) -> dict:
    files = sorted((worlds / "inputs").glob("*.json"))
    rows = {"B1": [], "B2": [], "method": []}
    times = {"B1": 0.0, "B2": 0.0, "method": 0.0}
    problems, failures = [], 0
    tmpdir = tempfile.TemporaryDirectory(prefix="w2_screen_")
    tmp = Path(tmpdir.name)
    for f in files:
        doc = json.loads(f.read_text(encoding="utf-8"))
        truth = json.loads((worlds / "truth" / f.name).read_text(encoding="utf-8"))
        pids = [p["pair_id"] for p in doc["pairs"]]
        meta = {pid: {"kind": truth["kind"], "null": truth["null"], "family": truth["family_id"],
                      "effect": truth["pairs"][pid]["effect_within_K3"]} for pid in pids}
        t0 = time.perf_counter()
        b1 = baselines.b1_family(doc["pairs"])
        times["B1"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        b2 = baselines.b2_family(doc["pairs"])
        times["B2"] += time.perf_counter() - t0
        for pid in pids:
            rows["B1"].append({**meta[pid], "status": b1[pid]["status"]})
            rows["B2"].append({**meta[pid], "status": b2[pid]["status"]})
        if method_cmd:
            out, err, sec = run_method(method_cmd, method_dir, config, f, tmp / f.name)
            times["method"] += sec
            if out is None:
                failures += 1
                problems.append({"family": truth["family_id"], "error": err})
                st = {pid: "failure" for pid in pids}
            else:
                st, pr = method_statuses(out, pids)
                if pr:
                    problems.append({"family": truth["family_id"], "problems": pr})
            for pid in pids:
                rows["method"].append({**meta[pid], "status": st[pid]})
    tmpdir.cleanup()
    res = {"worlds_dir_files": len(files), "baseline_config": baselines.CONFIG,
           "B1": summarize(rows["B1"]), "B2": summarize(rows["B2"]),
           "seconds": {k: v for k, v in times.items() if v or k != "method"}}
    if method_cmd:
        res["method"] = summarize(rows["method"])
        res["method_cmd"] = method_cmd
        res["method_failures_families"] = failures
        res["method_output_problems"] = problems[:50]
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--worlds", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--method-cmd")
    ap.add_argument("--method-dir")
    ap.add_argument("--config")
    a = ap.parse_args(argv)
    res = evaluate(Path(a.worlds), a.method_cmd, Path(a.method_dir).resolve() if a.method_dir else None,
                   Path(a.config).resolve() if a.config else None)
    Path(a.report).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for k in ("B1", "B2", "method"):
        if k in res:
            print(k, "ложные на пару", res[k]["all_null"]["false_signal_per_pair"]["numerator"], "/",
                  res[k]["all_null"]["false_signal_per_pair"]["denominator"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
