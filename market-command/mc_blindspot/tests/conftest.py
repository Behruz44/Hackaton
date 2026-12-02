"""Общие фикстуры тестов BLINDSPOT."""
from __future__ import annotations

import pytest

from mc_blindspot import controls


@pytest.fixture(scope="session")
def reports() -> dict:
    """Точный перебор и отрицательные контроли: считаются один раз за прогон."""
    exact = controls.exact_error_report()
    return {"exact": exact, "negative": controls.negative_controls_report(exact)}
