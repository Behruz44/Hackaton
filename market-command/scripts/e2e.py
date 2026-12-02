"""Сквозная проверка: каждый реальный выход ядра (handoffs/w3) собирается сборщиком W6 в пакет вместе
с выходами PROOF ENGINE (handoffs/w4) и BLINDSPOT (handoffs/w5), пакет проверяется валидатором W0 и
независимой реализацией W7.

    python scripts/e2e.py --out evidence/integration/e2e.json

Код возврата 0, если все собранные пакеты прошли обе проверки. Если в дереве нет нужных модулей или
выходов (ветка одного потока), шаг не выполняется и завершается кодом 2 с объяснением: молчаливого
успеха нет. Все данные в этих выходах синтетические; проверка ничего не говорит о точности на реальных рынках.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))   # сценарий запускается из scripts/, модули лежат в корне репозитория
NEEDED = ("mc_contracts", "mc_report", "mc_verify")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(args: list[str]) -> tuple[int, str]:
    r = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="файл отчёта JSON")
    ap.add_argument("--extra", nargs="*", default=[], help="дополнительные выходы ядра (файлы)")
    a = ap.parse_args()

    missing = [m for m in NEEDED if importlib.util.find_spec(m) is None]
    cores = sorted((ROOT / "handoffs" / "w3").glob("*.json")) + [Path(x).resolve() for x in a.extra]
    proofs = sorted((ROOT / "handoffs" / "w4").glob("*.json"))
    audits = sorted((ROOT / "handoffs" / "w5").glob("*.json"))
    if missing or not cores or not proofs or not audits:
        print(f"сквозная проверка не выполнена: нет модулей {missing} или выходов "
              f"(w3: {len(cores)}, w4: {len(proofs)}, w5: {len(audits)})")
        return 2

    rows, ok = [], True
    with tempfile.TemporaryDirectory() as tmp:
        for core in cores:
            for audit in audits:
                name = f"{core.stem}+{proofs[0].stem}+{audit.stem}"
                bundle = Path(tmp) / f"{name}.json"
                inputs = [core, proofs[0], audit]
                rc_a, out_a = run(["-m", "mc_report.assemble", *map(str, inputs), "-o", str(bundle)])
                row = {"case": name,
                       "inputs": [{"file": str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else p.name,
                                   "sha256": sha(p)} for p in inputs],
                       "assembled": rc_a == 0}
                if rc_a == 0:
                    doc = json.loads(bundle.read_text(encoding="utf-8"))
                    rc_v, out_v = run(["-m", "mc_contracts.validate", str(bundle)])
                    rc_i, out_i = run(["-m", "mc_verify.check", str(bundle)])
                    row.update({
                        "bundle_sha256": sha(bundle), "records": len(doc["records"]), "journal_entries": len(doc["journal"]),
                        "stop_condition": doc.get("stop_condition"),
                        "verdicts": sorted(f"{r['id']}={r['status']}" + (f":{r['answer']}" if r.get("answer") else "")
                                           for r in doc["records"] if r["type"] == "verdict" and not r.get("superseded_by")),
                        "validator_w0": "OK" if rc_v == 0 else out_v.splitlines()[:5],
                        "independent_w7": "OK" if rc_i == 0 else out_i.splitlines()[:5],
                    })
                    ok = ok and rc_v == 0 and rc_i == 0
                else:
                    row["assemble_error"] = out_a.splitlines()[-5:]
                    ok = False
                rows.append(row)
                print(("PASS  " if row.get("validator_w0") == "OK" and row.get("independent_w7") == "OK" else "FAIL  ") + name)

    import mc_contracts
    report = {
        "what": "сквозная сборка реальных выходов W3 + W4 + W5 сборщиком W6; проверка валидатором W0 и независимой реализацией W7",
        "data_basis": "все наблюдения синтетические; результат не является оценкой точности на реальных рынках",
        "validator_version": mc_contracts.VALIDATOR_VERSION, "schema_version": mc_contracts.SCHEMA_VERSION,
        "cases": len(rows), "passed": sum(1 for r in rows if r.get("validator_w0") == "OK" and r.get("independent_w7") == "OK"),
        "result": "PASS" if ok else "FAIL", "rows": rows,
        "not_checked": ["смысловая корректность текстов вердиктов (её проверяет W7 отдельно, evidence/w7/semantic_check_real.json)",
                        "реальные данные W1: реальной передачи нет",
                        "несколько вопросов в одном пакете"],
    }
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(("PASS" if ok else "FAIL") + f"  сквозная проверка: {report['passed']} из {report['cases']}; отчёт: {a.out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
