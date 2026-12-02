"""Общие данные тестов mc_devsim: малый учебный набор во временном каталоге (один на сессию)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from mc_devsim.generate import generate

ROOT = Path(__file__).resolve().parents[2]
TEST_SEED = 777
TEST_N = 320


@pytest.fixture(scope="session")
def devset(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("devset")
    generate(TEST_SEED, TEST_N, out)
    return out


def run_stub(module: str, inputs: Path, outputs: Path, *extra: str) -> None:
    proc = subprocess.run([sys.executable, "-m", module, str(inputs), str(outputs), *extra],
                          cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
