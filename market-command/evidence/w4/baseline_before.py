"""Замер «до»: движок волны 2 (коммит 21612c3) на тех же входах, что и движок волны 3.

Не часть продукта. Запуск (git только читается):

    mkdir -p /tmp/w4_head && git archive 21612c3 mc_proof | tar -x -C /tmp/w4_head
    python -m mc_proof.defects_run --dump-cases /tmp/w4cases/main
    python -m mc_proof.defects_wave3_run --dump-cases /tmp/w4cases/wave3
    PYTHONPATH=/tmp/w4_head:. python evidence/w4/baseline_before.py /tmp/w4cases evidence/w4/baseline_before.json

Старый движок берётся из /tmp/w4_head (PYTHONPATH идёт первым), контракты — 0.3.0 из рабочего каталога.
Самопроверка выхода старым движком отключена; выход отдельно проверяется валидатором 0.3.0, и записывается,
сколько поддерживающих вердиктов старого движка валидатор отклонил бы кодом E_SCOPE.
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import mc_proof
from mc_contracts.validate import validate
from mc_proof.engine import verify_document

SUPPORTED = "supported_within_limits"


def variant_of(doc: dict) -> str:
    note = doc.get("note", "")
    return note.split("вариант ", 1)[1].split(" ")[0].rstrip(",") if "вариант " in note else "без варианта"


def main(cases_dir: str, out_path: str) -> int:
    root = Path(cases_dir)
    rows = []
    for suite in ("main", "wave3"):
        for path in sorted((root / suite).glob("*.in.json")):
            data = path.read_bytes()
            doc = json.loads(data)
            out, report = verify_document(doc, self_check=False)
            status = next(i["status"] for i in report if i["action"] == "verified")
            codes = sorted({i.code for i in validate(out)})
            rows.append({"suite": suite, "case": path.name[:-len(".in.json")], "clean": doc.get("note", "").startswith("неповреждённое"),
                         "variant": variant_of(doc), "status": status, "codes": codes,
                         "input_sha256": hashlib.sha256(data).hexdigest()})
    summary = {}
    for suite in ("main", "wave3"):
        mine = [r for r in rows if r["suite"] == suite]
        clean = [r for r in mine if r["clean"]]
        defect = [r for r in mine if not r["clean"]]
        summary[suite] = {
            "clean_cases": len(clean), "clean_false_refusals": sum(r["status"] != SUPPORTED for r in clean),
            "clean_by_variant": {v: dict(Counter(r["status"] for r in clean if r["variant"] == v))
                                 for v in sorted({r["variant"] for r in clean})},
            "defect_cases": len(defect), "defects_supported": sum(r["status"] == SUPPORTED for r in defect),
            "defects_supported_by_variant": dict(sorted(Counter(r["variant"] for r in defect if r["status"] == SUPPORTED).items())),
            "supported_rejected_by_validator_0_3_0_E_SCOPE": sum(r["status"] == SUPPORTED and "E_SCOPE" in r["codes"] for r in mine),
        }
    digest = hashlib.sha256("".join(f"{r['suite']}/{r['case']}\t{r['input_sha256']}\t{r['status']}\n" for r in rows).encode()).hexdigest()
    result = {"what": "замер «до»: движок волны 2 на входах наборов волны 3 (синтетика)",
              "engine": {"module_file": str(Path(mc_proof.__file__).parent), "version": mc_proof.VERSION, "commit": "21612c3"},
              "command": "PYTHONPATH=/tmp/w4_head:. python evidence/w4/baseline_before.py /tmp/w4cases evidence/w4/baseline_before.json",
              "cases": len(rows), "rows_digest_sha256": digest, "summary": summary}
    Path(out_path).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
