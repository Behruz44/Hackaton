"""Сборка evidence/w3/fourth_iteration.json: модель 0.3.0 (27 гипотез, шоки обоих знаков) и достижимость ответа.

    python -m mc_core.tests.fourth_iteration --ci <каталог прогона scripts/ci.py> --pytest "<итоговая строка pytest>" --date ГГГГ-ММ-ДД

Заново считает всё, что зависит от таблицы следствий и от правила остановки: структуру таблицы, сводку по 81
сочетанию исходов, испытания, сверку с эталонами, скорость. Числа — функциями реестра расчётов.
"""
from __future__ import annotations

import argparse
import collections
import copy
import json
import random
import subprocess
from pathlib import Path

from mc_contracts import VALIDATOR_VERSION, calc
from mc_contracts.validate import validate
from mc_core import CORE_VERSION, signatures
from mc_core.engine import SELECTION_RULE, run_case, verdict_of
from mc_model import MODEL_VERSION, declared
from mc_model.scenario import example

from . import exhaustive
from .first_delivery import DEFAULT_VARIANTS, batch_timing, bound, family_enumeration, handoffs, inputs_trial, sha256
from .helpers import ROOT, VECTORS, load
from .inputs import DEFAULT_SEED, make_inputs, random_table_input, random_world, scenario
from .test_signatures import POINTS, SEED, random_valid_point, true_outcome

OUT = ROOT / "evidence" / "w3" / "fourth_iteration.json"
PREVIOUS = "HEAD"             # коммит третьей итерации с влитой моделью 0.3.0: прежние выходы и таблица


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def differing_fields(a, b, path: str = "") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            out += [f"{path}/{key}"] if key not in a or key not in b else differing_fields(a[key], b[key], f"{path}/{key}")
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += differing_fields(x, y, f"{path}[{x.get('id', i) if isinstance(x, dict) else i}]")
        return out
    return [] if a == b else [path]


def table_section() -> dict:
    frozen = load(signatures.FROZEN_PATH)
    trace = load(ROOT / "evidence/w3/signatures/table.json")
    rows = signatures.union(signatures.load_frozen(), declared.FAMILIES)
    answer = {h: a["label"] for a in declared.QUESTION["answers"] for h in a["hypothesis_ids"]}
    groups = signatures.identical_groups(rows)
    skipped = {h: {f: frozen["domain"][f][h] for f in declared.FAMILIES}
               for h in declared.HYPOTHESES if any(frozen["domain"][f][h]["skipped_nodes"] for f in declared.FAMILIES)}
    return {
        "file": "mc_core/signature_table.json", "sha256": sha256(signatures.FROZEN_PATH),
        "command": "python -m mc_core.signatures --freeze --evidence evidence/w3/signatures/table.json --grid 9 --jobs 2",
        "trace": "evidence/w3/signatures/table.json", "trace_sha256": sha256(ROOT / "evidence/w3/signatures/table.json"),
        "model_fingerprint": frozen["model_fingerprint"], "grid_points_per_axis": frozen["grid_n"],
        "grid_nodes_evaluated": frozen["nodes_evaluated"], "grid_nodes_outside_model_skipped": frozen["nodes_skipped_outside_model"],
        "pairs_without_valid_points": frozen["no_valid_points"],
        "domain_of_hypotheses_with_skipped_nodes": skipped,
        "guard_fraction": frozen["guard_fraction"], "added_by_caution": trace["added_by_caution"],
        "cells_with_extreme_within_guard_of_threshold": trace["cells_with_extreme_within_guard_of_threshold"],
        "answer_of_hypothesis": answer,
        "union_of_declared_families": rows,
        "groups_with_identical_sets": [{"hypotheses": g, "answers": sorted({answer[h] for h in g}),
                                        "answers_differ": len({answer[h] for h in g}) > 1} for g in groups],
        "linear_family_equals_union": signatures.union(signatures.load_frozen(), ["fam_linear_conduct"]) == rows,
    }


