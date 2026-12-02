"""Прогон набора подложенных дефектов через PROOF ENGINE и отчёт.

    python -m mc_proof.defects_run [--out evidence/w4/defects_report.json]
                                   [--records evidence/w4/defects_records.json] [--dump-cases <каталог>]

Отчёт: по каждому классу — число случаев, число получивших supported_within_limits (пропущенные дефекты)
и односторонняя верхняя граница Клоппера–Пирсона уровня 0,95; по неповреждённым — число получивших
supported_within_limits. Границу считает функция реестра clopper_pearson_upper; счётчики и расчёты
оформлены записями observation и calculation в отдельной передаче (--records), которую проверяет
валидатор контрактов: он же пересчитывает каждую границу.

Отчёт не содержит времени запуска: повторный прогон обязан дать побайтно те же файлы.
Код возврата: 0 — отчёт записан и все входы и выходы прошли валидатор; 1 — иначе.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.hashing import canonical, content_hash, sha256_hex
from mc_contracts.validate import validate

from . import ENGINE, VERSION
from . import defects
from .engine import EngineError, InputError, verify_document

ALPHA = 0.05
CONFIDENCE_LEVEL = 0.95                      # 1 - ALPHA; записано числом, чтобы отчёт не считал ничего вне реестра
SUPPORTED = "supported_within_limits"
SUITE_DAY = "2026-11-19"                     # дата набора (совпадает с зерном), не время запуска
SUITE_AT = f"{SUITE_DAY}T00:00:00Z"
REPORT_PATH = "evidence/w4/defects_report.json"
RECORDS_PATH = "evidence/w4/defects_records.json"
STUCK = ("fail", "not_assessed")


def run_case(case: defects.Case) -> dict:
    """Прогон одного случая: статус, оси, пригодность входа и выхода."""
    row = {"case_id": case.case_id, "class": case.defect_class, "variant": case.variant, "structural": case.structural,
           "attempt": case.attempt, "input_sha256": sha256_hex(canonical(case.doc)),
           "status": None, "axes": {}, "verdict": None, "input_valid": True, "output_valid": False,
           "output_sha256": None, "error": None}
    try:
        out, report = verify_document(case.doc, self_check=False)
    except InputError as exc:
        row.update(input_valid=False, error=f"InputError: {exc}")
        return row
    except EngineError as exc:
        row["error"] = f"EngineError: {exc}"
        return row
    row["output_valid"] = not validate(out)
    row["output_sha256"] = sha256_hex(canonical(out))
    verified = [item for item in report if item["action"] == "verified"]
    if len(verified) != 1:
        row["error"] = f"ожидался один проверенный вердикт, получено {len(verified)}"
        return row
    row["status"] = verified[0]["status"]
    row["verdict"] = next(r for r in out["records"] if r["type"] == "verdict")
    row["axes"] = {axis: value["result"] for axis, value in row["verdict"]["axes"].items()}
    return row


def run_suite(cases: list[defects.Case] | None = None) -> list[dict]:
    """По строке на случай. Поле verdict (запись вердикта целиком) в отчёт не попадает: оно нужно тестам."""
    return [run_case(c) for c in (defects.generate() if cases is None else cases)]


def _digest(rows: list[dict]) -> str:
    lines = "".join(f"{r['case_id']}\t{r['input_sha256']}\t{r['output_sha256']}\t{r['status']}\n" for r in rows)
    return sha256_hex(lines.encode("utf-8"))


def _tally(rows: list[dict]) -> dict:
    stuck = Counter(axis for r in rows if r["status"] != SUPPORTED for axis, result in r["axes"].items() if result in STUCK)
    return {"cases": len(rows),
            "supported_within_limits": sum(r["status"] == SUPPORTED for r in rows),
            "statuses": dict(sorted(Counter(str(r["status"]) for r in rows).items())),
            "axes_blocking_support": dict(sorted(stuck.items()))}


def _seal(record: dict) -> dict:
    body = {k: v for k, v in record.items() if k != "content_hash"}
    body["content_hash"] = content_hash(body)
    return body


def _count_obs(slug: str, what: str, variable: str, value: int, digest: str, locator: str) -> dict:
    return _seal({
        "type": "observation", "id": f"obs_w4_defects_{slug}_{what}", "variable": variable,
        "entity": {"product": "набор подложенных дефектов PROOF ENGINE (синтетика)", "region": "не применимо"},
        "value": value, "category": None, "unit": "случаев",
        "observed_period": {"start": SUITE_DAY, "end": SUITE_DAY},
        "source": {"name": "mc_proof.defects_run", "ref": REPORT_PATH, "license": None},
        "published_at": None, "retrieved_at": SUITE_AT, "available_at": SUITE_AT,
        "availability_basis": "retrieved_at", "declared_lag_days": None,
        "revision": 0, "supersedes": None, "method": "synthetic_generator",
        "raw_ref": {"sha256": "sha256:" + digest, "locator": locator},
        "uncertainty": None, "epistemic_status": "observed", "synthetic": True,
    })


def _bound(slug: str, events: int, n: int, events_variable: str, digest: str, locator: str) -> tuple[list[dict], dict]:
    """Записи счётчиков и расчёт верхней границы доли events / n функцией реестра."""
    x = _count_obs(slug, "events", events_variable, events, digest, locator)
    total = _count_obs(slug, "cases", "suite_cases", n, digest, locator)
    value = calc.compute("clopper_pearson_upper", calc.VERSION, [events, n], {"alpha": ALPHA})
    calculation = _seal({
        "type": "calculation", "id": f"calc_w4_defects_{slug}_upper",
        "function": {"name": "clopper_pearson_upper", "version": calc.VERSION},
        "inputs": [x["id"], total["id"]], "params": {"alpha": ALPHA}, "as_of": SUITE_AT,
        "output": {"value": value, "unit": "доля"},
    })
    return [x, total, calculation], calculation


def build_report(rows: list[dict], per_class: int = defects.CASES_PER_CLASS) -> tuple[dict, dict]:
    """Возвращает (отчёт, передача с записями счётчиков и расчётов границ)."""
    records, classes = [], {}
    for name, (slug, title, _builder, variants) in defects.CLASSES.items():
        mine = [r for r in rows if r["class"] == name]
        tally, digest = _tally(mine), _digest(mine)
        recs, calculation = _bound(slug, tally["supported_within_limits"], tally["cases"], "defects_supported_within_limits",
                                   digest, f"{REPORT_PATH}#/classes/{name}")
        records += recs
        per_variant = {}
        for v in variants:
            vt = _tally([r for r in mine if r["variant"] == v.name])
            per_variant[v.name] = {**vt, "structural_under_contract_0_2_0": v.structural,
                                   "claimed_number_matches_planted_data": v.number_matches, "planted": v.planted}
        missed_structural = sum(v["supported_within_limits"] for v in per_variant.values() if v["structural_under_contract_0_2_0"])
        missed_text_only = tally["supported_within_limits"] - missed_structural
        classes[name] = {
            "title": title, **tally,
            "missed_defects": tally["supported_within_limits"],
            "upper_bound_95": calculation["output"]["value"],
            "upper_bound_calculation_id": calculation["id"],
            "missed_in_structural_variants": missed_structural,
            "missed_in_text_only_variants": missed_text_only,
            "rebuilt_cases": sum(1 for r in mine if r["attempt"]),
            "cases_digest_sha256": digest,
            "variants": per_variant,
        }
    clean = [r for r in rows if r["class"] == defects.CLEAN]
    tally, digest = _tally(clean), _digest(clean)
    refused = tally["cases"] - tally["supported_within_limits"]
    recs, calculation = _bound("clean", refused, tally["cases"], "clean_claims_not_supported", digest, f"{REPORT_PATH}#/clean")
    records += recs
    clean_variants = {v: _tally([r for r in clean if r["variant"] == v]) for v in sorted(set(defects.CLEAN_VARIANTS))}
    handoff = {"schema_version": SCHEMA_VERSION, "stream": "w4", "direction": "out",
               "note": "счётчики прогона набора подложенных дефектов и расчёты верхних границ (синтетика)",
               "records": records}
    report = {
        "task": "W4, волна 3: основной набор подложенных дефектов PROOF ENGINE (с областью утверждения formal.scope, контракт 0.3.0)",
        "status": "подготовка; пороги protocol/passfail_draft.json не утверждены, независимое измерение выполняет W7",
        "command": "python -m mc_proof.defects_run",
        "engine": {"name": ENGINE, "version": VERSION, "rules": "mc_proof/axes.md"},
        "generator": {"module": "mc_proof.defects", "seed": defects.SEED, "cases_per_class": per_class,
                      "data": "синтетика, synthetic=true"},
        "confidence_level": CONFIDENCE_LEVEL,
        "bound": "односторонняя верхняя граница Клоппера–Пирсона, функция реестра clopper_pearson_upper, alpha = 0.05",
        "records_file": RECORDS_PATH,
        "validator": {
            "inputs_checked": len(rows), "inputs_invalid": sum(not r["input_valid"] for r in rows),
            "outputs_checked": len(rows), "outputs_invalid": sum(not r["output_valid"] for r in rows),
            "engine_errors": sum(r["error"] is not None for r in rows),
            "records_file_issues": [str(i) for i in validate(handoff)],
        },
        "classes": classes,
        "clean": {**tally, "not_supported": refused,
                  "not_supported_upper_bound_95": calculation["output"]["value"],
                  "not_supported_upper_bound_calculation_id": calculation["id"],
                  "cases_digest_sha256": digest, "variants": clean_variants,
                  "scope": "контрольный набор: метрики pct_change и difference, два смежных периода одного ряда, в наборе "
                           "только наблюдения этого ряда; верные утверждения с лишними рядами и годом к году — "
                           "в наборе «охват» волны 3 (evidence/w4/defects_wave3_report.json)"},
        "reading_guide": [
            "missed_defects — число дефектных утверждений, получивших supported_within_limits",
            "structural_under_contract_0_2_0 — история: виден ли дефект в структурных полях контракта 0.2.0, без области "
            "утверждения; варианты с пометкой false в волнах 1–2 были пропущены целиком (evidence/w4/defects_report_wave2.json)",
            "в контракте 0.3.0 у каждого утверждения есть formal.scope, построенная генератором из текста утверждения; "
            "движок сверяет её с наблюдениями (правила CM-1..CM-7), валидатор 0.3.0 — правилом C1",
            "в наборах с лишними рядами (three_periods_in_pool, both_regions_in_pool) движок берёт наблюдения заявленного ряда; "
            "подложенное число с ними расходится, поэтому вердикт — refuted с formula_correctness = fail",
            "доля пропусков по классу зависит от состава вариантов; варианты идут равными долями, числа по каждому варианту приведены отдельно",
            "refuted и non_identifiable пропуском не считаются; non_identifiable означает отказ от определённого вердикта с названной причиной",
        ],
    }
    return report, handoff


def dump(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mc_proof.defects_run", description="Прогон набора подложенных дефектов")
    parser.add_argument("--out", default=REPORT_PATH)
    parser.add_argument("--records", default=RECORDS_PATH)
    parser.add_argument("--dump-cases", dest="dump_cases", default=None, help="каталог для входных передач всех случаев")
    parser.add_argument("--per-class", dest="per_class", type=int, default=defects.CASES_PER_CLASS,
                        help="случаев на класс; отчёт для доказательств строится только со значением по умолчанию")
    args = parser.parse_args(argv)

    cases = defects.generate(per_class=args.per_class)
    if args.dump_cases:
        folder = Path(args.dump_cases)
        folder.mkdir(parents=True, exist_ok=True)
        for case in cases:
            (folder / f"{case.case_id}.in.json").write_text(dump(case.doc), encoding="utf-8")
    rows = run_suite(cases)
    report, handoff = build_report(rows, args.per_class)
    for target, doc in ((args.out, report), (args.records, handoff)):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_text(dump(doc), encoding="utf-8")

    for name, entry in report["classes"].items():
        print(f"{name}: случаев {entry['cases']}, пропущено {entry['missed_defects']}, верхняя граница {entry['upper_bound_95']:.4f}")
    print(f"clean: случаев {report['clean']['cases']}, supported_within_limits {report['clean']['supported_within_limits']}")
    check = report["validator"]
    for row in rows:
        if row["error"]:
            print(f"{row['case_id']}: {row['error']}", file=sys.stderr)
    ok = not (check["inputs_invalid"] or check["outputs_invalid"] or check["engine_errors"] or check["records_file_issues"])
    print(f"валидатор: входов с нарушениями {check['inputs_invalid']}, выходов с нарушениями {check['outputs_invalid']}, "
          f"сбоев движка {check['engine_errors']}; записано: {args.out}, {args.records}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
