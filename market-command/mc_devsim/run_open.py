"""Прогон открытых наборов на ядре одной командой: генерация (при необходимости), ядро через CLI, оценка, отчёт.

    python -m mc_devsim.run_open --core-dir <каталог с mc_core> --work <временный каталог> \\
        [--large-seed 20261128 --large-n 3000] [--report-dir evidence/w2] [--tag w3_wave3]

Ядро запускается только как `python -m mc_core.batch <входы> <выходы>` с текущим каталогом и PYTHONPATH,
равными --core-dir; пакет mc_core не импортируется. Учебный набор — data/devset этого репозитория; большой набор
генерируется в --work. Пишет <report-dir>/open_<tag>.json (агрегаты, хеши, без построчного списка) и построчные
отчёты в --work.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import evaluate as ev
from .generate import generate
from .manifest import tree_hash

ROOT = Path(__file__).resolve().parent.parent


def run_core(core_dir: Path, inputs: Path, outputs: Path) -> dict:
    outputs.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONPATH=str(core_dir))
    t0 = time.perf_counter()
    proc = subprocess.run([sys.executable, "-m", "mc_core.batch", str(inputs), str(outputs)], cwd=core_dir,
                          env=env, capture_output=True, text=True)
    sec = time.perf_counter() - t0
    git = subprocess.run(["git", "-C", str(core_dir), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return {"exit_code": proc.returncode, "seconds": sec, "core_head": git or None,
            "stdout_tail": proc.stdout[-500:], "stderr_tail": proc.stderr[-1500:]}


def direction(rows):
    det = [r for r in rows if r["status"] == "resolved_within_limits"]
    ch = [r for r in det if r["answer"] == "conduct_changed"]
    un = [r for r in det if r["answer"] == "conduct_unchanged"]
    return {"determinate": len(det), "answered_changed": len(ch), "answered_unchanged": len(un),
            "changed_wrong": ev.frac(sum(r["true_answer"] != "conduct_changed" for r in ch), len(ch)),
            "unchanged_wrong": ev.frac(sum(r["true_answer"] != "conduct_unchanged" for r in un), len(un))}


def one(name, setdir: Path, work: Path, core_dir: Path) -> dict:
    out = work / f"{name}_outputs"
    core = run_core(core_dir, setdir / "inputs", out)
    rep = ev.evaluate(setdir / "inputs", setdir / "truth", out)
    (work / f"{name}_rows.json").write_text(json.dumps(rep, ensure_ascii=False) + "\n", encoding="utf-8")
    rows = rep["scenarios"]
    groups = {"overall": rows}
    for r in rows:
        groups.setdefault(f"stratum={r['stratum']}|sub={r['substratum']}", []).append(r)
    return {"set": name, "inputs_sha256": tree_hash(setdir / "inputs"), "truth_sha256": tree_hash(setdir / "truth"),
            "core_outputs_sha256": tree_hash(out), "core": core, "report": rep["report"],
            "report_strict": rep["report_strict"], "answer_direction": {k: direction(v) for k, v in sorted(groups.items())}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--core-dir", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--large-seed", type=int, default=20261128)
    ap.add_argument("--large-n", type=int, default=3000)
    ap.add_argument("--report-dir", default=str(ROOT / "evidence" / "w2"))
    ap.add_argument("--tag", default="run")
    a = ap.parse_args(argv)
    core_dir, work = Path(a.core_dir).resolve(), Path(a.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    large = work / "large_set"
    if not (large / "inputs").exists():
        generate(a.large_seed, a.large_n, large)
    res = {"tag": a.tag, "evaluator_design": "devsim-0.4.0", "large_seed": a.large_seed, "large_n": a.large_n,
           "runs": [one("devset", ROOT / "data" / "devset", work, core_dir), one("large", large, work, core_dir)]}
    dest = Path(a.report_dir) / f"open_{a.tag}.json"
    dest.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for r in res["runs"]:
        o = r["report"]["overall"]
        print(r["set"], o["counts"], "невалидных", o["invalid_output"], "код ядра", r["core"]["exit_code"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