def structure_section() -> dict:
    """Структурный предел модели: что определяют сами измерения при любом бюджете и доступности."""
    rows = signatures.union(signatures.load_frozen(), declared.FAMILIES)
    answer = {h: a["label"] for a in declared.QUESTION["answers"] for h in a["hypothesis_ids"]}
    classes = exhaustive.classify_combinations()
    name = lambda combo: " ".join(f"{v}={o}" for v, o in zip(signatures.VARIABLES, combo))
    per_hypothesis = {}
    for h in declared.HYPOTHESES:
        fit = [c for c in classes if all(o in rows[h][v] for v, o in zip(signatures.VARIABLES, c))]
        per_hypothesis[h] = {"answer": answer[h], "combinations_consistent": len(fit),
                             "of_them_resolve_to_its_answer": sum(classes[c] == ("answer", answer[h]) for c in fit)}
    return {
        "what": "81 сочетание одиночных исходов четырёх измерений (цена, издержки, объём, маржа) по таблице, без ядра",
        "command": "python -m pytest -q mc_core/tests/test_properties.py -k 81",
        "summary": exhaustive.summarize(classes),
        "resolve_to_conduct_unchanged": [name(c) for c, k in classes.items() if k == ("answer", "conduct_unchanged")],
        "resolve_to_conduct_changed": [name(c) for c, k in classes.items() if k == ("answer", "conduct_changed")],
        "refusal": [name(c) for c, k in classes.items() if k[0] == "refusal"],
        "contradiction": [name(c) for c, k in classes.items() if k[0] == "contradiction"],
        "per_hypothesis": per_hypothesis,
        "hypotheses_never_resolved_when_true": sorted(h for h, x in per_hypothesis.items() if not x["of_them_resolve_to_its_answer"]),
        "engine_agrees_on_all_combinations": "проверяет тест test_engine_agrees_with_table_on_all_81_outcome_combinations",
    }


def table_trial() -> dict:
    rng = random.Random(SEED)
    table = signatures.load_frozen()
    outside = rejected = 0
    for _ in range(POINTS):
        family = rng.choice(declared.FAMILIES)
        hypothesis = rng.choice(list(declared.HYPOTHESES))
        params, shocks, skipped = random_valid_point(rng, family, hypothesis)
        rejected += skipped
        values = declared.observables(family, params, shocks)
        outside += any(true_outcome(m, *values[m["variable"]]) not in table[family][hypothesis][m["variable"]]
                       for m in declared.MEASUREMENTS)
    return dict(bound(outside, POINTS),
                what="допустимые точки области модели, где истинный исход хотя бы одной из четырёх переменных вне множества истинной гипотезы",
                sampling=f"равномерно по семействам, гипотезам, параметрам и шокам; точки вне области отбрасываются; зерно {SEED}",
                points_rejected_as_outside_model=rejected,
                command="python -m pytest -q mc_core/tests/test_signatures.py")


def no_shock_trial() -> dict:
    rng = random.Random(DEFAULT_SEED + 6)
    statuses, changed, alarms = collections.Counter(), 0, 0
    for i in range(300):
        doc, _ = scenario(f"none{i:03d}", rng, random_world(rng, hypothesis="hyp_none"))
        out = run_case(doc)
        v = verdict_of(out)
        statuses[f"{v['status']} / {out['stop_condition']}"] += 1
        changed += v["answer"] == "conduct_changed"
        alarms += v["status"] == "model_rejected"
    return {"what": "собственные миры без шоков: случайные доступности, бюджет, стоимости, шум в пределах полуширины",
            "command": "python -m pytest -q mc_core/tests/test_model_inputs.py -k without_shocks",
            "statuses": dict(sorted(statuses.items())),
            "answered_conduct_changed": bound(changed, 300), "model_rejected": bound(alarms, 300)}


