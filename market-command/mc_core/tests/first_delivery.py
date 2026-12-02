"""Сборка evidence/w3/first_delivery.json: что проверено, какой командой, хеши выходов, чего не проверено.

    python -m mc_core.tests.first_delivery --ci <каталог прогона scripts/ci.py> --pytest "<итоговая строка pytest>"

Числа считаются функциями реестра расчётов; время пакетного режима — измерение, оно меняется от запуска
к запуску и зависит от загрузки машины.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mc_contracts import calc
from mc_contracts.validate import validate
from mc_core import CORE_VERSION, signatures
from mc_core.engine import SELECTION_RULE, run_case, verdict_of
from mc_model import declared
from mc_model.scenario import example

from . import exhaustive
from .helpers import ROOT, STREAMS, VECTORS, load, records, vector
from .inputs import DEFAULT_SEED, make_inputs
from .test_signatures import POINTS, SEED, true_outcome

ALPHA = 0.05
OUT = ROOT / "evidence" / "w3" / "first_delivery.json"


def sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def bound(events: int, cases: int) -> dict:
    """Число случаев и односторонняя верхняя граница Клоппера–Пирсона уровня 1 − ALPHA функцией реестра."""
    return {"cases": cases, "events": events,
            "upper_bound": {"function": f"clopper_pearson_upper@{calc.VERSION}", "inputs": [events, cases],
                            "params": {"alpha": ALPHA}, "confidence": 1 - ALPHA,
                            "value": calc.compute("clopper_pearson_upper", calc.VERSION, [events, cases], {"alpha": ALPHA})}}


def table_trial() -> dict:
    rng = random.Random(SEED)
    table = signatures.load_frozen()
    outside = 0
    for _ in range(POINTS):
        family = rng.choice(declared.FAMILIES)
        hypothesis = rng.choice(list(declared.HYPOTHESES))
        params = {k: rng.uniform(*r) for k, r in declared.RANGES[family].items()}
        shocks = {s: rng.uniform(*declared.SHOCK_RANGES[s]) for s in declared.HYPOTHESES[hypothesis]}
        values = declared.observables(family, params, shocks)
        outside += any(true_outcome(m, *values[m["variable"]]) not in table[family][hypothesis][m["variable"]]
                       for m in declared.MEASUREMENTS)
    return dict(bound(outside, POINTS),
                what="точки объявленной области, где истинный исход хотя бы одной из четырёх переменных вне множества истинной гипотезы",
                sampling=f"равномерно по семействам, гипотезам, параметрам и шокам; зерно {SEED}",
                command="python -m pytest -q mc_core/tests/test_signatures.py")


def inputs_trial(items) -> dict:
    statuses = collections.Counter()
    invalid = wrong = alarms = determinate = 0
    for _, doc, truth in items:
        out = run_case(doc, self_check=False)
        invalid += bool(validate(out))
        v = verdict_of(out)
        statuses[f"{v['status']} / {out['stop_condition']}"] += 1
        alarms += v["status"] == "model_rejected"
        if v["status"] == "resolved_within_limits":
            determinate += 1
            wrong += v["answer"] != truth["true_answer"]
    return {
        "what": "входы, построенные через mc_model.scenario.build_input: истина внутри объявленных семейств, "
                "шум в пределах объявленной полуширины",
        "sampling": f"mc_core.tests.inputs.make_inputs(300, зерно {DEFAULT_SEED}); это собственные входы W3, не учебный набор W2",
        "command": "python -m pytest -q mc_core/tests/test_model_inputs.py",
        "statuses": dict(sorted(statuses.items())),
        "output_fails_validator": bound(invalid, len(items)),
        "model_rejected_in_family": bound(alarms, len(items)),
        "wrong_among_determinate": bound(wrong, determinate) if determinate else None,
    }


def family_enumeration() -> dict:
    """Полный перебор для свойства о добавлении семейства; это перечисление, а не выборка, поэтому без границы."""
    seen, violations = exhaustive.transitions({**exhaustive.SINGLE, **exhaustive.NOISY}, (None, 7.0))
    return {"what": "добавление семейства превращает отказ в определённый ответ: число таких случаев",
            "command": "python -m mc_core.tests.exhaustive",
            "enumerated": "6 множеств исходов на каждое из 4 измерений x доступность открыто/по запросу x бюджет (нет, 7); "
                          "fam_ces против двух объявленных семейств; стоимости по умолчанию",
            "cases": sum(seen.values()), "violations": len(violations),
            "transitions": {f"{one} -> {both}": n for (one, both), n in sorted(seen.items())}}


GENERATED_COMMAND = ("python -m mc_core.tests.inputs <каталог входов> --n 300 && "
                     "python -m mc_core.batch <каталог входов> <каталог выходов>")


DEFAULT_VARIANTS = {"default": [], "no_input_check": ["--no-input-check"],
                    "no_checks": ["--no-input-check", "--no-self-check"]}


def batch_timing(items, command: str = GENERATED_COMMAND, variants: dict | None = None) -> dict:
    """Пакетный режим на входах items в отдельном процессе; три повтора каждого варианта."""
    variants = dict(DEFAULT_VARIANTS if variants is None else variants)
    result = {"inputs": len(items), "repeats": 3,
              "command": command,
              "machine": {"cpu_count": os.cpu_count(), "load_average_at_start": list(os.getloadavg()),
                          "note": "машина общая; время по часам зависит от её загрузки в момент замера, "
                                  "поэтому приведены все три повтора"},
              "variants": {}}
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in"
        src.mkdir()
        for name, doc, _ in items:
            (src / f"{name}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for label, flags in variants.items():
            seconds, summary = [], None
            for i in range(3):
                dst = Path(tmp) / f"out_{label}_{i}"
                started = time.perf_counter()
                done = subprocess.run([sys.executable, "-m", "mc_core.batch", str(src), str(dst), *flags],
                                      cwd=ROOT, capture_output=True, text=True)
                seconds.append(round(time.perf_counter() - started, 3))
                if done.returncode != 0:
                    raise SystemExit(f"пакетный режим завершился с кодом {done.returncode}: {done.stderr}")
                summary = done.stdout.strip()
            mean = calc.compute("mean", calc.VERSION, seconds, {})
            result["variants"][label] = {
                "flags": flags, "batch_summary": summary, "wall_seconds": seconds,
                "mean_wall_seconds": {"function": f"mean@{calc.VERSION}", "value": mean},
                "scenarios_per_second": {"function": f"ratio@{calc.VERSION}", "inputs": [len(items), mean],
                                         "value": calc.compute("ratio", calc.VERSION, [len(items), mean], {})}}
    return result


def handoffs() -> list[dict]:
    expected = load(STREAMS / "expected.json")
    sources = {f"{name}.json": (f"fixtures/streams/w3.in.{name}.json", vector(name)) for name in VECTORS}
    sources["example_model.json"] = ("python -m mc_model.scenario --example <файл>", example())
    out = []
    for file_name, (source, doc) in sources.items():
        path = ROOT / "handoffs" / "w3" / file_name
        produced = load(path)
        v = verdict_of(produced)
        want = expected.get(source.rsplit("/", 1)[-1])
        out.append({
            "file": f"handoffs/w3/{file_name}", "sha256": sha256(path), "input": source,
            "command": f"python -m mc_core.run <вход> handoffs/w3/{file_name}",
            "validator_issues": [str(i) for i in validate(produced)],
            "status": v["status"], "stop_condition": produced["stop_condition"], "answer": v["answer"],
            "executed_measurements": sorted(m["id"] for m in records(produced, "measurement").values() if m["status"] == "executed"),
            "expected": want and {"status": want["status"], "stop_condition": want["stop_condition"]},
            "matches_expected": None if want is None else
            (v["status"], produced["stop_condition"]) == (want["status"], want["stop_condition"]),
            "matches_current_engine": run_case(doc) == produced,
        })
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.tests.first_delivery")
    ap.add_argument("--ci", required=True, help="каталог прогона scripts/ci.py (summary.json)")
    ap.add_argument("--pytest", required=True, help="итоговая строка python -m pytest -q")
    ap.add_argument("--date", required=True, help="дата поставки, ГГГГ-ММ-ДД")
    a = ap.parse_args(argv)
    ci = load(Path(a.ci) / "summary.json")
    items = make_inputs(300, DEFAULT_SEED)
    core_files = sorted(p for p in (ROOT / "mc_core").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    doc = {
        "task": "W3, первая поставка: таблица следствий, исследовательский цикл, командный интерфейс",
        "status": "подготовка: прототип и его проверки; готовым конкурсным решением не является",
        "date": a.date, "core_version": CORE_VERSION, "selection_rule": SELECTION_RULE,
        "checked": [
            {"what": "все тесты репозитория", "command": "python -m pytest -q", "result": a.pytest},
            {"what": "сборка: фикстуры, заморозка контрактов, тесты, валидация передач, изоляция",
             "command": "python scripts/ci.py --out /tmp/ci_w3", "run": ci["run"], "ok": ci["ok"],
             "steps": {name: step["ok"] for name, step in ci["steps"].items()},
             "tests": ci["steps"]["tests"]["result"], "handoff_files": ci["steps"]["handoffs_validate"]["files"],
             "note": "прогон сделан до записи этого файла; после записи сборка запускалась повторно, итог в отчёте исполнителя"},
            {"what": "таблица следствий пересчитана на сетке 9 точек на ось и совпала с зафиксированной",
             "command": "python -m mc_core.signatures --freeze --evidence evidence/w3/signatures/table.json",
             "trace": "evidence/w3/signatures/table.json", "trace_sha256": sha256(ROOT / "evidence/w3/signatures/table.json"),
             "frozen_table": "mc_core/signature_table.json", "frozen_table_sha256": sha256(signatures.FROZEN_PATH)},
        ],
        "outputs": handoffs(),
        "trials": {"signature_table_random_points": table_trial(), "generated_inputs": inputs_trial(items),
                   "family_addition_enumeration": family_enumeration()},
        "performance": batch_timing(items),
        "core_files_sha256": {p.relative_to(ROOT).as_posix(): sha256(p) for p in core_files},
        "not_verified": [
            "учебный набор mc_devsim/ в репозитории отсутствует: отчёт evidence/w3/dev_report.json не собран, настройка по набору W2 не проводилась",
            "истина вне объявленных семейств: доля пропущенных тревог не измерялась (это измеряет W2); проверены только подложенные противоречия в собственных тестах",
            "шум, внесённый не так, как объявлено (больше полуширины или в уровни t0 и t1 по отдельности), не проверялся",
            "глобальность крайних значений в таблице следствий не доказана: сетка, локальный поиск, случайные точки и углы области",
            "свойство «добавление семейства не превращает отказ в ответ» проверено перебором и выборкой для объявленной модели "
            "и стоимостей по умолчанию; для произвольных таблиц следствий и бюджетов оно не является теоремой",
            "базовые стратегии сравнения (самое дешёвое первым, случайный выбор, байесовский дизайн) не реализованы: сравнение стоимости не проводилось",
            "несколько вопросов в одном case и определённый ответ по несинтетическим данным не поддержаны: ядро отвечает явной ошибкой; "
            "незнаковые измерения ядро не выполняет (валидатор в R3–R7 их тоже не учитывает)",
            "входы с заданными гипотезами проверены на четырёх эталонных векторах и на случайных таблицах следствий без экономического смысла",
            "команда /code-review ultra в среде недоступна: вместо неё собственный разбор в evidence/w3/self_review.md",
            "независимая проверка другим исполнителем не проводилась",
        ],
    }
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"записано: {OUT.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
