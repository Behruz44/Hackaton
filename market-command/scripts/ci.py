"""Непрерывная интеграция MARKET COMMAND: один запуск — одна папка с доказательствами.

    python scripts/ci.py                 # код 0 только если все шаги прошли
    python scripts/ci.py --out <каталог>  # сложить доказательства в указанный каталог

Шаги:
  fixtures_reproducible  фикстуры в репозитории побайтно совпадают с результатом генератора
  contracts_frozen       схема, валидатор и реестр расчётов совпадают с зафиксированными хешами
  tests                  тесты контрактов (pytest), отчёт junit.xml
  fixtures_validate      корректные пакеты и передачи проходят, каждый некорректный даёт ровно свой код
  handoffs_validate      каждый файл в handoffs/ проходит валидатор контрактов; документы скрининга — проверку формата интерфейса
  isolation              названия закрытых проектов, чужие импорты, абсолютные пути, секреты
  layers                 layer boundaries: mc_core and mc_mvp do not import mc_ai (scripts/check_layers.py)

Результат: evidence/ci/<время UTC>/ — summary.json, junit.xml, журналы шагов, manifest.sha256.
"""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mc_contracts import SCHEMA_VERSION, VALIDATOR_VERSION, calc  # noqa: E402
from mc_contracts.validate import validate  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
import screening_format  # noqa: E402


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def tree_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(q for q in folder.rglob("*") if q.is_file()):
        h.update(p.relative_to(folder).as_posix().encode() + b"\0" + sha256_file(p).encode() + b"\n")
    return h.hexdigest()


def run(args: list[str], log: Path) -> int:
    proc = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True)
    text = (proc.stdout + proc.stderr).replace(str(ROOT), ".")
    log.write_text(text, encoding="utf-8")
    return proc.returncode


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def main() -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 and sys.argv[1] == "--out" else ROOT / "evidence" / "ci" / stamp
    out.mkdir(parents=True, exist_ok=True)
    steps: dict[str, dict] = {}
    fix = ROOT / "fixtures"

    before = tree_hash(fix)
    code = run(["-m", "mc_contracts.build_fixtures"], out / "build_fixtures.log")
    after = tree_hash(fix)
    steps["fixtures_reproducible"] = {"ok": code == 0 and before == after, "tree_sha256": after,
                                      "detail": "совпадают" if before == after else "фикстуры в репозитории отличаются от генератора"}

    code = run(["scripts/seal.py", "verify", "contracts"], out / "contracts_frozen.log")
    steps["contracts_frozen"] = {"ok": code == 0, "root": load(ROOT / "protocol/freeze/contracts.json")["root"]}

    code = run(["-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={out / 'junit.xml'}"], out / "tests.log")
    junit = out / "junit.xml"
    if junit.exists():   # pytest пишет в отчёт абсолютные пути (например, место пропущенного теста); в доказательствах их быть не должно
        junit.write_text(junit.read_text(encoding="utf-8").replace(str(ROOT), "."), encoding="utf-8")
    tail = (out / "tests.log").read_text(encoding="utf-8").strip().splitlines()[-1]
    steps["tests"] = {"ok": code == 0, "result": tail}

    problems = []
    valid = sorted((fix / "valid").glob("*.json"))
    streams = sorted(p for p in (fix / "streams").glob("*.json") if p.name != "expected.json")
    for p in [*valid, *streams]:
        found = validate(load(p))
        if found:
            problems.append({"file": p.relative_to(ROOT).as_posix(), "issues": [str(i) for i in found]})
    expected = load(fix / "invalid" / "expected.json")
    for name, want in sorted(expected.items()):
        got = sorted({i.code for i in validate(load(fix / "invalid" / name))})
        if got != sorted(want):
            problems.append({"file": f"fixtures/invalid/{name}", "expected": want, "got": got})
    steps["fixtures_validate"] = {"ok": not problems, "valid": len(valid), "streams": len(streams),
                                  "invalid": len(expected), "problems": problems}

    handoffs, bad = sorted((ROOT / "handoffs").rglob("*.json")), []
    for p in handoffs:
        try:
            doc = load(p)
            # документы скрининга (protocol/screening/INTERFACE.md) — не записи контрактов: у них своя проверка формата
            found = ([f"E_SCREEN {i}" for i in screening_format.check(doc)] if screening_format.is_screening(doc)
                     else [str(i) for i in validate(doc)])
        except Exception as exc:  # файл не читается как JSON или не похож на контракт
            found = [f"E_SCHEMA $: {type(exc).__name__}: {exc}"]
        if found:
            bad.append({"file": p.relative_to(ROOT).as_posix(), "issues": found})
    steps["handoffs_validate"] = {"ok": not bad, "files": len(handoffs), "failed": bad}

    code = run(["scripts/check_isolation.py", "--out", str(out / "isolation.json")], out / "isolation.log")
    iso = load(out / "isolation.json")
    steps["isolation"] = {"ok": code == 0, "files_scanned": iso["files_scanned"], "findings": len(iso["findings"])}

    code = run(["scripts/check_layers.py", "--out", str(out / "layers.json")], out / "layers.log")
    missing = {"modules": 0, "violations": [], "errors": ["layers.json missing"]}
    lay = load(out / "layers.json") if (out / "layers.json").exists() else missing
    steps["layers"] = {"ok": code == 0 and not lay["violations"] and not lay["errors"], "modules": lay["modules"],
                       "violations": len(lay["violations"]), "errors": len(lay["errors"])}

    ok = all(s["ok"] for s in steps.values())
    summary = {
        "run": stamp, "ok": ok, "schema_version": SCHEMA_VERSION, "validator_version": VALIDATOR_VERSION, "calc_registry": calc.VERSION,
        "calc_functions": sorted(calc.REGISTRY),
        "python": platform.python_version(),
        "packages": {name: metadata.version(name) for name in ("jsonschema", "pytest")},
        "steps": steps,
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [f"{sha256_file(p)}  {p.name}" for p in sorted(out.iterdir()) if p.name != "manifest.sha256"]
    (out / "manifest.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")

    for name, s in steps.items():
        print(f"{'PASS' if s['ok'] else 'FAIL'}  {name}")
    where = out.relative_to(ROOT).as_posix() if out.is_relative_to(ROOT) else out.name
    print(f"{'PASS' if ok else 'FAIL'}  итог; доказательства: {where}/")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