def reachability_trial() -> dict:
    """Независимая реализация достижимости против валидатора: расхождение дало бы сбой самопроверки выхода."""
    rng = random.Random(DEFAULT_SEED + 7)
    stops, disagreements = collections.Counter(), 0
    for i in range(1500):
        doc = random_table_input(rng, f"r{i:04d}")
        out = run_case(doc, max_checks=rng.choice((None, None, 0, 1)), self_check=False)
        disagreements += bool(validate(out))
        stops[out["stop_condition"]] += 1
    return {"what": "случайные таблицы следствий: выход ядра (достижимость реализована по тексту README) отклонён валидатором 0.2.5",
            "command": "python -m pytest -q mc_core/tests/test_engine.py -k random_hypothesis_tables",
            "stop_conditions": dict(sorted(stops.items())), "rejected_by_validator": bound(disagreements, 1500)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.tests.fourth_iteration")
    ap.add_argument("--ci", required=True)
    ap.add_argument("--pytest", required=True)
    ap.add_argument("--date", required=True)
    ap.add_argument("--reuse-trials", action="store_true",
                    help="не повторять испытания и перебор: взять их из уже записанного файла; скорость измерить заново, "
                         "прежний замер сохранить рядом")
    a = ap.parse_args(argv)
    earlier = load(OUT) if a.reuse_trials else None
    ci = load(Path(a.ci) / "summary.json")
    items = make_inputs(300, DEFAULT_SEED)
    copies = [(f"e{i:04d}", copy.deepcopy(example()), None) for i in range(300)]
    variants = dict(DEFAULT_VARIANTS, with_discriminates=["--with-discriminates"])
    generated = batch_timing(items, variants=variants)
    example_like = batch_timing(copies, "300 копий входа python -m mc_model.scenario --example под разными именами; "
                                        "python -m mc_core.batch <каталог входов> <каталог выходов>", variants=variants)
    third = load(ROOT / "evidence/w3/third_iteration.json")["performance"]
    outputs = handoffs()
    expected = load(ROOT / "fixtures/streams/expected.json")
    for o in outputs:
        before = git("show", f"{PREVIOUS}:{o['file']}")
        o["fields_changed_since_third_iteration"] = (differing_fields(json.loads(before.stdout), load(ROOT / o["file"]))
                                                     if before.returncode == 0 else "файла не было")
    now = generated["variants"]["default"]["scenarios_per_second"]["value"]
    before = third["generated_inputs"]["variants"]["default"]["scenarios_per_second"]["value"]
    core_files = sorted(p for p in (ROOT / "mc_core").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    doc = {
        "task": "W3, четвёртая итерация: достижимость ответа (валидатор 0.2.5) и модель 0.3.0 с шоками обоих знаков",
        "status": "подготовка: прототип и его проверки; готовым конкурсным решением не является. "
                  "Это инженерная проверка: корректность на реальных данных ею не доказана",
        "date": a.date, "core_version": CORE_VERSION, "validator_version": VALIDATOR_VERSION, "calc_registry": calc.VERSION,
        "selection_rule": SELECTION_RULE, "selection_rule_changed": False,
        "model": {"declared_version": declared.VERSION, "mc_model_MODEL_VERSION_constant": MODEL_VERSION,
                  "hypotheses": len(declared.HYPOTHESES),
                  "by_answer": {x["label"]: len(x["hypothesis_ids"]) for x in declared.QUESTION["answers"]}},
        "supersedes": "evidence/w3/third_iteration.json в части таблицы следствий, выходов, испытаний и скорости",
        "table": table_section(),
        "structure": structure_section(),
        "attainability": {
            "implementation": "mc_core/attainability.py — по тексту mc_contracts/README.md; изменения mc_contracts/validate.py "
                              "версии 0.2.5 исполнитель не читал ни до, ни после реализации",
            "cross_check": earlier["attainability"]["cross_check"] if earlier else reachability_trial(),
        },
        "checked": [
            {"what": "все тесты репозитория", "command": "python -m pytest -q", "result": a.pytest},
            {"what": "сборка", "command": "python scripts/ci.py --out /tmp/ci_w3_4", "run": ci["run"], "ok": ci["ok"],
             "validator_version": ci["validator_version"], "steps": {k: v["ok"] for k, v in ci["steps"].items()},
             "tests": ci["steps"]["tests"]["result"],
             "note": "прогон сделан до записи этого файла; после записи сборка запускалась повторно, итог в отчёте исполнителя"},
            {"what": "пять эталонов: статус и условие остановки против fixtures/streams/expected.json",
             "command": "python -m pytest -q mc_core/tests/test_vectors.py",
             "result": {name: {"expected": [expected[f"w3.in.{name}.json"]["status"], expected[f"w3.in.{name}.json"]["stop_condition"]],
                               "got": [o["status"], o["stop_condition"]], "match": o["matches_expected"]}
                        for name in VECTORS for o in outputs if o["file"].endswith(f"/{name}.json")}},
            {"what": "рисунки исходов из задания: ожидаемые значения выведены вручную из таблицы и записаны в комментариях к тестам",
             "command": "python -m pytest -q mc_core/tests/test_engine.py",
             "cases": {
                 "цена up, издержки up, объём и маржа по запросу": "non_identifiable / non_identifiable (R7), список измерений пуст",
                 "цена up, издержки flat, объём и маржа по запросу": "non_identifiable / data_unavailable (R6): названы объём и маржа; "
                 "ответ conduct_changed может определиться при объёме down или flat либо марже down; conduct_unchanged недостижим",
                 "цена up, издержки down, объём и маржа по запросу": "не model_rejected: non_identifiable / data_unavailable (R6), "
                 "названы объём и маржа; при открытых объёме и марже и объёме down — resolved_within_limits, conduct_changed",
                 "цена down, издержки flat, объём и маржа по запросу": "non_identifiable / data_unavailable (R6): названы объём и маржа; "
                 "conduct_changed может определиться при объёме flat или up либо марже up",
                 "мир без шоков, все измерения открыты": "resolved_within_limits, conduct_unchanged (и при бюджете 7: цена, издержки, объём)",
                 "мир без шоков, цена закрыта или с шумом, бюджет 7": "insufficient_evidence / budget_exhausted (R4), названа маржа",
             }},
        ],
        "outputs": outputs,
        "outputs_note": "contradiction.json побайтно прежний; в base.json, noise.json и budget.json изменился только текст вердикта "
                        "(blocking_reason или what_would_suffice.description) и его content_hash: этого требует задание о правдивых "
                        "текстах при R4–R6. Статусы, условия остановки, названные измерения, состояния гипотез и расчёты прежние",
        "trials": earlier["trials"] if earlier else {
            "signature_table_random_points": table_trial(), "generated_inputs": inputs_trial(items),
            "worlds_without_shocks": no_shock_trial(), "family_addition_enumeration": family_enumeration()},
        "performance": {
            "generated_inputs": generated, "example_copies": example_like,
            "earlier_measurement_same_code": None if not earlier else {
                "note": "первый замер этой же сборки ядра, сделан сразу после сборки при большей загрузке общей машины",
                "generated_inputs": earlier["performance"]["generated_inputs"],
                "example_copies": earlier["performance"]["example_copies"]},
            "cpu_time_per_scenario": "в процессе, без запуска интерпретатора: проверка входа валидатором около 5 мс, "
                                     "цикл ядра около 1,4 мс, проверка выхода валидатором около 19 мс (замер исполнителя, "
                                     "не функция реестра)",
            "third_iteration_reference": {
                "source": "evidence/w3/third_iteration.json: 8 гипотез, валидатор 0.2.3, поле discriminates заполнялось",
                "scenarios_per_second": {k: v["scenarios_per_second"]["value"] for k, v in third["generated_inputs"]["variants"].items()}},
            "default_mode_relative_to_third_iteration": {
                "function": f"ratio@{calc.VERSION}", "inputs": [now, before],
                "value": calc.compute("ratio", calc.VERSION, [now, before], {}),
                "note": "сравнение неточное: изменились число гипотез, валидатор, состав входов и загрузка общей машины"},
            "note": "по умолчанию поле discriminates для сценариев модели больше не заполняется; вариант with_discriminates "
                    "показывает цену его заполнения при 27 гипотезах",
        },
        "core_files_sha256": {p.relative_to(ROOT).as_posix(): sha256(p) for p in core_files},
        "not_verified": [
            "реальные цены Статкомитета ядро не видело: всё проверено на синтетических входах; корректность на реальных данных не доказана",
            "учебный набор и материалы оценщика не читались и для настройки не использовались",
            "изменения mc_contracts/validate.py версии 0.2.5 не читались: совпадение с валидатором проверено эталонами и "
            "случайными таблицами, а не сравнением кода",
            "связность области модели (нужна, чтобы множество исходов выводить по наименьшему и наибольшему изменению) "
            "обоснована рассуждением, счётом не проверена",
            "глобальность крайних значений в таблице следствий не доказана: сетка, поиск по одной и двум координатам, случайные точки",
            "доля пропущенных тревог при истине вне объявленных семейств не измерялась",
            "свойство о добавлении семейства проверено перебором и выборкой для модели 0.3.0 и стоимостей по умолчанию; теоремой не является",
            "скорость измерена на общей машине, три повтора; сравнение с третьей итерацией неточное",
            "команда /code-review ultra в среде недоступна: вместо неё собственный разбор дифа в evidence/w3/self_review.md",
            "независимая проверка другим исполнителем не проводилась",
        ],
    }
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"записано: {OUT.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
