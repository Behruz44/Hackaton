import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "fixtures"


def load(rel):
    return json.loads((FIX / rel).read_text(encoding="utf-8"))


@pytest.fixture
def root():
    return ROOT
