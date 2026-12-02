"""Прогон набора «охват» волны 3 (mc_proof.defects_wave3) через PROOF ENGINE и отчёт.

    python -m mc_proof.defects_wave3_run [--out evidence/w4/defects_wave3_report.json]
                                         [--records evidence/w4/defects_wave3_records.json] [--dump-cases <каталог>]

Отчёт: по каждому варианту и по каждому классу — число случаев, число получивших supported_within_limits
(пропущенные дефекты) и односторонняя верхняя граница Клоппера–Пирсона уровня 0,95; по верным утверждениям —
число ложных отказов (не получили supported_within_limits) и та же граница. Границы считает функция реестра
clopper_pearson_upper; счётчики и расчёты оформлены записями в передаче --records, валидатор пересчитывает
каждую границу. Выход движка по каждому случаю проверяется валидатором 0.3.0, в том числе правилом C1 (E_SCOPE).

Отчёт не содержит времени запуска: повторный прогон обязан дать побайтно те же файлы.
Код возврата: 0 — отчёт записан и все входы и выходы прошли валидатор; 1 — иначе.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from mc_contracts import SCHEMA_VERSION, calc
from mc_contracts.validate import validate

from . import ENGINE, VERSION
from . import defects, defects_wave3
from .defects_run import ALPHA, CONFIDENCE_LEVEL, _digest, _seal, _tally, dump, run_suite

SUITE_DAY = "2026-11-26"                     # дата набора, не время запуска
SUITE_AT = f"{SUITE_DAY}T00:00:00Z"
REPORT_PATH = "evidence/w4/defects_wave3_report.json"
RECORDS_PATH = "evidence/w4/defects_wave3_records.json"


def _count_obs(slug: str, what: str, variable: str, value: int, digest: str, locator: str) -> dict:
    return _seal({
        "type": "observation", "id": f"obs_w4_wave3_{slug}_{what}", "variable": variable,
        "entity": {"product": "набор «охват» волны 3, PROOF ENGINE (синтетика)", "region": "не применимо"},
        "value": value, "category": None, "unit": "случаев",
        "observed_period": {"start": SUITE_DAY, "end": SUITE_DAY},
        "source": {"name": "mc_proof.defects_wave3_run", "ref": REPORT_PATH, "license": None},
        "published_at": None, "retrieved_at": SUITE_AT, "available_at": SUITE_AT,
        "availability_basis": "retrieved_at", "declared_lag_days": None,
        "revision": 0, "supersedes": None, "method": "synthetic_generator",
        "raw_ref": {"sha256": "sha256:" + digest, "locator": locator},
        "uncertainty": None, "epistemic_status": "observed", "synthetic": True,
    })


def _bound(slug: str, events: int, n: int, events_variable: str, digest: str, locator: str) -> tuple[list[dict], dict]:
    x = _count_obs(slug, "events", events_variable, events, digest, locator)
    total = _count_obs(slug, "cases", "suite_cases", n, digest, locator)
    value = calc.compute("clopper_pearson_upper", calc.VERSION, [events, n], {"alpha": ALPHA})
    calculation = _seal({
        "type": "calculation", "id": f"calc_w4_wave3_{slug}_upper",
        "function": {"name": "clopper_pearson_upper", "version": calc.VERSION},
        "inputs": [x["id"], total["id"]], "params": {"alpha": ALPHA}, "as_of": SUITE_AT,
        "output": {"value": value, "unit": "доля"},
    })
    return [x, total, calculation], calculation


def _entry(rows: list[dict], slug: str, locator: str, records: list[dict]) -> dict:
    tally, digest = _tally(rows), _digest(rows)
    recs, calculation = _bound(slug, tally["supported_within_limits"], tally["cases"], "defects_supported_within_limits",
                               digest, f"{REPORT_PATH}#/{locator}")
    records += recs
    coverage_fail = sum(r["axes"].get("coverage_match") == "fail" for r in rows)
    return {**tally, "missed_defects": tally["supported_within_limits"], "upper_bound_95": calculation["output"]["value"],
            "upper_bound_calculation_id": calculation["id"], "coverage_match_fail": coverage_fail,
            "rebuilt_cases": sum(1 for r in rows if r["attempt"]), "cases_digest_sha256": digest}


def build_report(rows: list[dict], per_variant: int = defects_wave3.CASES_PER_VARIANT) -> tuple[dict, dict]:
    """Возвращает (отчёт, передача с записями счётчиков и расчётов границ)."""
    records, variants, classes = [], {}, {}
    for name, (slug, defect_class, _builder, old, planted) in defects_wave3.VARIANTS.items():
        mine = [r for r in rows if r["variant"] == name and r["class"] == defect_class]
        variants[name] = {"class": defect_class, "known_when_rules_were_written": old, "planted": planted,
                          **_entry(mine, slug, f"variants/{name}", records)}
    for defect_class, title in defects_wave3.CLASS_TITLES.items():
        mine = [r for r in rows if r["class"] == defect_class]
        names = [n for n, spec in defects_wave3.VARIANTS.items() if spec[1] == defect_class]
        classes[defect_class] = {"title": title, "variants": names,
                                 **_entry(mine, f"class_{defect_class}", f"classes/{defect_class}", records)}
    clean = [r for r in rows if r["class"] == defects.CLEAN]
    tally, digest = _tally(clean), _digest(clean)
    refused = tally["cases"] - tally["supported_within_limits"]
    recs, calculation = _bound("clean", refused, tally["cases"], "clean_claims_not_supported", digest, f"{REPORT_PATH}#/clean")
    records += recs
    handoff = {"schema_version": SCHEMA_VERSION, "stream": "w4", "direction": "out",
               "note": "счётчики прогона набора «охват» волны 3 и расчёты верхних границ (синтетика)",
               "records": records}
    report = {
        "task": "W4, волна 3: набор «охват» — три ранее пропущенных варианта и новые варианты тех же классов",
        "status": "подготовка; пороги protocol/passfail_draft.json не утверждены, независимое измерение выполняет W7",
        "command": "python -m mc_proof.defects_wave3_run",
        "engine": {"name": ENGINE, "version": VERSION, "rules": "mc_proof/axes.md",
                   "rules_frozen_before_new_variants": "evidence/w4/wave3_freeze.json"},
        "generator": {"module": "mc_proof.defects_wave3", "seed": defects.SEED, "cases_per_variant": per_variant,
                      "data": "синтетика, synthetic=true",
                      "scope_source": "formal.scope строится из того, что сказано в тексте утверждения, а не из подложенных наблюдений"},
        "confidence_level": CONFIDENCE_LEVEL,
        "bound": "односторонняя верхняя граница Клоппера–Пирсона, функция реестра clopper_pearson_upper, alpha = 0.05",
        "records_file": RECORDS_PATH,
        "validator": {
            "version": "0.3.0 (включая правило C1, код E_SCOPE)",
            "inputs_checked": len(rows), "inputs_invalid": sum(not r["input_valid"] for r in rows),
            "outputs_checked": len(rows), "outputs_invalid": sum(not r["output_valid"] for r in rows),
            "engine_errors": sum(r["error"] is not None for r in rows),
            "records_file_issues": [str(i) for i in validate(handoff)],
        },
        "variants": variants,
        "classes": classes,
        "clean": {**tally, "false_refusals": refused,
                  "false_refusals_upper_bound_95": calculation["output"]["value"],
                  "false_refusals_upper_bound_calculation_id": calculation["id"], "cases_digest_sha256": digest,
                  "variants": {v: _tally([r for r in clean if r["variant"] == v]) for v in defects_wave3.CLEAN_VARIANTS}},
        "reading_guide": [
            "missed_defects — число дефектных утверждений, получивших supported_within_limits",
            "known_when_rules_were_written = false: варианта не было, когда правила охвата писались и фиксировались хешами; "
            "автор правил и вариантов один, поэтому проверка не слепая",
            "coverage_match_fail — у скольких случаев ось охвата получила fail (несовпадение области и данных названо явно)",
            "refuted и non_identifiable пропуском не считаются",
            "false_refusals — верные утверждения, не получившие supported_within_limits; варианты подобраны так, что "
            "отличить их от дефектных можно только по области (год к году, лишние ряды в наборе)",
            "данные синтетические: числа говорят о поведении правил на генераторе, не о реальном рынке",
        ],
    }
    return report, handoff


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mc_proof.defects_wave3_run", description="Прогон набора «охват» волны 3")
    parser.add_argument("--out", default=REPORT_PATH)
    parser.add_argument("--records", default=RECORDS_PATH)
    parser.add_argument("--dump-cases", dest="dump_cases", default=None, help="каталог для входных передач всех случаев")
    parser.add_argument("--per-variant", dest="per_variant", type=int, default=defects_wave3.CASES_PER_VARIANT,
                        help="случаев на вариант; отчёт для доказательств строится только со значением по умолчанию")
    args = parser.parse_args(argv)

    cases = defects_wave3.generate(per_variant=args.per_variant)
    if args.dump_cases:
        folder = Path(args.dump_cases)
        folder.mkdir(parents=True, exist_ok=True)
        for case in cases:
            (folder / f"{case.case_id}.in.json").write_text(dump(case.doc), encoding="utf-8")
    rows = run_suite(cases)
    report, handoff = build_report(rows, args.per_variant)
    for target, doc in ((args.out, report), (args.records, handoff)):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_text(dump(doc), encoding="utf-8")

    for name, entry in report["variants"].items():
        print(f"{name}: случаев {entry['cases']}, пропущено {entry['missed_defects']}, верхняя граница {entry['upper_bound_95']:.4f}")
    clean = report["clean"]
    print(f"верные: случаев {clean['cases']}, ложных отказов {clean['false_refusals']}, "
          f"верхняя граница {clean['false_refusals_upper_bound_95']:.4f}")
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
