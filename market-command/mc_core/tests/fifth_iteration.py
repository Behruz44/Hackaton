"""Сборка evidence/w3/fifth_iteration.json: описания измерений и предел вывода в вердикте, версия ядра 0.3.0,
два реальных входа «хлеб — мука первого сорта».

    python -m mc_core.tests.fifth_iteration --ci <каталог прогона scripts/ci.py> --pytest "<итоговая строка pytest>" --date ГГГГ-ММ-ДД

Изменение этой итерации — тексты вердикта и номер версии. Что поведение ядра прежнее, проверяется прогоном
прежней сборки ядра (коммит PREVIOUS, распаковывается во временный каталог) и текущей на одних входах:
отличаться могут только перечисленные поля вердикта. Числа — функциями реестра расчётов.
"""
from __future__ import annotations

import argparse
import collections
import copy
import io
import json
import os
import random
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from mc_contracts import VALIDATOR_VERSION, calc
from mc_contracts.validate import validate
from mc_core import CORE_VERSION, signatures
from mc_core.engine import (CONTRADICTION_LIMIT, DECLARED_MODEL_LIMIT, MEASUREMENT_ASSUMPTION, SELECTION_RULE,
                            SYNTHETIC_LIMIT, run_case, verdict_of)
from mc_model import declared
from mc_model.scenario import example

from .first_delivery import bound, handoffs, sha256
from .fourth_iteration import differing_fields, git
from .helpers import ROOT, VECTORS, executed, load, records, reseal, vector
from .inputs import DEFAULT_SEED, make_inputs, random_table_input

OUT = ROOT / "evidence" / "w3" / "fifth_iteration.json"
REAL_INPUTS = ROOT / "evidence" / "w3" / "inputs"
PREVIOUS = "560aec0"          # коммит четвёртой итерации с влитой основной веткой: ядро 0.1.0, прежние выходы


def write(path: Path, doc: dict) -> None:
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def non_synthetic(doc: dict) -> dict:
    doc = copy.deepcopy(doc)
    doc["case"]["synthetic"] = False
    for r in doc["records"]:
        if r["type"] == "observation":
            r["synthetic"] = False
            reseal(r)
    return doc


def regression_inputs() -> dict[str, dict]:
    generated = make_inputs(300, DEFAULT_SEED)
    rng = random.Random(DEFAULT_SEED + 8)
    docs = {name: doc for name, doc, _ in generated}
    docs.update({f"t{i:04d}": random_table_input(rng, f"t{i:04d}") for i in range(300)})
    docs.update({f"n{name[1:]}": non_synthetic(doc) for name, doc, _ in generated[:100]})
    docs.update({f"v_{name}": vector(name) for name in VECTORS})
    docs["v_example_model"] = example()
    docs.update({path.stem: load(path) for path in sorted(REAL_INPUTS.glob("*.json"))})
    return docs


def batch(cwd: Path, src: Path, dst: Path) -> tuple[str, float]:
    """Пакетный режим в отдельном процессе; mc_core берётся из cwd, mc_contracts и mc_model — из репозитория."""
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    started = time.perf_counter()
    done = subprocess.run([sys.executable, "-m", "mc_core.batch", str(src), str(dst)], cwd=cwd, env=env,
                          capture_output=True, text=True)
    seconds = round(time.perf_counter() - started, 3)
    if done.returncode != 0:
        raise SystemExit(f"пакетный режим в {cwd} завершился с кодом {done.returncode}: {done.stderr}")
    return done.stdout.strip(), seconds


def unexpected_differences(doc: dict, old: dict, new: dict) -> list[str]:
    """Отличия нового выхода от прежнего сверх разрешённых этой итерацией; пустой список — поведение прежнее."""
    v_old, v_new = verdict_of(old), verdict_of(new)
    vid = f"/records[{v_new['id']}]"
    real_case = not doc["case"]["synthetic"]
    allowed = {"/note", f"{vid}/assumptions", f"{vid}/computed_by/version", f"{vid}/content_hash",
               f"{vid}/axes/coverage_match/note"} | ({f"{vid}/limits"} if real_case else set())
    problems = sorted(set(differing_fields(old, new)) - allowed)
    text = {m["id"]: m["description"] for m in records(doc, "measurement").values()}
    lines = [MEASUREMENT_ASSUMPTION.format(id=mid, description=text[mid]) for mid in executed(new)]
    if v_new["assumptions"] != v_old["assumptions"] + lines:
        problems.append("assumptions: не «прежние допущения + строки выполненных измерений»")
    if [x for x in v_new["limits"] if x != DECLARED_MODEL_LIMIT] != v_old["limits"]:
        problems.append("limits: прежние пределы изменены")
    if (DECLARED_MODEL_LIMIT in v_new["limits"]) != real_case:
        problems.append("limits: предел несинтетического кейса стоит не по признаку case.synthetic")
    if v_new["computed_by"]["version"] != CORE_VERSION:
        problems.append("computed_by.version: не текущая версия ядра")
    return problems


