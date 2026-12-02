"""Самопроверка сборки: подложить нарушение и убедиться, что сборка его ловит.

    python scripts/ci_selftest.py     -> evidence/w0/ci_selftest.json, код 0 если пойманы все нарушения

Каждое нарушение подкладывается во временный файл или временную правку и убирается после прогона.
Сборка, которая не умеет падать, ничего не доказывает.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_ci() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        proc = subprocess.run([sys.executable, "scripts/ci.py", "--out", tmp], cwd=ROOT, capture_output=True, text=True)
        steps = json.loads((Path(tmp) / "summary.json").read_text(encoding="utf-8"))["steps"]
    return {"exit_code": proc.returncode, "failed_steps": sorted(k for k, v in steps.items() if not v["ok"])}


def planted_handoff():
    target = ROOT / "handoffs" / "w3" / "selftest_bad.json"
    shutil.copy(ROOT / "fixtures" / "invalid" / "E_VERDICT_RULE__resolved_while_hypotheses_disagree.json", target)
    return lambda: target.unlink()


def planted_contract_drift():
    target = ROOT / "mc_contracts" / "calc.py"
    original = target.read_bytes()
    target.write_bytes(original + b"\n# drift\n")
    return lambda: target.write_bytes(original)


def planted_denied_term():
    target = ROOT / "handoffs" / "w1" / "selftest_note.txt"
    term = bytes([97, 105, 45, 105, 110, 102, 114, 97])  # запрещённая строка собирается из кодов, в исходнике её нет
    target.write_bytes(b"copied from " + term + b" repo\n")
    return lambda: target.unlink()


def planted_foreign_import():
    target = ROOT / "scripts" / "selftest_foreign.py"
    target.write_text("import requests\n", encoding="utf-8")
    return lambda: target.unlink()


def planted_fixture_edit():
    target = ROOT / "fixtures" / "valid" / "bundle_valid.json"
    original = target.read_bytes()
    target.write_bytes(original.replace(b'"value": 25000', b'"value": 25001', 1))
    return lambda: target.write_bytes(original)


CASES = [
    ("чистый репозиторий", None, []),
    ("некорректная передача потока в handoffs/", planted_handoff, ["handoffs_validate"]),
    ("изменение контрактов без повторной фиксации", planted_contract_drift, ["contracts_frozen"]),
    ("название закрытого проекта в файле", planted_denied_term, ["isolation"]),
    ("необъявленная зависимость", planted_foreign_import, ["isolation"]),
    ("ручная правка фикстуры", planted_fixture_edit, ["fixtures_reproducible"]),
]


def main() -> int:
    results = []
    for title, plant, expected in CASES:
        undo = plant() if plant else (lambda: None)
        try:
            got = run_ci()
        finally:
            undo()
        subprocess.run([sys.executable, "-m", "mc_contracts.build_fixtures"], cwd=ROOT, capture_output=True)
        ok = got["failed_steps"] == expected and (got["exit_code"] == 0) == (not expected)
        results.append({"case": title, "expected_failed_steps": expected, **got, "caught": ok})
        print(f"{'OK  ' if ok else 'MISS'} {title}: упали шаги {got['failed_steps']}, код {got['exit_code']}")
    out = ROOT / "evidence" / "w0" / "ci_selftest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"all_caught": all(r["caught"] for r in results), "cases": results},
                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if all(r["caught"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
