"""Тесты инструментов репозитория: фиксация хешем и проверка изоляции."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "scripts" / "seal.py").exists(), reason="инструменты репозитория не входят в архив контрактов")


def seal(*args):
    return subprocess.run([sys.executable, "scripts/seal.py", *args], cwd=ROOT, capture_output=True, text=True)


def test_sealed_commitment_reveals_only_matching_content(tmp_path):
    (tmp_path / "set").mkdir()
    (tmp_path / "set" / "truth.json").write_text('{"answer": "conduct_changed"}', encoding="utf-8")
    private = tmp_path / "kit.private.json"
    public = ROOT / "protocol" / "freeze" / "selftest_sealed.json"
    try:
        assert seal("commit-sealed", "selftest_sealed", "--private-out", str(private), "--base", str(tmp_path), "set").returncode == 0
        doc = json.loads(public.read_text(encoding="utf-8"))
        assert set(doc) == {"name", "sealed", "commitment", "file_count"}  # ни имён файлов, ни хешей содержимого
        assert seal("reveal", "selftest_sealed", "--private", str(private), "--base", str(tmp_path)).returncode == 0
        (tmp_path / "set" / "truth.json").write_text('{"answer": "cost_sufficient"}', encoding="utf-8")
        assert seal("reveal", "selftest_sealed", "--private", str(private), "--base", str(tmp_path)).returncode == 1
    finally:
        public.unlink(missing_ok=True)


def test_contracts_freeze_matches_working_tree():
    assert seal("verify", "contracts").returncode == 0


def test_isolation_scanner_finds_obfuscated_spellings():
    sys.path.insert(0, str(ROOT / "scripts"))
    import check_isolation as ci
    entries = json.loads(ci.DENYLIST.read_text(encoding="utf-8"))["entries"]
    term = bytes([97, 105, 45, 105, 110, 102, 114, 97])
    assert ci.find_denied(b"path/" + term.upper().replace(b"-", b"_") + b"/x", entries) == [5]
    assert ci.find_denied(b"market command contracts", entries) == []
