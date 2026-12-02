"""Ядро на всех реальных окнах «товар — прямой вход» в двух режимах; сравнение с прежним ядром.

    python -m mc_core.real_windows --observations <передача W1 siat_1329_observations.json> \
        --before-tree <распакованный коммит прежнего ядра> --out evidence/w3/real_windows_0_3_0.json [--keep-dir каталог]

Режимы:
  (а) rules           — по правилам контрактов 0.3.0: измерение издержек помечено indicator = proxy
                        (mc_model/real_pairs.json 0.2.0), его исход — сигнал, а не свидетельство (P1);
  (б) counterfactual  — только для отчёта, в продукте не используется: та же запись без поля indicator,
                        издержки считаются прямым показателем. Режим нужен, чтобы отдельно показать, что дало
                        исправление совместных исходов, без влияния правила заместителя.
Столбец «было» — прежнее ядро (дерево --before-tree целиком: его mc_core, mc_contracts, mc_model) на тех же
наблюдениях; запускается отдельным процессом, чтобы модули двух сборок не смешивались.

Каждый выход режимов (а) и (б) проверяется валидатором контрактов 0.3.0 этого дерева. Независимая реализация W7
здесь не запускается (её модуля в каталоге потока нет). Результат — применение метода к реальным ценам, не его
проверка: соответствие пар, пороги и модель записаны после первого просмотра этих рядов.
"""
from __future__ import annotations

import argparse
import collections
import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import mc_contracts
from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate
from mc_model import declared, real_case

from . import CORE_VERSION, joint
from .engine import run_case, verdict_of
from .files import dump

CREATED_AT = "2026-11-25T19:00:00Z"       # то же время создания кейсов, что у прогона W0 (scripts/real_windows.py)
COUNTERFACTUAL_NOTE = "контрфактический режим, в продукте не используется: издержки считаются прямым показателем"

_BEFORE = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from mc_model import real_case
from mc_core.engine import run_case, verdict_of
import mc_core, mc_contracts
index = real_case.index_observations(json.load(open(sys.argv[2], encoding="utf-8")))
rows = []
for pair, t1, doc in real_case.all_windows(index, real_case.load_pairs(), sys.argv[3]):
    out = run_case(doc)
    v = verdict_of(out)
    listed = (v.get("what_would_suffice") or {}).get("measurement_ids") or v.get("measurements_that_would_identify") or []
    rows.append({"case": doc["case"]["id"][len("case_"):], "status": v["status"], "stop_condition": out["stop_condition"],
                 "answer": v["answer"], "list": sorted(listed)})
print(json.dumps({"core_version": mc_core.CORE_VERSION, "validator_version": mc_contracts.VALIDATOR_VERSION,
                  "pairs_version": real_case.load_pairs()["version"], "rows": rows}, ensure_ascii=False))
