"""Отчёт о поставке W5 по правилам tasks/COMMON.md: evidence/w5/first_delivery.json.

    python -m mc_blindspot.delivery --pytest "<итог pytest>" --ci "<итог scripts/ci.py>"
                                    [--ci-command "<команда сборки>"] [--root <каталог>]

Отчёт собирается из уже созданных файлов: статусы и p-значения — из handoffs/w5/, счётчики случаев и
записи вызовов реестра — из evidence/w5/negative_controls.json и exact_error.json, sha256 — по файлам
на диске. Итоги pytest и сборки передаются аргументами: их выдают сами команды. После любой правки кода
или выходных файлов отчёт пересоздаётся; расхождение sha256 ловит тест test_delivery.

Версия валидатора в сравниваемую часть отчёта не входит: она записывается отдельным полем recorded_with
как справка о том, с каким валидатором отчёт создан. Смена версии валидатора сама по себе отчёт не ломает;
ломает его только изменение файлов потока или результата проверки выходов.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from mc_contracts import SCHEMA_VERSION, VALIDATOR_VERSION, calc
from mc_contracts.validate import validate

from . import VERSION
from .demo import REPEAT_INPUT, RUNS, commands
from .protocol import write_json
from .verdict import registry, verdicts
from .verify_protocol import ROOT

HANDOFFS = [f"handoffs/w5/{pid}.json" for pid in RUNS]
PROTOCOL_FILES = [f"evidence/w5/protocol/{pid}/{name}" for pid in RUNS
                  for name in ("frame.json", "protocol_log.json", "audit_results.json")]
CHECKS = [f"evidence/w5/protocol_check_{pid}.json" for pid in RUNS]
INPUTS = [REPEAT_INPUT]
REPORTS = ["evidence/w5/negative_controls.json", "evidence/w5/exact_error.json"]
CI_COMMAND = "python scripts/ci.py --out /tmp/ci_w5_wave3"
RECORDED_WITH = "recorded_with"          # поле отчёта вне сравниваемой части
REVISION = {
    "number": 4,
    "what": "волна 3: правило S2 контрактов 0.3.0 (семейство прогонов). BLINDSPOT проверяет правило сам и при "
            "нарушении вердикт не выдаёт вовсе — раньше он выдавал отказ с нарушенной предпосылкой, что по S2 "
            "недопустимо; добавлены отрицательные случаи (третий прогон без пересчёта семейства, другой alpha). "
            "Версия валидатора вынесена из сравниваемой части отчёта. Содержание двух прогонов демонстрации "
            "(family_size = 2, n = 300 и n = 1255, уровень 0.025) не менялось",
}

NOT_VERIFIED = [
    "Независимой перепроверки этой итерации нет: все проверки выполнены исполнителем W5. Пересчёт чисел BLINDSPOT "
    "отдельной реализацией и перепроверка предпосылок — задача W7.",
    "Зерно демонстрационных протоколов порождено тем же генератором, что список и результаты проверки. Выдача "
    "зерна стороной, не готовившей список (W7), не проводилась; статус verified у демонстрационных протоколов "
    "показывает механику проверки, а не честность выборки.",
    "Прежний прогон, не предъявленный при повторной проверке, не обнаруживается ни BLINDSPOT, ни правилом S2 "
    "(оно видит только вердикты в пакете): предпосылка prior_runs_counted_in_family у первого прогона только "
    "заявлена. Что из этого следует, посчитано точно (вариант both_runs_at_full_alpha в exact_error.json).",
    "Предпосылка prior_runs_counted_in_family — пятая, сверх четырёх обязательных по S1; в спецификации 0.3.0 "
    "её имени нет. Как к незнакомому имени отнесётся независимая реализация W7, не проверялось.",
    "Собственный учёт семейства строже S2: в сумму уровней входят проверки всех утверждений входа. Случай, "
    "когда S2 выполнено, а собственный учёт отказывает (два утверждения, повторный прогон), считается лишним "
    "отказом; на размерах демонстрации он не встречается и отдельно не измерялся.",
    "Точный перебор процедуры из двух прогонов предполагает независимые выборки (разные зёрна) и одну и ту же "
    "совокупность; семейства из трёх и более прогонов и семейства с несколькими утверждениями перебором не "
    "проверялись.",
    "Решение считать повторную проверку вторым взглядом семейства из двух принято W0 как консервативное; владелец "
    "может его отменить.",
    "Команда python scripts/seal.py commit audit_frame не выполнялась: она пишет в protocol/freeze/, вне каталогов "
    "потока. Хеш списка зафиксирован событием frame_committed журнала протокола.",
    "Команда /code-review ultra в среде недоступна; вместо неё — повторное чтение собственного изменения, находки в "
    "evidence/w5/self_review.md.",
    "Реальные данные не проверялись: несинтетические наблюдения отклоняются, ось source_authenticity для них не определена.",
    "Режим доверительной последовательности для промежуточных просмотров не реализован: любой промежуточный "
    "просмотр даёт violated.",
    "Поправка Холма не реализована, только Бонферрони.",
    "Чувствительность к ошибающейся эталонной процедуре измерена для одной модели: независимые ошибки на записях, "
    "одна и та же ошибка на записи в обоих прогонах; ошибка в T1 не моделировалась.",
    "Верхняя граница доли пропусков детектора числом не выдаётся: в реестре нет функции M / (M + T1) "
    "(protocol/change_requests/2026-11-19_w5.md).",
    "Просмотр результатов, не записанный в журнал, и полная пересборка журнала его автором протоколом не обнаруживаются.",
    "Файл проверки протокола, для которого под корнем нет исходных файлов, принимается без воспроизведения; "
    "в вердикт при этом записывается ограничение (evidence/w5/deferred.md, M1).",
    "Один запуск проверяет утверждения об одном аудите; несколько аудитов в одном входе не поддерживаются.",
    "Проверено на одной версии Python (указана в итоге сборки); на других версиях не запускалось.",
]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _load(root: Path, rel: str) -> dict:
    return json.loads((root / rel).read_text(encoding="utf-8"))


def code_files(root: Path) -> list[str]:
    folder = root / "mc_blindspot"
    return sorted(p.relative_to(root).as_posix() for p in [*folder.glob("*.py"), folder / "PROTOCOL.md"])


def _brief(probability: dict) -> dict:
    """Вероятность из отчёта перебора без промежуточных шагов (шаги — в exact_error.json)."""
    return {"output": probability["output"], "formula": probability["formula"],
            "steps_in": "evidence/w5/exact_error.json"}


def first_delivery(root: Path, pytest_result: str, ci_result: str, ci_command: str = CI_COMMAND) -> dict:
    root = Path(root)
    negative, exact = _load(root, REPORTS[0]), _load(root, REPORTS[1])
    outputs, verified = {}, [
        {"what": "тесты всего репозитория, включая mc_blindspot/tests", "command": "python -m pytest -q",
         "inputs": "fixtures/streams/w5.in.*.json, синтетические случаи генератора", "result": pytest_result},
        {"what": "сборка: фикстуры, заморозка контрактов, тесты, валидатор передач, изоляция",
         "command": ci_command, "inputs": "весь репозиторий", "result": ci_result},
    ]
    for pid, spec in RUNS.items():
        rel = f"handoffs/w5/{pid}.json"
        doc = _load(root, rel)
        check = _load(root, f"evidence/w5/protocol_check_{pid}.json")
        (v,) = verdicts(doc)
        by_id = {r["id"]: r for r in doc["records"]}
        own = {by_id[c]["function"]["name"]: by_id[c] for c in v["calculation_ids"]}
        control = v["error_control"]
        wws = v["what_would_suffice"]
        outputs[rel] = {
            "sha256": sha256_file(root / rel), "input": spec["input"], "run": spec["run"],
            "verdict": v["id"], "supersedes": v["supersedes"], "status": v["status"],
            "alpha": control["alpha"], "family_size": control["family_size"],
            "level_per_test": {"function": {"name": "ratio", "version": calc.VERSION},
                               "inputs": [control["alpha"], control["family_size"]], "params": {},
                               "output": registry("ratio", [control["alpha"], control["family_size"]])},
            "n": check["counts"]["n"], "k": check["counts"]["k"],
            "support_pvalue": {"calculation_id": own["hypergeom_support_pvalue"]["id"],
                               "value": own["hypergeom_support_pvalue"]["output"]["value"]},
            "refute_pvalue": {"calculation_id": own["hypergeom_refute_pvalue"]["id"],
                              "value": own["hypergeom_refute_pvalue"]["output"]["value"]},
            "required_n": wws["required_n"] if wws else None,
            "required_n_calculation_id": wws["required_n_calculation_id"] if wws else None,
            "minimal_n_for_support_at_this_level": {
                "calculation_id": own["hypergeom_min_n_support"]["id"],
                "value": own["hypergeom_min_n_support"]["output"]["value"]},
            "validator_issues": len(validate(doc)),
            "preconditions": {p["name"]: {"status": p["status"], "evidence_ref": p["evidence_ref"]}
                              for p in control["preconditions"]},
            "claim_epistemic_status": by_id[v["subject"]["id"]]["epistemic_status"],
            "protocol_check": f"evidence/w5/protocol_check_{pid}.json",
        }
        verify_args, run_args = commands(pid)
        verified.append({
            "what": f"проверка протокола {pid} (прогон {spec['run']}): по каждой предпосылке статус и причины",
            "command": "python -m mc_blindspot.verify_protocol " + " ".join(verify_args),
            "inputs": f"evidence/w5/protocol/{pid}/ (синтетика, порождена python -m mc_blindspot.demo)",
            "result": {"design": check["design"],
                       "preconditions": {p["name"]: p["status"] for p in check["preconditions"]}},
        })
        verified.append({
            "what": f"вердикт {pid} (прогон {spec['run']}) проходит валидатор контрактов",
            "command": "python -m mc_blindspot.run " + " ".join(run_args) + f"; python -m mc_contracts.validate {rel}",
            "inputs": spec["input"],
            "result": {"status": v["status"], "family_size": control["family_size"],
                       "required_n": wws["required_n"] if wws else None,
                       "validator_issues": outputs[rel]["validator_issues"]},
        })
    keys = ("violation", "precondition", "cases", "detected", "definite_verdicts", "refused_with_new_sample_request",
            "outputs_passed_validator", "clean_protocol_all_verified_and_definite", "definite_if_protocol_check_ignored",
            "planted_in_first_run", "planted_in_repeat_run", "undetected_share_upper_bound", "definite_share_upper_bound")
    verified.append({
        "what": "нарушения, обнаружимые протоколом, подложены в первый или в повторный прогон семейства: предпосылка "
                "получает violated, определённый вердикт не выдаётся, выход проходит валидатор",
        "command": "python -m mc_blindspot.controls; python -m pytest -q mc_blindspot/tests/test_controls.py",
        "inputs": f"генератор mc_blindspot.controls, зерно {negative['generator']['master_seed']}",
        "result": {kind: {key: block[key] for key in keys}
                   for kind, block in negative["detectable_by_protocol"].items()},
    })
    family_block = negative["detectable_with_prior_run"]
    family_keys = ("violation", "rule", "expected", "cases", "detected", "refused_without_output", "verdicts_issued",
                   "definite_verdicts", "refusals_by_reason", "clean_family_all_verified_and_definite",
                   "definite_if_family_rule_ignored", "protocol_check_of_refused_run_all_verified", "by_variant",
                   "undetected_share_upper_bound", "issued_share_upper_bound", "note")
    verified.append({
        "what": "правило S2: новый вердикт, который нарушил бы правило семейства, не выдаётся вовсе (уровень "
                "израсходован первым прогоном с family_size = 1; третий прогон без пересчёта семейства; другой alpha)",
        "command": "python -m mc_blindspot.controls; python -m pytest -q mc_blindspot/tests -k 's2 or family_rule'",
        "inputs": "честные по протоколу прогоны после прежних отказов; генератор mc_blindspot.controls",
        "result": {kind: {key: block[key] for key in family_keys} for kind, block in family_block.items()},
    })
    sensitivity = negative["undetectable_by_protocol"]["reference_procedure_errors"]
    verified.append({
        "what": "нарушение, необнаружимое протоколом (ошибающаяся эталонная процедура): чувствительность процедуры из "
                "двух прогонов, порога нет",
        "command": "python -m mc_blindspot.controls",
        "inputs": f"{sensitivity['procedure']}; {sensitivity['realizations']} реализаций на сценарий, одни и те же "
                  "реализации для всех сценариев",
        "result": {
            "primary_scenario": {key: sensitivity["primary"][key] for key in (
                "id", "true_M", "reference_miss_rate", "reference_false_positive_rate", "realizations",
                "status_counts", "decided_in_first_run", "wrong_definite", "wrong_share_of_all",
                "wrong_share_of_all_upper_bound")},
            "protocol_checks_all_verified_in_primary_scenario":
                sensitivity["protocol_checks_all_verified_in_primary_scenario"],
            "scenarios": len(sensitivity["scenarios"]),
            "all_scenarios": [{key: row[key] for key in (
                "id", "true_M", "reference_miss_rate", "reference_false_positive_rate", "wrong_status",
                "wrong_definite", "realizations", "wrong_share_of_all_upper_bound")} for row in sensitivity["scenarios"]],
        },
    })
    verified.append({
        "what": "корректный протокол: точный перебор вероятности неверного определённого вердикта по всем M для "
                "процедуры из двух прогонов целиком и для отдельных прогонов",
        "command": "python -m mc_blindspot.controls",
        "inputs": "N0 = 9500, T1 = 100, tau = 0.2, alpha = 0.05",
        "result": {
            "families": [{
                "variant": f["variant"], "what": f["what"],
                "runs": [{"n": r["n"], "family_size": r["family_size"],
                          "support_if_k_at_most": r["decision_sets"]["support_if_k_at_most"],
                          "refute_if_k_at_least": r["decision_sets"]["refute_if_k_at_least"]} for r in f["runs"]],
                "sum_of_levels": f["sum_of_levels"]["output"],
                "sum_of_levels_not_above_alpha": f["sum_of_levels_not_above_alpha"],
                "values_of_M_enumerated": f["values_of_M_enumerated"],
                "max_when_claim_true": {"argmax_M": f["claim_true"]["argmax_M"],
                                        **_brief(f["claim_true"]["max_probability"])},
                "max_when_claim_false": {"argmax_M": f["claim_false"]["argmax_M"],
                                         **_brief(f["claim_false"]["max_probability"])},
                "max_wrong_definite": {"argmax_M": f["max_wrong_definite"]["argmax_M"],
                                       "wrong_status": f["max_wrong_definite"]["wrong_status"],
                                       **_brief(f["max_wrong_definite"]["probability"])},
                "max_not_above_alpha": f["max_not_above_alpha"]} for f in exact["families"]],
            "finding": exact["finding"],
            "single_run": [{"n": d["design"]["n"], "family_size": d["design"]["family_size"],
                            "max_wrong_definite": d["max_wrong_definite"],
                            "max_not_above_level": d["max_not_above_level"]} for d in exact["single_run"]],
        },
    })
    verified.append({
        "what": "повторная проверка: семейство, замена вердикта, отказ выдавать вердикт при израсходованном уровне, "
                "запрет повторной проверки после определённого вердикта",
        "command": "python -m pytest -q mc_blindspot/tests/test_verdict.py -k 'repeat or family or prior or s2'",
        "inputs": "fixtures/streams/w5.in.insufficient.json и синтетический вход повторной проверки",
        "result": "входит в общий итог pytest",
    })
    verified.append({
        "what": "два утверждения: поправка Бонферрони, family_size = 2; утверждение, поддержанное в одиночку, "
                "в семействе из двух не поддерживается",
        "command": "python -m pytest -q mc_blindspot/tests/test_verdict.py -k 'two_claims or same_claim_alone'",
        "inputs": "синтетический вход: N0 = 9500, T1 = 100, n = 1033, k = 0, пороги 0.2 и 0.3",
        "result": "входит в общий итог pytest",
    })
    verified.append({
        "what": "проверка протокола не принимает выборку, в которой заменена одна запись",
        "command": "python -m pytest -q mc_blindspot/tests/test_protocol.py -k one_replaced_record",
        "inputs": "синтетический список из 200 записей, 9 вариантов замены",
        "result": "входит в общий итог pytest",
    })
    listed = [*INPUTS, *PROTOCOL_FILES, *CHECKS, *REPORTS]
    return {
        "task": "W5: протокол выборки, проверка протокола, вердикт по правилу S1, семейство из двух прогонов, "
                "отрицательные контроли",
        "status": "подготовка: письменного подтверждения регламента о заранее написанном коде нет; результат не "
                  "является готовым конкурсным решением",
        "claim": "BLINDSPOT выдаёт определённый вердикт о доле пропусков детектора только при проверенных "
                 "предпосылках протокола выборки и при сумме уровней всех проверок семейства не выше alpha; "
                 "результаты отрицательных контролей записаны числом случаев и верхней границей в разделе verified",
        "revision": REVISION,
        "versions": {"mc_blindspot": VERSION, "schema": SCHEMA_VERSION, "calc_registry": calc.VERSION},
        "verified": verified,
        "outputs": outputs,
        "artifacts_sha256": {rel: sha256_file(root / rel) for rel in listed},
        "code_sha256": {rel: sha256_file(root / rel) for rel in code_files(root)},
        "not_verified": NOT_VERIFIED,
        "open_items": {"questions": "evidence/w5/questions.md", "self_review": "evidence/w5/self_review.md",
                       "deferred": "evidence/w5/deferred.md", "change_request": "protocol/change_requests/2026-11-19_w5.md"},
        "independent_pass": "нет: все проверки этой итерации выполнены исполнителем W5",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_blindspot.delivery", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pytest", required=True, help="итог python -m pytest -q, например «312 passed»")
    ap.add_argument("--ci", required=True, help="итог python scripts/ci.py")
    ap.add_argument("--ci-command", default=CI_COMMAND, help="команда сборки, итог которой записан в --ci")
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args(argv)
    root = Path(args.root)
    report = first_delivery(root, args.pytest, args.ci, args.ci_command)
    # Справка вне сравниваемой части: с каким валидатором отчёт создан. Тест её не сверяет.
    report[RECORDED_WITH] = {"validator": VALIDATOR_VERSION,
                             "note": "версия валидатора на момент создания отчёта; в сравнение с пересчётом не входит"}
    write_json(root / "evidence" / "w5" / "first_delivery.json", report)
    print("evidence/w5/first_delivery.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
