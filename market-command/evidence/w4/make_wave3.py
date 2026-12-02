"""Собирает evidence/w4/wave3.json из отчётов и файлов поставки. Запуск из корня рабочего каталога:

    python evidence/w4/make_wave3.py

Все числа берутся из файлов отчётов, хеши — из файлов на диске. Текстовые разделы записаны здесь.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
W4 = ROOT / "evidence" / "w4"

FILES = [
    "handoffs/w4/price_rise.json", "handoffs/w4/real_claims_1329.json",
    "evidence/w4/defects_report.json", "evidence/w4/defects_records.json",
    "evidence/w4/defects_wave3_report.json", "evidence/w4/defects_wave3_records.json",
    "evidence/w4/defects_report_wave2.json", "evidence/w4/baseline_before.json", "evidence/w4/baseline_before.py",
    "evidence/w4/real_claims.md", "evidence/w4/mutation_check.json", "evidence/w4/wave3_freeze.json",
    "evidence/w4/deferred.md", "evidence/w4/questions.md", "evidence/w4/make_wave3.py",
    "mc_proof/__init__.py", "mc_proof/axes.md", "mc_proof/axes.py", "mc_proof/scope.py", "mc_proof/engine.py",
    "mc_proof/run.py", "mc_proof/defects.py", "mc_proof/defects_run.py", "mc_proof/defects_wave3.py",
    "mc_proof/defects_wave3_run.py", "mc_proof/real_claims.py",
]


def load(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def main() -> int:
    main_r, wave3_r = load("evidence/w4/defects_report.json"), load("evidence/w4/defects_wave3_report.json")
    old_r, before = load("evidence/w4/defects_report_wave2.json"), load("evidence/w4/baseline_before.json")
    mutation = load("evidence/w4/mutation_check.json")
    real = load("handoffs/w4/real_claims_1329.json")
    rows = [{"suite": "main", "name": n, "cases": e["cases"], "missed": e["missed_defects"], "upper_bound_95": e["upper_bound_95"]}
            for n, e in main_r["classes"].items()]
    rows += [{"suite": "wave3", "name": n, "cases": e["cases"], "missed": e["missed_defects"], "upper_bound_95": e["upper_bound_95"]}
             for n, e in wave3_r["variants"].items()]
    three = {}
    for variant, cls in (("text_names_other_base", "wrong_base_period"), ("all_obs_other_region", "wrong_region"),
                         ("adjacent_weeks_presented_as_months", "cherry_picked_window")):
        v_old = old_r["classes"][cls]["variants"][variant]
        v_main = main_r["classes"][cls]["variants"][variant]
        v_new = wave3_r["variants"][variant]
        three[variant] = {"wave2_main_suite": {"cases": v_old["cases"], "missed": v_old["supported_within_limits"]},
                          "wave3_main_suite": {"cases": v_main["cases"], "missed": v_main["supported_within_limits"]},
                          "wave3_coverage_suite": {"cases": v_new["cases"], "missed": v_new["missed_defects"],
                                                   "upper_bound_95": v_new["upper_bound_95"]}}
    verdicts = [r for r in real["records"] if r["type"] == "verdict"]
    statuses: dict[str, int] = {}
    for v in verdicts:
        statuses[v["status"]] = statuses.get(v["status"], 0) + 1
    doc = {
        "task": "W4, волна 3: PROOF ENGINE — область утверждения formal.scope, три класса пропусков, реальные утверждения 1329",
        "status": "подготовка, не конкурсное решение; git только читался, коммиты делает W0",
        "inherited": {
            "from_previous_executor": [
                "mc_proof/scope.py (новый), правки mc_proof/axes.py, engine.py, axes.md, defects.py (область строится из текста), run.py (--trusted-observations)",
                "mc_proof/defects_wave3.py (5 новых вариантов и 4 вида верных утверждений), mc_proof/tests/c1_check.py",
                "правки тестов test_axes.py, test_engine.py, test_cli.py, test_properties.py, helpers.py; handoffs/w4/price_rise.json в 0.3.0",
                "evidence/w4/wave3_freeze.json (хеши axes.py, scope.py, engine.py до новых вариантов), defects_report_wave2.json (копия отчёта волны 2)",
                "синхронизация sync.sh с контрактами 0.3.0 (каталоги W0 совпадают с пакетом контрактов 0.3.0, который копирует sync.sh, — проверено diff -rq)",
            ],
            "read_and_checked_myself": [
                "scope.py, engine.py, defects_wave3.py, c1_check.py — прочитаны полностью",
                "diff axes.py и defects.py — прочитан полностью; axes.md — прочитан полностью",
                "diff test_properties.py, helpers.py, test_cli.py — прочитаны полностью; diff test_axes.py и test_engine.py — прочитаны имена тестов и все удалённые проверки",
                "хеши wave3_freeze.json совпадают с файлами (тест test_rules_are_the_ones_frozen_before_the_new_variants)",
                "price_rise.json совпадает с выходом движка на fixtures/streams/w4.in.json побайтно",
            ],
            "accepted_as_is": [
                "тела новых тестов в test_axes.py и test_engine.py построчно не перечитывались (проходят; удалённые проверки сопоставлены с новыми)",
                "время фиксации в wave3_freeze.json (12:13Z) — со слов прежнего исполнителя; хеши проверены, порядок «правила раньше вариантов» не проверяем",
            ],
        },
        "what_works": [
            "у каждого утверждения генераторов и реальных утверждений есть formal.scope, построенная из текста, а не из данных",
            "движок берёт входы расчёта только из области; несовпадение даёт coverage_match = fail и non_identifiable с объяснением «Заявлено / Данные набора в области / Не хватает»",
            "три класса пропусков ловятся: 0 пропусков в основном наборе и в наборе «охват»; xfail в пакете нет",
            "сравнение год к году и выбор нужного ряда из большого набора наблюдений (раньше — отказ)",
            "12 демонстрационных утверждений на реальных данных набора 1329 с проверкой наблюдений по content_hash передачи W1 (SA-3)",
        ],
        "commands": {
            "tests": "python -m pytest mc_proof -q",
            "ci": "python scripts/ci.py --out <временный каталог>",
            "validator": "python -m mc_contracts.validate handoffs/w4/<файл>.json",
            "main_suite": "python -m mc_proof.defects_run",
            "coverage_suite": "python -m mc_proof.defects_wave3_run",
            "baseline_before": before["command"],
            "real_claims": "python -m mc_proof.real_claims <передача W1 siat_1329_observations.json>",
            "mutation": mutation["command"],
            "xfail": "grep -rn xfail mc_proof",
        },
        "defects": {"rows": rows, "three_classes": three,
                    "bound": "односторонняя верхняя граница Клоппера–Пирсона 95%, функция реестра clopper_pearson_upper"},
        "false_refusals_on_correct_claims": {
            "main_clean_200": {"before_wave2_engine": before["summary"]["main"]["clean_false_refusals"],
                               "after": main_r["clean"]["cases"] - main_r["clean"]["supported_within_limits"]},
            "coverage_clean_200": {"before_wave2_engine": before["summary"]["wave3"]["clean_false_refusals"],
                                   "after": wave3_r["clean"]["false_refusals"],
                                   "after_upper_bound_95": wave3_r["clean"]["false_refusals_upper_bound_95"],
                                   "before_by_variant": before["summary"]["wave3"]["clean_by_variant"]},
            "note": "«до» — движок волны 2 (коммит 21612c3) на тех же входах, evidence/w4/baseline_before.json",
        },
        "wave2_engine_on_wave3_inputs": {
            "defects_supported_main": before["summary"]["main"]["defects_supported"],
            "defects_supported_coverage": before["summary"]["wave3"]["defects_supported"],
            "by_variant": before["summary"]["wave3"]["defects_supported_by_variant"],
            "all_rejected_by_validator_0_3_0_E_SCOPE": (before["summary"]["main"]["supported_rejected_by_validator_0_3_0_E_SCOPE"]
                                                        + before["summary"]["wave3"]["supported_rejected_by_validator_0_3_0_E_SCOPE"]),
        },
        "xfail_remaining": [],
        "real_claims_1329": {"claims": len(verdicts), "statuses": dict(sorted(statuses.items())),
                             "table": "evidence/w4/real_claims.md",
                             "label": "утверждения составлены командой для демонстрации, не цитаты СМИ; данные реальные; набор просмотрен до составления"},
        "mutation_check": {"mutants": mutation["mutants"], "killed": mutation["killed"], "survived": mutation["survived"],
                           "not_applied": mutation["not_applied"]},
        "not_proven": [
            "что область верно передаёт текст: её записывает человек, ни движок, ни валидатор текст не читают",
            "проверка набора «охват» не слепая: автор правил и вариантов один, список вариантов был известен из задания",
            "все числа по дефектам — на синтетике; на реальных данных проверены только 12 демонстрационных утверждений, это не выборка",
            "реальные утверждения составлены после просмотра набора 1329: применение, не независимая проверка",
            "подлинность реального источника — только совпадение с передачей W1; сырой файл и дата публикации не проверены",
            "мутационная проверка охватывает только перечисленные правки",
        ],
        "defects_found": {
            "critical": [],
            "high": [
                {"id": "W3-H1", "what": "тесты test_defects.py с xfail(strict) после введения области стали XPASS — сборка пакета красная (унаследовано)",
                 "state": "исправлено: xfail снят, тесты переписаны под требование «ни одного supported в каждом классе»"},
            ],
            "medium": [
                {"id": "W3-M1", "what": "mutation_check.py: 8 правок из списка не применялись к новому коду (правила CM-5/CM-6 и SEL-3/SEL-4 сняты)",
                 "state": "исправлено: список обновлён, добавлены 16 правок области и покрытия; прогон в mutation_check.json"},
                {"id": "W3-M2", "what": "test_evidence.py сверял хеши первой поставки с текущими файлами",
                 "state": "исправлено: первая поставка сверяется с копией отчёта волны 2, добавлена сверка wave3.json"},
                {"id": "W3-M3", "what": "валидатор 0.3.0 не применяет C1 к refuted с проваленной осью; у W4 любое опровержение пересчётом идёт с formula_correctness = fail",
                 "state": "не подгонялось; вопрос W0, questions.md п. 14 (движок C1 для опровержений соблюдает — test_properties.py)"},
                {"id": "W4-DEF-11", "what": "evidence.coverage при сравнении год к году шире данных", "state": "отложено, deferred.md"},
            ],
            "low": [
                {"id": "W3-L1", "what": "абсолютные пути в новых файлах (проверка isolation в ci.py)", "state": "исправлено"},
                {"id": "W3-L2", "what": "тексты defects_report.json описывали пропуск текстовых вариантов как ожидаемый", "state": "исправлено"},
            ],
            "deferred_file": "evidence/w4/deferred.md",
        },
        "worse": [
            "пакет тестов дольше: набор «охват» (1800 случаев) прогоняется в тестах; время до волны 3 не замерялось, сравнения нет",
            "размер handoffs/w4/real_claims_1329.json — около 0,4 МБ (215 наблюдений W1 внутри передачи)",
            "вердикт по утверждению без formal.scope теперь всегда non_identifiable (раньше мог быть поддержан)",
        ],
        "code_review": "команда /code-review ultra в этой среде недоступна; diff перечитан вручную, список файлов — inherited.read_and_checked_myself и новые файлы mc_proof/defects_wave3_run.py, real_claims.py, tests/test_defects_wave3.py, tests/test_real_claims.py, изменения test_defects.py, test_evidence.py, mutation_check.py (написаны и перечитаны полностью)",
        "questions": "evidence/w4/questions.md, пп. 14–18",
        "sha256": {rel: sha(rel) for rel in FILES},
    }
    (W4 / "wave3.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("записано: evidence/w4/wave3.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