'''


def sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def counterfactual(doc: dict) -> dict:
    """Копия входа, где у измерений убрано поле indicator (издержки — прямой показатель)."""
    doc = copy.deepcopy(doc)
    for r in doc["records"]:
        if r["type"] == "measurement" and "indicator" in r:
            del r["indicator"]
            r["content_hash"] = content_hash(r)
    doc["note"] += "; " + COUNTERFACTUAL_NOTE
    return doc


def reference_mismatch(out: dict) -> list[str]:
    """Сверка выхода с переборным эталоном правил 0.3.0 (mc_core/tests/reference.py); пустой список — совпадение."""
    from .tests.test_rules_030 import compare
    return compare(out)


def summarize_out(out: dict) -> dict:
    v = verdict_of(out)
    listed = (v.get("what_would_suffice") or {}).get("measurement_ids") or v.get("measurements_that_would_identify") or []
    executed = sorted(m["id"] for m in out["records"] if m["type"] == "measurement" and m["status"] == "executed")
    outcomes = {m["id"]: m["outcome"]["labels"] for m in out["records"]
                if m["type"] == "measurement" and m["status"] == "executed"}
    alive = sorted(h["id"] for h in out["records"] if h["type"] == "hypothesis" and h["state"] != "eliminated")
    return {"status": v["status"], "stop_condition": out["stop_condition"], "answer": v["answer"], "list": sorted(listed),
            "executed": executed, "outcomes": outcomes, "alive_hypotheses": len(alive)}


def key(row: dict) -> str:
    return f"{row['status']} / {row['stop_condition']}" + (f" : {row['answer']}" if row.get("answer") else "") + \
        f" / [{', '.join(row['list'])}]"


def short(row: dict) -> str:
    return f"{row['status']} / {row['stop_condition']}" + (f" : {row['answer']}" if row.get("answer") else "")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.real_windows", description=__doc__.splitlines()[0])
    ap.add_argument("--observations", required=True)
    ap.add_argument("--before-tree", required=True, help="каталог с распакованным коммитом прежнего ядра")
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep-dir", help="сохранить выходы режимов (а) и (б) в этот каталог")
    a = ap.parse_args(argv)
    obs_path = Path(a.observations)
    raw = obs_path.read_bytes()
    config = real_case.load_pairs()
    index = real_case.index_observations(json.loads(raw.decode("utf-8")))

    done = subprocess.run([sys.executable, "-I", "-c", _BEFORE, str(Path(a.before_tree).resolve()), str(obs_path.resolve()),
                           CREATED_AT], capture_output=True, text=True, cwd="/")
    if done.returncode != 0:
        print(done.stderr, file=sys.stderr)
        return 2
    before = json.loads(done.stdout)
    was = {r["case"]: r for r in before["rows"]}

    keep = Path(a.keep_dir) if a.keep_dir else None
    rows, invalid, mismatches = [], [], []
    for pair, t1, doc in real_case.all_windows(index, config, CREATED_AT):
        name = doc["case"]["id"][len("case_"):]
        row = {"case": name, "pair": pair["id"], "t1": t1, "was": {k: was[name][k] for k in
                                                                   ("status", "stop_condition", "answer", "list")}}
        for mode, src in (("rules", doc), ("counterfactual", counterfactual(doc))):
            out = run_case(src)
            issues = validate(out)
            mismatch = reference_mismatch(out)
            if mismatch:
                mismatches.append((name, mode, mismatch))
            text = dump(out).encode("utf-8")
            row[mode] = dict(summarize_out(out), validator_issues=len(issues), output_sha256=sha(text))
            if issues:
                invalid.append((name, mode, [str(i) for i in issues[:3]]))
            if keep:
                (keep / mode).mkdir(parents=True, exist_ok=True)
                (keep / mode / f"{name}.json").write_bytes(text)
        rows.append(row)

    def dist(mode: str, full: bool = False) -> list:
        c = collections.Counter((key if full else short)(r[mode]) for r in rows)
        return [{"outcome": k, "windows": n} for k, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))]

    unattainable_before = [r for r in rows if r["was"]["stop_condition"] == "non_identifiable"]
    trans = collections.Counter((short(r["was"]), key(r["rules"]), key(r["counterfactual"])) for r in unattainable_before)
    resolved_a = [r["case"] for r in rows if r["rules"]["status"] == "resolved_within_limits"]
    report = {
        "what": "ядро mc_core на всех полных годовых окнах пар «товар — прямой вход» (наблюдения W1, набор 1329) в двух "
                "режимах и прежнее ядро на тех же окнах",
        "reading": "применение метода к реальным ценам, не его проверка: соответствие пар, пороги и модель записаны после "
                   "первого просмотра этих рядов. Вердикты — в рамках объявленной модели и допущений; причин изменения цен "
                   "и поведения продавцов они не устанавливают. Определённого вывода о поведении продавцов в режиме (а) нет",
        "command": "python -m mc_core.real_windows --observations <siat_1329_observations.json> --before-tree <git archive "
                   "ed5ac06> --out evidence/w3/real_windows_0_3_0.json",
        "observations_sha256": sha(raw), "pairs_version": config["version"], "model_version": declared.VERSION,
        "core_version": CORE_VERSION, "validator_version": mc_contracts.VALIDATOR_VERSION,
        "joint_table_sha256": joint.table_sha256(), "created_at_of_cases": CREATED_AT,
        "before": {"core_version": before["core_version"], "validator_version": before["validator_version"],
                   "pairs_version": before["pairs_version"], "tree": "git archive ed5ac06 (HEAD ветки w3/core)"},
        "modes": {
            "rules": "режим (а): по правилам 0.3.0, msr_upstream_cost с indicator = proxy (P1)",
            "counterfactual": "режим (б): " + COUNTERFACTUAL_NOTE,
        },
        "windows": len(rows),
        "outputs_failing_validator_0_3_0": len(invalid), "validator_failures": invalid,
        "independent_checker_w7": "не запускался: модуля mc_verify в каталоге потока нет",
        "reference_check": {"what": "каждый выход обоих режимов сверен с переборным эталоном правил 0.3.0 "
                                    "(mc_core/tests/reference.py): статус, условие, ответ, неисключённые гипотезы, список = M*",
                            "outputs": 2 * len(rows), "mismatches": len(mismatches), "examples": mismatches[:5]},
        "resolved_in_rules_mode": resolved_a,
        "distribution": {
            "was": [{"outcome": k, "windows": n} for k, n in collections.Counter(
                short(r["was"]) + f" / [{', '.join(r['was']['list'])}]" for r in rows).most_common()],
            "rules": dist("rules", True), "counterfactual": dist("counterfactual", True),
        },
        "previously_unattainable": {
            "windows": len(unattainable_before),
            "transitions": [{"was": w, "rules": ra, "counterfactual": rb, "windows": n}
                            for (w, ra, rb), n in sorted(trans.items(), key=lambda kv: -kv[1])],
            "truly_unattainable_rules": sum(r["rules"]["stop_condition"] == "non_identifiable" for r in unattainable_before),
            "truly_unattainable_counterfactual": sum(r["counterfactual"]["stop_condition"] == "non_identifiable"
                                                     for r in unattainable_before),
        },
        "truly_unattainable_all_windows": {
            "rules": sum(r["rules"]["stop_condition"] == "non_identifiable" for r in rows),
            "counterfactual": sum(r["counterfactual"]["stop_condition"] == "non_identifiable" for r in rows),
        },
        "rows": rows,
    }
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for mode in ("rules", "counterfactual"):
        print(mode)
        for item in dist(mode):
            print(f"  {item['windows']:4d}  {item['outcome']}")
    print("было «недостижим»:", len(unattainable_before), "→", report["previously_unattainable"]["transitions"])
    print(f"выходов не прошли валидатор: {len(invalid)}; resolved в режиме (а): {len(resolved_a)}; {sha(out.read_bytes())}")
    print(f"расхождений с переборным эталоном: {len(mismatches)} из {2 * len(rows)}")
    return 0 if not invalid and not resolved_a and not mismatches else 1


if __name__ == "__main__":
    sys.exit(main())
