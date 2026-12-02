"""Пересоздаёт выходные файлы потока W6 из фикстур. Результат детерминирован: меток времени нет.

    python -m mc_report.deliver            # записать файлы
    python -m mc_report.deliver --check    # ничего не писать, код 1, если файлы в репозитории устарели

Создаёт:
    handoffs/w6/bundle.json                 сборка из fixtures/streams/w6.in.json, условие остановки data_unavailable
    evidence/w6/report_fixture/             отчёт по этому пакету
    evidence/w6/reports_valid/<имя>/        отчёты по всем пакетам fixtures/valid/
    evidence/w6/trace_report.json           проверка прослеживаемости: чисел в отчётах, чисел без источника

Если в evidence/w6/real_inputs/ лежат реальные передачи потоков W3, W4, W5 (их кладёт координатор), дополнительно:
    handoffs/w6/bundle_real.json            сквозной пакет из реальных передач, условие остановки — из передачи W3
    evidence/w6/report_real/                отчёт по нему
    evidence/w6/real_assembly.json          что вошло, результат валидатора и проверки прослеживаемости,
                                            наблюдения о совместимости потоков; при отказе сборки — точная причина
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from mc_contracts.validate import validate

from .assemble import AssemblyError, assemble, dumps
from .doc import CODE_OK
from .report import ReportError, build_report
from .trace_check import check

ROOT = Path(__file__).resolve().parent.parent
SOURCE = "fixtures/streams/w6.in.json"
STOP = "data_unavailable"
BUNDLE = "handoffs/w6/bundle.json"
TRACE_REPORT = "evidence/w6/trace_report.json"
REAL_INPUTS = ("evidence/w6/real_inputs/w3_base.json", "evidence/w6/real_inputs/w4_price_rise.json",
               "evidence/w6/real_inputs/w5_detector_insufficient.json")
REAL_BUNDLE = "handoffs/w6/bundle_real.json"
REAL_REPORT = "evidence/w6/report_real"
REAL_RESULT = "evidence/w6/real_assembly.json"
RULE_LABEL = re.compile(r"\[[A-Z]{2,4}-\d+\]")  # обозначение правила потока внутри текста, например [DQ-1]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def produce() -> dict[str, str]:
    """Возвращает {путь относительно корня: содержимое} для всех выходных файлов."""
    files: dict[str, str] = {}
    bundle, _ = assemble([str(ROOT / SOURCE)], STOP)
    files[BUNDLE] = dumps(bundle)

    jobs = [("evidence/w6/report_fixture", BUNDLE, bundle)]
    for path in sorted((ROOT / "fixtures" / "valid").glob("*.json")):
        jobs.append((f"evidence/w6/reports_valid/{path.stem}", f"fixtures/valid/{path.name}",
                     json.loads(path.read_text(encoding="utf-8"))))

    rows = []
    for folder, source, doc in jobs:
        made = build_report(doc)
        for name, text in made.items():
            files[f"{folder}/{name}"] = text
        trace = json.loads(made["trace.json"])
        result = check(made["report.md"], doc, trace, made["report.html"])
        rows.append({
            "report": folder, "bundle": source, "ok": result["ok"],
            "numbers": result["numbers"], "numbers_with_source": result["numbers_with_source"],
            "numbers_without_source": result["numbers_without_source"],
            "value_mismatches": result["value_mismatches"], "excluded": result["excluded"],
            "hidden_text_numbers": trace["counts"]["hidden_text_numbers"],
            "trace_json_consistent": result["trace_json"]["consistent"],
            "html_consistent_with_markdown": result["html"]["consistent_with_markdown"],
            "problems": result["problems"],
            "sha256": {name: sha256(text) for name, text in sorted(made.items())},
        })
    summary = {
        "what": "Проверка прослеживаемости чисел отчётов W6: каждое число сопоставлено с записью calculation или "
                "observation пакета и совпадает с её значением с учётом показанного округления",
        "command": "python -m mc_report.deliver; python -m mc_report.trace_check <каталог отчёта> <пакет>",
        "rules": "mc_report/TRACE.md",
        "reports": rows,
        "totals": {
            "reports": len(rows),
            "numbers": sum(r["numbers"] for r in rows),
            "numbers_with_source": sum(r["numbers_with_source"] for r in rows),
            "numbers_without_source": sum(r["numbers_without_source"] for r in rows),
            "value_mismatches": sum(r["value_mismatches"] for r in rows),
            "hidden_text_numbers": sum(r["hidden_text_numbers"] for r in rows),
        },
        "bundle_sha256": {BUNDLE: sha256(files[BUNDLE])},
    }
    files[TRACE_REPORT] = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    files.update(produce_real())
    return files


# ---------- сквозной пакет из реальных передач ----------

def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _referenced(records: list[dict]) -> set[str]:
    """Идентификаторы, на которые ссылается хотя бы одна запись."""
    out: set[str] = set()
    for r in records:
        for key in ("inputs", "items", "evidence_ids", "calculation_ids", "hypothesis_ids", "result_observation_ids",
                    "measurements_that_would_identify"):
            out.update(r.get(key) or [])
        for key in ("calculation_id", "supersedes"):
            if r.get(key):
                out.add(r[key])
        if r.get("eliminated_by"):
            out.update(r["eliminated_by"]["observation_ids"])
        if r.get("outcome"):
            out.add(r["outcome"]["calculation_id"])
        if r.get("what_would_suffice"):
            out.update(r["what_would_suffice"]["measurement_ids"])
            if r["what_would_suffice"]["required_n_calculation_id"]:
                out.add(r["what_would_suffice"]["required_n_calculation_id"])
    return out


def produce_real() -> dict[str, str]:
    """Собирает пакет из реальных передач и описывает результат. Без входных файлов ничего не делает."""
    if not all((ROOT / rel).is_file() for rel in REAL_INPUTS):
        return {}
    files: dict[str, str] = {}
    docs = [(rel, (ROOT / rel).read_bytes()) for rel in REAL_INPUTS]
    parsed = [(rel, json.loads(raw.decode("utf-8"))) for rel, raw in docs]
    holder: dict[str, list[str]] = {}
    for rel, doc in parsed:
        for r in doc["records"]:
            holder.setdefault(r["id"], []).append(rel)
    by_id = {rel: {r["id"]: r for r in doc["records"]} for rel, doc in parsed}
    shared = []
    for rid, rels in sorted(holder.items()):
        if len(rels) > 1:
            versions = [by_id[rel][rid] for rel in rels]
            fields = sorted({k for a in versions for b in versions for k in set(a) | set(b) if a.get(k) != b.get(k)})
            shared.append({"id": rid, "inputs": rels, "identical": not fields, "differing_fields": fields})

    result: dict = {
        "what": "Сквозной пакет из реальных передач потоков W3, W4, W5 (вторая итерация W6)",
        "command": "python -m mc_report.assemble " + " ".join(REAL_INPUTS) + f" -o {REAL_BUNDLE}",
        "stop_condition_source": "передача W3 (параметр --stop-condition не задавался)",
        "inputs": [{
            "file": rel, "sha256": hashlib.sha256(raw).hexdigest(), "stream": doc["stream"],
            "direction": doc.get("direction"), "has_case": "case" in doc, "stop_condition": doc.get("stop_condition"),
            "records": len(doc["records"]),
            "records_by_type": dict(sorted(Counter(r["type"] for r in doc["records"]).items())),
            "validator_issues": [str(i) for i in validate(doc)],
            "note": doc.get("note"),
        } for (rel, raw), (_, doc) in zip(docs, parsed)],
        "records_in_several_inputs": shared,
        "conflicts": [x for x in shared if not x["identical"]],
    }
    try:
        bundle, notes = assemble([str(ROOT / rel) for rel in REAL_INPUTS])
    except AssemblyError as exc:
        result.update({"assembled": False, "reason": [x.replace(str(ROOT) + "/", "") for x in exc.problems],
                       "explanation": "пакет не записан; расходящиеся записи и поля — в поле conflicts"})
        return {REAL_RESULT: json.dumps(result, ensure_ascii=False, indent=2) + "\n"}

    text = dumps(bundle)
    files[REAL_BUNDLE] = text
    records, journal = bundle["records"], bundle["journal"]
    result.update({
        "assembled": True,
        "bundle": {"file": REAL_BUNDLE, "sha256": sha256(text), "records": len(records),
                   "records_by_type": dict(sorted(Counter(r["type"] for r in records).items())),
                   "journal_entries": len(journal),
                   "journal_actions": dict(sorted(Counter(j["action"] for j in journal).items())),
                   "stop_condition": next((j["stop_condition"] for j in journal if j["action"] == "stopped"), None),
                   "assembler_notes": notes},
        "validator": {"command": f"python -m mc_contracts.validate {REAL_BUNDLE}",
                      "issues": [str(i) for i in validate(bundle)]},
    })
    result["validator"]["result"] = "OK, код 0" if not result["validator"]["issues"] else "нарушения, код 1"

    try:
        made = build_report(bundle)
    except ReportError as exc:
        result["report"] = {"built": False, "reason": exc.problems}
        return {**files, REAL_RESULT: json.dumps(result, ensure_ascii=False, indent=2) + "\n"}
    for name, body in made.items():
        files[f"{REAL_REPORT}/{name}"] = body
    trace = json.loads(made["trace.json"])
    checked = check(made["report.md"], bundle, trace, made["report.html"])
    result["report"] = {"built": True, "folder": REAL_REPORT,
                        "command": f"python -m mc_report.report {REAL_BUNDLE} -o {REAL_REPORT}",
                        "sha256": {name: sha256(body) for name, body in sorted(made.items())}}
    result["trace_check"] = {
        "command": f"python -m mc_report.trace_check {REAL_REPORT} {REAL_BUNDLE}",
        "result": "PASS" if checked["ok"] else "FAIL",
        "numbers": checked["numbers"], "numbers_with_source": checked["numbers_with_source"],
        "numbers_without_source": checked["numbers_without_source"], "value_mismatches": checked["value_mismatches"],
        "excluded": checked["excluded"], "trace_json_consistent": checked["trace_json"]["consistent"],
        "html_consistent_with_markdown": checked["html"]["consistent_with_markdown"], "problems": checked["problems"],
    }

    # наблюдения о совместимости потоков: только то, что вычисляется из файлов
    origin = {rid: rels for rid, rels in holder.items()}
    hidden: dict[str, Counter] = {}
    for h in trace["hidden_text_numbers"]:
        source = ", ".join(origin.get(h["record"], ["журнал, написанный сборщиком W6"]))
        hidden.setdefault(source, Counter())[f"{h['record']}: {h['field']}"] += h["occurrences"]
    used = _referenced(records)
    result["compatibility"] = {
        "price_index_in_bundle": any(r["type"] == "calculation" and r["function"]["name"] == "jevons_index" for r in records),
        "observations_not_referenced_by_any_record": sorted(
            r["id"] for r in records if r["type"] == "observation" and r["id"] not in used),
        "claims_without_verdict": sorted(
            r["id"] for r in records if r["type"] == "claim"
            and not any(v["type"] == "verdict" and v["subject"]["id"] == r["id"] for v in records)),
        "handoff_notes_not_carried_into_bundle": {doc["stream"]: doc.get("note") for _, doc in parsed if doc.get("note")},
        "references_to_files_outside_bundle": [
            {"record": r["id"], "precondition": p["name"], "evidence_ref": p["evidence_ref"]}
            for r in records if r["type"] == "verdict" for p in r["error_control"]["preconditions"] if p["evidence_ref"]],
        "rule_labels_inside_texts": {
            rel: sum(len(RULE_LABEL.findall(s)) for r in doc["records"] for s in _strings(r)) for rel, doc in parsed},
        "selection_rule_is_not_a_short_identifier": [
            {"measurement": r["id"], "rule_length": len(r["selection_basis"]["rule"])}
            for r in records if r["type"] == "measurement" and r["selection_basis"]
            and not CODE_OK.fullmatch(r["selection_basis"]["rule"])],
        "text_numbers_hidden_in_report": {
            "total": trace["counts"]["hidden_text_numbers"],
            "by_input": {src: {"total": sum(c.values()), "by_field": dict(sorted(c.items()))}
                         for src, c in sorted(hidden.items())}},
    }
    result["not_verified"] = [
        "Передачи взяты как есть из evidence/w6/real_inputs/; что они совпадают с файлами в ветках потоков W3, W4, W5, не проверялось: сверяйте sha256 из поля inputs.",
        "Файлы, на которые ссылаются предпосылки вердикта BLINDSPOT (evidence_ref), сборщик не открывает и их хеш не сверяет; есть ли такой файл в рабочем дереве, запись не сообщает: она не должна зависеть от окружения.",
        "Примечания передач (поле note) в пакет не попадают: в формате пакета для них нет места.",
        "Содержательная согласованность потоков между собой (один ли набор исходных данных, одна ли версия сценария) проверена только совпадением общих записей по content_hash.",
        "Независимой проверки пакета не было; мутации пакета и вторая реализация правил — задача W7.",
        "Времена записей журнала о гипотезах и выборе измерения — соглашение сборщика (запрос на изменение CR-1).",
        "Отрисовка report.html для этого пакета просмотрена автором один раз в headless Chrome без сети; автоматической проверки отрисовки нет.",
    ]
    files[REAL_RESULT] = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    return files


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    files = produce()
    if argv == ["--check"]:
        stale = [rel for rel, text in sorted(files.items())
                 if not (ROOT / rel).is_file() or (ROOT / rel).read_bytes() != text.encode("utf-8")]
        for rel in stale:
            print(f"устарел или отсутствует: {rel}")
        print(f"{'FAIL' if stale else 'PASS'}  файлов {len(files)}, расхождений {len(stale)}")
        return 1 if stale else 0
    if argv:
        print(__doc__)
        return 2
    for rel, text in files.items():
        target = ROOT / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    totals = json.loads(files[TRACE_REPORT])["totals"]
    print(f"OK  файлов {len(files)}; отчётов {totals['reports']}, чисел {totals['numbers']}, "
          f"без источника {totals['numbers_without_source']}, несовпадений {totals['value_mismatches']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