def regression() -> dict:
    docs = regression_inputs()
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        src, previous = tmp / "in", tmp / "previous"
        src.mkdir()
        previous.mkdir()
        for name, doc in docs.items():
            write(src / f"{name}.json", doc)
        archive = subprocess.run(["git", "archive", PREVIOUS, "mc_core"], cwd=ROOT, capture_output=True)
        if archive.returncode != 0:
            raise SystemExit(f"git archive {PREVIOUS}: {archive.stderr.decode('utf-8', 'replace')}")
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(previous, filter="data")
        probe = subprocess.run([sys.executable, "-c", "import mc_core, mc_contracts; print(mc_core.CORE_VERSION)"],
                               cwd=previous, env=dict(os.environ, PYTHONPATH=str(ROOT)), capture_output=True, text=True)
        previous_version = probe.stdout.strip()
        if previous_version == CORE_VERSION:
            raise SystemExit("прежняя сборка ядра не подхватилась: версия совпадает с текущей")
        summary_old, seconds_old = batch(previous, src, tmp / "out_previous")
        summary_new, seconds_new = batch(ROOT, src, tmp / "out_current")
        statuses, failures = collections.Counter(), collections.Counter()
        unexpected, examples, compared, with_lines, with_limit = 0, [], 0, 0, 0
        for name, doc in sorted(docs.items()):
            old_error, new_error = (tmp / d / f"{name}.error.txt" for d in ("out_previous", "out_current"))
            if old_error.exists() or new_error.exists():
                same = old_error.exists() and new_error.exists() and \
                    old_error.read_text(encoding="utf-8") == new_error.read_text(encoding="utf-8")
                failures[new_error.read_text(encoding="utf-8").splitlines()[0] if new_error.exists() else "только прежняя сборка"] += 1
                if not same:
                    unexpected += 1
                    examples.append({"input": name, "problems": ["сбой только у одной сборки или с другим сообщением"]})
                continue
            old, new = load(tmp / "out_previous" / f"{name}.json"), load(tmp / "out_current" / f"{name}.json")
            compared += 1
            v = verdict_of(new)
            statuses[f"{v['status']} / {new['stop_condition']}"] += 1
            with_lines += bool(executed(new))
            with_limit += DECLARED_MODEL_LIMIT in v["limits"]
            problems = unexpected_differences(doc, old, new)
            if problems or validate(new):
                unexpected += 1
                examples.append({"input": name, "problems": problems or ["выход не проходит валидатор"]})
    rate = lambda seconds: calc.compute("ratio", calc.VERSION, [len(docs), seconds], {})
    return {
        "what": "прежняя сборка ядра и текущая на одних входах: выходы, отличающиеся чем-либо сверх разрешённого этой итерацией",
        "previous": {"commit": PREVIOUS, "core_version": previous_version,
                     "how": f"git archive {PREVIOUS} mc_core во временный каталог; mc_contracts и mc_model — из рабочего каталога "
                            "(относительно этого коммита не менялись)"},
        "allowed_differences": [
            "note передачи (номер версии ядра)", "verdict.computed_by.version",
            "verdict.assumptions: прежние допущения и за ними строки «измерение <id>: <description>» выполненных измерений",
            "verdict.limits: только для case.synthetic = false — добавлен предел несинтетического кейса, прежние пределы на месте",
            "verdict.axes.coverage_match.note (уточнён текст)", "verdict.content_hash"],
        "inputs": {"generated_scenarios": 300, "random_hypothesis_tables": 300,
                   "generated_scenarios_marked_non_synthetic": 100, "reference_vectors": len(VECTORS),
                   "model_example": 1, "real_inputs": len(list(REAL_INPUTS.glob("*.json"))),
                   "sampling": f"mc_core.tests.inputs.make_inputs(300, зерно {DEFAULT_SEED}); random_table_input, зерно {DEFAULT_SEED + 8}; "
                               "первые 100 сценариев с case.synthetic = false и несинтетическими наблюдениями; "
                               "это собственные входы W3, не учебный набор"},
        "command": "python -m mc_core.tests.fifth_iteration --ci <каталог> --pytest <строка> --date <дата>",
        "batch_summary": {"previous": summary_old, "current": summary_new},
        "outputs_compared": compared, "outputs_with_measurement_lines": with_lines,
        "outputs_with_declared_model_limit": with_limit,
        "statuses_of_compared_outputs": dict(sorted(statuses.items())),
        "failures_identical_in_both_builds": dict(sorted(failures.items())),
        "failures_note": "сбой not_expressible — определённый ответ по несинтетическим данным, который контракт не позволяет "
                         "выразить; обе сборки отказывают одинаковым сообщением",
        "unexpected_difference": bound(unexpected, len(docs)),
        "examples_of_unexpected": examples[:10],
        "wall_seconds_single_run": {
            "previous": seconds_old, "current": seconds_new,
            "scenarios_per_second": {"function": f"ratio@{calc.VERSION}", "previous": rate(seconds_old), "current": rate(seconds_new)},
            "note": "по одному прогону каждой сборки подряд на общей машине, вместе с запуском интерпретатора; "
                    "это попутный замер, а не измерение скорости с повторами"},
    }


