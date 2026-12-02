"""Запуск валидатора автора контрактов как чёрного ящика (только подпроцесс, без импорта).

Используется только в дифференциальных испытаниях, не внутри проверок mc_verify.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE_RE = re.compile(r"^(E_[A-Z_]+)\s")


def run_validator_file(path):
    """Возвращает (код возврата, множество кодов, строки вывода)."""
    p = subprocess.run([sys.executable, "-m", "mc_contracts.validate", str(path)], cwd=str(ROOT),
                       capture_output=True, text=True, timeout=300)
    lines = [ln for ln in (p.stdout + p.stderr).splitlines() if ln.strip()]
    codes = set()
    for ln in lines:
        m = CODE_RE.match(ln)
        if m:
            codes.add(m.group(1))
    if p.returncode not in (0, 1) or (p.returncode == 1 and not codes):
        codes.add("BLACKBOX_CRASH")
    return p.returncode, codes, lines


def run_validator_doc(doc):
    fd, name = tempfile.mkstemp(suffix=".json", prefix="w7_mut_", dir="/tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
        return run_validator_file(name)
    finally:
        os.unlink(name)
