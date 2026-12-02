"""Сборка evidence/w3/third_iteration.json: объявленная модель 0.2.0 с нулевой гипотезой hyp_none.

    python -m mc_core.tests.third_iteration --ci <каталог прогона scripts/ci.py> --pytest "<итоговая строка pytest>" --date ГГГГ-ММ-ДД

Заново считает всё, что зависит от таблицы следствий: испытания таблицы и входов, перебор по семействам,
хеши таблицы и выходов, скорость пакетного режима. Числа — функциями реестра расчётов.
"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
from pathlib import Path

from mc_contracts import VALIDATOR_VERSION, calc
from mc_core import CORE_VERSION, signatures
from mc_core.engine import SELECTION_RULE
from mc_model import MODEL_VERSION, declared
from mc_model.scenario import example

from .first_delivery import batch_timing, family_enumeration, handoffs, inputs_trial, sha256, table_trial
from .helpers import ROOT, VECTORS, load
from .inputs import DEFAULT_SEED, make_inputs

OUT = ROOT / "evidence" / "w3" / "third_iteration.json"
PREVIOUS = "fdfa38a"          # коммит второй итерации: таблица для модели 0.1.0


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def table_section() -> dict:
    table = signatures.load_frozen()
    frozen = load(signatures.FROZEN_PATH)
    trace = load(ROOT / "evidence/w3/signatures/table.json")
    old = json.loads(git("show", f"{PREVIOUS}:mc_core/signature_table.json").stdout)["table"]
    return {
        "file": "mc_core/signature_table.json", "sha256": sha256(signatures.FROZEN_PATH),
        "command": "python -m mc_core.signatures --freeze --evidence evidence/w3/signatures/table.json",
        "trace": "evidence/w3/signatures/table.json", "trace_sha256": sha256(ROOT / "evidence/w3/signatures/table.json"),
        "model_fingerprint": frozen["model_fingerprint"], "grid_points_per_axis": frozen["grid_n"],
        "grid_nodes_evaluated": trace["grid"]["nodes_evaluated"], "guard_fraction": frozen["guard_fraction"],
        "union_of_declared_families": signatures.union(table, declared.FAMILIES),
        "hyp_none_by_family": {f: table[f]["hyp_none"] for f in declared.FAMILIES},
        "hyp_none_extremes": [{"family": c["family"], "variable": c["variable"], "min": c["min"], "max": c["max"]}
                              for c in trace["cells"] if c["hypothesis"] == "hyp_none"],
        "cells_of_previous_table_unchanged": all(table[f][h] == old[f][h] for f in old for h in old[f]),
        "hypotheses_added": sorted(set(table[declared.FAMILIES[0]]) - set(old[declared.FAMILIES[0]])),
        "added_by_caution": trace["added_by_caution"],
        "linear_family_equals_union": signatures.union(table, ["fam_linear_conduct"]) == signatures.union(table, declared.FAMILIES),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.tests.third_iteration")
    ap.add_argument("--ci", required=True)
    ap.add_argument("--pytest", required=True)
    ap.add_argument("--date", required=True)
    a = ap.parse_args(argv)
    ci = load(Path(a.ci) / "summary.json")
    items = make_inputs(300, DEFAULT_SEED)
    copies = [(f"e{i:04d}", copy.deepcopy(example()), None) for i in range(300)]
    first = load(ROOT / "evidence/w3/first_delivery.json")["performance"]["variants"]
    generated = batch_timing(items)
    example_like = batch_timing(copies, "300 копий входа python -m mc_model.scenario --example под разными именами; "
                                        "python -m mc_core.batch <каталог входов> <каталог выходов>")
    outputs = handoffs()
    for o in outputs:
        o["changed_since_second_iteration"] = git("diff", "--quiet", PREVIOUS, "--", o["file"]).returncode != 0
    core_files = sorted(p for p in (ROOT / "mc_core").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    now, before = generated["variants"]["default"]["scenarios_per_second"]["value"], first["default"]["scenarios_per_second"]["value"]
    doc = {
        "task": "W3, третья итерация: объявленная модель 0.2.0, нулевая гипотеза hyp_none",
        "status": "подготовка: прототип и его проверки; готовым конкурсным решением не является",
        "date": a.date, "core_version": CORE_VERSION, "validator_version": VALIDATOR_VERSION, "calc_registry": calc.VERSION,
        "selection_rule": SELECTION_RULE,
        "selection_rule_and_rules_r1_r7_changed": False,
        "model": {"declared_version": declared.VERSION, "mc_model_MODEL_VERSION_constant": MODEL_VERSION,
                  "hypotheses": list(declared.HYPOTHESES),
                  "note": "константа MODEL_VERSION в mc_model/__init__.py не обновлена вместе с declared.VERSION; "
                          "ядро берёт версию из declared.VERSION"},
        "supersedes": "разделы evidence/w3/first_delivery.json, зависящие от таблицы следствий: checked[2], outputs "
                      "(example_model), trials, performance, core_files_sha256",
        "table": table_section(),
        "checked": [
            {"what": "все тесты репозитория", "command": "python -m pytest -q", "result": a.pytest},
            {"what": "сборка", "command": "python scripts/ci.py --out /tmp/ci_w3_3", "run": ci["run"], "ok": ci["ok"],
             "validator_version": ci["validator_version"], "steps": {k: v["ok"] for k, v in ci["steps"].items()},
             "tests": ci["steps"]["tests"]["result"],
             "note": "прогон сделан до записи этого файла; после записи сборка запускалась повторно, итог в отчёте исполнителя"},
            {"what": "четыре эталонных выхода пересчитаны текущим ядром и побайтно сравнены с handoffs/w3",
             "command": "python -m mc_core.run fixtures/streams/w3.in.<имя>.json <временный файл>; cmp <временный файл> handoffs/w3/<имя>.json",
             "result": {f"{name}.json": next(o for o in outputs if o["file"].endswith(f"/{name}.json"))["matches_current_engine"]
                        and not next(o for o in outputs if o["file"].endswith(f"/{name}.json"))["changed_since_second_iteration"]
                        for name in VECTORS}},
            {"what": "мир без шоков: ожидаемые значения выведены вручную из таблицы (записаны в комментарии к тестам)",
             "command": "python -m pytest -q mc_core/tests/test_engine.py -k without_shocks",
             "cases": ["все измерения открыты, бюджета хватает: resolved_within_limits, conduct_unchanged",
                       "все измерения открыты, бюджет 7: resolved_within_limits, conduct_unchanged (цена flat оставляет только "
                       "hyp_none и hyp_demand, по R2 это ответ; отказ здесь правилам противоречил бы)",
                       "цена закрыта, бюджет 7: insufficient_evidence, budget_exhausted, названа msr_margin_share",
                       "цена с шумом (исход flat и up), бюджет 7: insufficient_evidence, budget_exhausted, названа msr_margin_share"]},
        ],
        "outputs": outputs,
        "trials": {"signature_table_random_points": table_trial(), "generated_inputs": inputs_trial(items),
                   "family_addition_enumeration": family_enumeration()},
        "performance": {
            "generated_inputs": generated,
            "example_copies": example_like,
            "first_delivery_reference": {
                "source": "evidence/w3/first_delivery.json: валидатор 0.2.0, семь гипотез, другой набор из 300 входов "
                          "(тот же генератор и зерно, но выбор гипотезы шёл из семи)",
                "scenarios_per_second": {k: v["scenarios_per_second"]["value"] for k, v in first.items()}},
            "default_mode_relative_to_first_delivery": {
                "function": f"ratio@{calc.VERSION}", "inputs": [now, before],
                "value": calc.compute("ratio", calc.VERSION, [now, before], {}),
                "note": "сравнение неточное: изменились валидатор, число гипотез, состав входов и загрузка машины"},
        },
        "core_files_sha256": {p.relative_to(ROOT).as_posix(): sha256(p) for p in core_files},
        "not_verified": [
            "учебный набор и материалы оценщика не читались и для настройки не использовались; отчёт на учебном наборе не собран",
            "доля ответов conduct_changed в мирах без шока на наборе оценщика после исправления модели не измерялась: "
            "это измерение оценщика; здесь проверены только собственные сценарии без шока",
            "мир без шоков проверен при нулевом шуме и при шуме цены в пределах объявленной полуширины; "
            "шум больше объявленного и шум в других измерениях для этого мира отдельно не проверялись",
            "истина вне объявленных семейств: доля пропущенных тревог не измерялась",
            "глобальность крайних значений в таблице следствий не доказана (как в первой поставке)",
            "свойство о добавлении семейства проверено перебором и выборкой для модели 0.2.0 и стоимостей по умолчанию; теоремой не является",
            "сравнение скорости с первой поставкой неточное: другой валидатор, другое число гипотез, общая машина",
            "команда /code-review ultra в среде недоступна: вместо неё собственный разбор дифа в evidence/w3/self_review.md",
            "независимая проверка другим исполнителем не проводилась",
        ],
    }
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"записано: {OUT.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
