"""Время пакетного прогона ядра через командный интерфейс.

    python -m mc_devsim.benchmark --inputs <каталог> --core-cmd "python -m mc_core.batch" [--report evidence/w2/benchmark.json]

Запускает `<core-cmd> <inputs> <временный каталог выходов>`, меряет время по часам процесса (time.perf_counter),
считает выходы и файлы .error.txt. Оценка времени на 10 000 и 2 000 сценариев — линейная экстраполяция
по измеренной скорости; это оценка, а не измерение.
"""
from __future__ import annotations

import argparse
import json
import platform
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mc_contracts import calc

TARGETS = (10000, 2000)


def run(inputs: Path, core_cmd: str, timeout: float | None = None) -> dict:
    files = sorted(inputs.glob("*.json"))
    n = len(files)
    if n == 0:
        raise SystemExit("во входном каталоге нет сценариев")
    with tempfile.TemporaryDirectory(prefix="mc_bench_") as tmp:
        out = Path(tmp) / "out"
        out.mkdir()
        cmd = shlex.split(core_cmd) + [str(inputs), str(out)]
        if cmd[0] == "python":
            cmd[0] = sys.executable
        t0 = time.perf_counter()
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        seconds = time.perf_counter() - t0
        outputs = sum(1 for p in files if (out / p.name).exists())
        errors = sum(1 for p in files if (out / f"{p.stem}.error.txt").exists())
    rate = calc.compute("ratio", calc.VERSION, [n, seconds], {}) if seconds > 0 else None
    est = {str(k): (calc.compute("ratio", calc.VERSION, [k, rate], {}) if rate else None) for k in TARGETS}
    return {
        "core_cmd": core_cmd,
        "scenarios": n,
        "exit_code": proc.returncode,
        "outputs_written": outputs,
        "error_files": errors,
        "missing_outputs": n - outputs - errors,
        "wall_seconds": seconds,
        "scenarios_per_second": rate,
        "estimated_seconds": est,
        "estimate_note": "линейная экстраполяция измеренной скорости; не измерение",
        "stderr_tail": proc.stderr[-2000:].replace(str(inputs.resolve()), "<inputs>"),
        "python": platform.python_version(),
        "machine": platform.machine(),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--inputs", required=True)
    ap.add_argument("--core-cmd", required=True)
    ap.add_argument("--report", default="evidence/w2/benchmark.json")
    ap.add_argument("--timeout", type=float, default=None)
    a = ap.parse_args(argv)
    rep = run(Path(a.inputs), a.core_cmd, a.timeout)
    ip = Path(a.inputs)
    rep["inputs"] = (ip.resolve().relative_to(Path.cwd().resolve()).as_posix()
                     if ip.resolve().is_relative_to(Path.cwd().resolve()) else ip.name)
    Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report).write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"сценариев {rep['scenarios']}, {rep['wall_seconds']:.2f} с, код {rep['exit_code']}")
    return 0 if rep["exit_code"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
