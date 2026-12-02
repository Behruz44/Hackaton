"""Изоляция общего репозитория: в доказательствах W7 и исходниках mc_verify нет абсолютных путей машины."""
import re

import pytest

from .conftest import ROOT

# подстроки собраны из частей, чтобы сам тест не содержал запрещённых подстрок
_ROOTS = ["home", "tmp", "root", "Users"]
PATTERN = re.compile("|".join(re.escape("/" + r + "/") for r in _ROOTS) + r"|[A-Za-z]:\\Users\\")


def _files():
    ev = sorted((ROOT / "evidence" / "w7").glob("*.json")) + sorted((ROOT / "evidence" / "w7").glob("*.md"))
    return ev


@pytest.mark.parametrize("p", _files(), ids=lambda p: p.name)
def test_evidence_has_no_absolute_paths(p):
    text = p.read_text(encoding="utf-8")
    m = PATTERN.search(text)
    assert m is None, f"{p.name}: абсолютный путь на смещении {m.start()}: {text[m.start():m.start() + 60]!r}"


def test_mc_verify_sources_have_no_absolute_paths():
    bad = []
    for p in sorted((ROOT / "mc_verify").rglob("*.py")):
        m = PATTERN.search(p.read_text(encoding="utf-8"))
        if m:
            bad.append((p.name, m.start()))
    assert not bad, bad


def test_evidence_files_found():
    assert _files()