def real_case(path: Path) -> dict:
    """Вывод по таблице и значениям входа без ядра, затем сверка с выходом в handoffs/w3."""
    doc = load(path)
    obs, msrs = records(doc, "observation"), records(doc, "measurement")
    rows = signatures.union(signatures.load_frozen(), declared.FAMILIES)
    answer = {h: a["label"] for a in declared.QUESTION["answers"] for h in a["hypothesis_ids"]}
    derived, left = {}, list(declared.HYPOTHESES)
    for mid, var in (("msr_retail_price", "retail_price"), ("msr_upstream_cost", "upstream_cost")):
        t0, t1 = obs[f"obs_{var}_t0"]["value"], obs[f"obs_{var}_t1"]["value"]
        res = msrs[mid]["resolution"]
        params = {"dead_zone": res["dead_zone"], "noise_halfwidth": res["noise_halfwidth"]}
        change = calc.compute("pct_change", calc.VERSION, [t1, t0], {})
        labels = signatures.ordered(calc.decode_sign_mask(calc.compute("outcome_set_sign", calc.VERSION, [change], params)))
        left = [h for h in left if set(rows[h][var]) & set(labels)]
        derived[mid] = {"t0": t0, "t1": t1, "unit": obs[f"obs_{var}_t0"]["unit"],
                        "change_percent": {"function": f"pct_change@{calc.VERSION}", "inputs": [t1, t0], "value": change},
                        "outcome": {"function": f"outcome_set_sign@{calc.VERSION}", "params": params, "labels": labels},
                        "hypotheses_left_after": len(left)}
    by_combination = {
        f"sales_volume={a} margin_share={b}": sorted({answer[h] for h in left
                                                     if a in rows[h]["sales_volume"] and b in rows[h]["margin_share"]})
        for a in signatures.LABELS for b in signatures.LABELS}
    produced = load(ROOT / "handoffs" / "w3" / path.name)
    v = verdict_of(produced)
    return {
        "input": {"file": path.relative_to(ROOT).as_posix(), "sha256": sha256(path),
                  "validator_issues": [str(i) for i in validate(doc)],
                  "case_id": doc["case"]["id"], "case_synthetic": doc["case"]["synthetic"],
                  "budget": doc["case"]["budget"]["amount"],
                  "availability": {mid: m["availability"] for mid, m in sorted(msrs.items())},
                  "origin": "файл положен координатором; собран владельцем модели сборщиком mc_model/real_case.py из наблюдений W1"},
        "derived_from_input_and_table_without_engine": {
            "measurements": derived,
            "hypotheses_left": sorted(left),
            "answers_left": dict(collections.Counter(answer[h] for h in left)),
            "answers_by_outcomes_of_remaining_measurements": by_combination,
            "answer_attainable": any(len(x) == 1 for x in by_combination.values()),
            "expected": "non_identifiable / non_identifiable (R7), список измерений пуст"},
        "output": {"file": f"handoffs/w3/{path.name}", "sha256": sha256(ROOT / "handoffs" / "w3" / path.name),
                   "command": f"python -m mc_core.run evidence/w3/inputs/{path.name} handoffs/w3/{path.name}",
                   "validator_issues": [str(i) for i in validate(produced)],
                   "matches_current_engine": run_case(doc) == produced,
                   "status": v["status"], "stop_condition": produced["stop_condition"], "answer": v["answer"],
                   "executed_measurements_in_order": executed(produced),
                   "hypotheses_not_eliminated": sorted(h["id"] for h in records(produced, "hypothesis").values()
                                                       if h["state"] != "eliminated"),
                   "measurements_that_would_identify": v["measurements_that_would_identify"],
                   "what_would_suffice": v["what_would_suffice"],
                   "data_basis": v["data_basis"], "computed_by": v["computed_by"], "issued_at": v["issued_at"],
                   "axes": {name: axis["result"] for name, axis in v["axes"].items()},
                   "assumptions": v["assumptions"], "limits": v["limits"], "blocking_reason": v["blocking_reason"]},
        "agreement": {
            "hypotheses_left": sorted(left) == sorted(h["id"] for h in records(produced, "hypothesis").values()
                                                      if h["state"] != "eliminated"),
            "status_and_stop": (v["status"], produced["stop_condition"]) == ("non_identifiable", "non_identifiable"),
            "descriptions_verbatim": [a for a in v["assumptions"] if a.startswith("измерение ")] ==
            [MEASUREMENT_ASSUMPTION.format(id=mid, description=msrs[mid]["description"]) for mid in executed(produced)],
            "declared_model_limit_present": DECLARED_MODEL_LIMIT in v["limits"],
            "synthetic_note_absent": SYNTHETIC_LIMIT not in v["limits"]},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.tests.fifth_iteration")
    ap.add_argument("--ci", required=True)
    ap.add_argument("--pytest", required=True)
    ap.add_argument("--date", required=True)
    a = ap.parse_args(argv)
    ci = load(Path(a.ci) / "summary.json")
    expected = load(ROOT / "fixtures/streams/expected.json")
    outputs = handoffs()
    for o in outputs:
        before = git("show", f"{PREVIOUS}:{o['file']}")
        old = json.loads(before.stdout)
        v = verdict_of(old)
        o["previous"] = {"commit": PREVIOUS, "status": v["status"], "stop_condition": old["stop_condition"], "answer": v["answer"],
                         "core_version": v["computed_by"]["version"]}
        o["status_and_stop_unchanged"] = (v["status"], old["stop_condition"], v["answer"]) == \
                                         (o["status"], o["stop_condition"], o["answer"])
        o["fields_changed_since_fourth_iteration"] = differing_fields(old, load(ROOT / o["file"]))
    real = [real_case(path) for path in sorted(REAL_INPUTS.glob("*.json"))]
    core_files = sorted(p for p in (ROOT / "mc_core").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    doc = {
        "task": "W3, пятая итерация: описания выполненных измерений и предел вывода в вердикте, версия ядра 0.3.0, "
                "два реальных входа «хлеб — мука первого сорта»",
        "status": "подготовка: прототип и его проверки; готовым конкурсным решением не является. Это инженерная проверка: "
                  "отказ на двух реальных входах — применение объявленного метода, а не проверка его правильности",
        "date": a.date, "core_version": CORE_VERSION, "validator_version": VALIDATOR_VERSION, "calc_registry": calc.VERSION,
        "model_declared_version": declared.VERSION, "selection_rule": SELECTION_RULE, "selection_rule_changed": False,
        "supersedes": "evidence/w3/fourth_iteration.json в части выходов handoffs/w3 (хеши файлов, тексты вердиктов, версия ядра) "
                      "и хешей файлов ядра; таблица следствий, структура модели, испытания и скорость четвёртой итерации "
                      "заново не пересчитывались и остаются записью той итерации",
        "changes": [
            "verdict.assumptions: для каждого выполненного измерения в порядке выполнения добавлена строка "
            "«измерение <id>: <description>»; description берётся из записи измерения во входе дословно, текст не разбирается",
            f"verdict.limits: для case.synthetic = false добавлен предел «{DECLARED_MODEL_LIMIT}»; пометка о синтетике "
            f"«{SYNTHETIC_LIMIT}» ставится по прежнему условию; общий предел «{CONTRADICTION_LIMIT}» на месте",
            "verdict.axes.coverage_match.note: уточнено, что сверяются поля entity и observed_period записей наблюдений, "
            "а соответствие объявленного измеренному на деле ядро не проверяет (в реальном входе наблюдения "
            "показателя-заместителя объявлены с товаром кейса); результат оси прежний",
            f"версия ядра {CORE_VERSION} (была 0.1.0): записывается в verdict.computed_by.version и в note передачи",
            "правила R1–R7, N1, правило выбора измерения, таблица следствий и достижимость не менялись",
        ],
        "checked": [
            {"what": "все тесты репозитория", "command": "python -m pytest -q", "result": a.pytest},
            {"what": "сборка", "command": "python scripts/ci.py --out /tmp/ci_w3_5", "run": ci["run"], "ok": ci["ok"],
             "validator_version": ci["validator_version"], "steps": {k: v["ok"] for k, v in ci["steps"].items()},
             "tests": ci["steps"]["tests"]["result"], "handoff_files": ci["steps"]["handoffs_validate"]["files"],
             "note": "прогон сделан до записи этого файла; после записи сборка запускалась повторно, итог в отчёте исполнителя"},
            {"what": "пять эталонов: статус и условие остановки против fixtures/streams/expected.json",
             "command": "python -m pytest -q mc_core/tests/test_vectors.py",
             "result": {name: {"expected": [expected[f"w3.in.{name}.json"]["status"], expected[f"w3.in.{name}.json"]["stop_condition"]],
                               "got": [o["status"], o["stop_condition"]], "match": o["matches_expected"]}
                        for name in VECTORS for o in outputs if o["file"].endswith(f"/{name}.json")}},
            {"what": "шесть прежних выходов пересозданы: статус, условие остановки и ответ те же, что в коммите " + PREVIOUS,
             "result": {o["file"]: o["status_and_stop_unchanged"] for o in outputs}},
            {"what": "два реальных входа: ожидаемый исход выведен вручную из значений наблюдений и таблицы следствий и записан "
                     "в комментарии к тестам; описания измерений в assumptions дословно; предел несинтетического кейса есть; "
                     "пометки о синтетике нет",
             "command": "python -m pytest -q mc_core/tests/test_real_inputs.py"},
            {"what": "тесты этой итерации ловят семь намеренных поломок ядра (описания не добавляются; описание обрезается; "
                     "порядок по идентификатору вместо порядка выполнения; предел и для синтетических кейсов; предел по "
                     "наблюдениям вместо признака кейса; пометка о синтетике всегда; описание пропущено через подстановку шаблона)",
             "how": "ручная правка mc_core/engine.py, прогон mc_core/tests/test_real_inputs.py и test_vectors.py, восстановление файла",
             "result": "каждая поломка даёт от 1 до 5 упавших тестов; исходный файл — 26 пройдено"},
        ],
        "outputs": outputs,
        "outputs_note": "у шести прежних выходов изменились только note передачи, verdict.assumptions, "
                        "verdict.axes.coverage_match.note, verdict.computed_by.version и verdict.content_hash",
        "real_cases": real,
        "regression_against_previous_build": regression(),
        "core_files_sha256": {p.relative_to(ROOT).as_posix(): sha256(p) for p in core_files},
        "not_verified": [
            "правильность отказа на реальных входах по существу: вывод верен в рамках объявленной модели и таблицы следствий; "
            "соответствие рынка хлеба объявленным семействам ядро не проверяет и проверить не может",
            "цена муки как показатель-заместитель издержек и полуширина шума 1.0 п.п. — допущения входа; ядро переносит их "
            "описание в вердикт дословно, но не оценивает, насколько они обоснованы",
            "ядро не разбирает текст описаний: если вход не объявит, что измерение — заместитель, в вердикте этого не будет",
            "подлинность источника (ось source_authenticity) ядро не оценивает: на реальных входах она not_assessed, "
            "и определённый ответ по таким данным ядро выдать не может (явная ошибка not_expressible)",
            "реальные входы собраны не ядром: соответствие их значений файлам Статкомитета исполнитель не сверял "
            "(сырые файлы и сеть исполнителю недоступны)",
            "сочетания «кейс несинтетический, наблюдения синтетические» и обратное проверены только на собственных входах; "
            "контракт их не запрещает и не описывает",
            "учебный набор и материалы оценщика не читались и для настройки не использовались",
            "скорость с тремя повторами заново не измерялась: в этой итерации менялись только тексты вердикта; "
            "попутный замер одного прогона — в regression_against_previous_build",
            "доля пропущенных тревог при истине вне объявленных семейств не измерялась",
            "команда /code-review ultra в среде недоступна: вместо неё собственный разбор дифа в evidence/w3/self_review.md",
            "независимая проверка другим исполнителем не проводилась",
        ],
    }
    write(OUT, doc)
    print(f"записано: {OUT.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
