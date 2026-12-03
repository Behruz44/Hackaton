"""Common fixture of the mc_ai tests: no test may start an external process (the claude CLI).

Tests that simulate the CLI replace subprocess.run with their own fake after this fixture, so the fake wins. The
live isolation test (test_live_isolation.py) is the only exception and runs only with MC_AI_LIVE=1.
"""
from __future__ import annotations

import os
from typing import NoReturn

import pytest

from mc_ai import extractor as ext


@pytest.fixture(autouse=True)
def _no_external_process(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.environ.get("MC_AI_LIVE") == "1":
        return

    def forbidden(*_a: object, **_k: object) -> NoReturn:
        msg = "an external process was started in an mc_ai test (only MC_AI_LIVE=1 allows the real CLI)"
        raise AssertionError(msg)

    monkeypatch.setattr(ext.subprocess, "run", forbidden)
