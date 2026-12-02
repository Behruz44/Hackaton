"""Измерение производительности на заглушке (настоящего ядра в этой ветке нет)."""
from __future__ import annotations

import json
import os

from mc_devsim import benchmark

from .conftest import ROOT


def test_benchmark_on_stub(devset, tmp_path):
    rep_p = tmp_path / "bench.json"
    cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        code = benchmark.main(["--inputs", str(devset / "inputs"), "--core-cmd", "python -m mc_devsim.tests.stub_refuse",
                               "--report", str(rep_p)])
    finally:
        os.chdir(cwd)
    assert code == 0
    rep = json.loads(rep_p.read_text(encoding="utf-8"))
    assert rep["outputs_written"] == rep["scenarios"] > 0 and rep["error_files"] == 0
    assert rep["scenarios_per_second"] > 0
    assert set(rep["estimated_seconds"]) == {"10000", "2000"}
    assert rep["estimated_seconds"]["10000"] == 5 * rep["estimated_seconds"]["2000"] or \
        abs(rep["estimated_seconds"]["10000"] - 5 * rep["estimated_seconds"]["2000"]) < 1e-6
