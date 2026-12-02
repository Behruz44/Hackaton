"""Мутационная проверка тестов PROOF ENGINE: испорченное правило обязано ронять хотя бы один тест.

    python mc_proof/tests/mutation_check.py [--out evidence/w4/mutation_check.json]

Каждая правка из MUTANTS вносится в копию репозитория во временном каталоге; там запускается
`pytest -x mc_proof`. Правка «убита», если тесты упали. Рабочее дерево не меняется. В сборку и в pytest
этот файл не входит: прогон занимает несколько минут и запускается вручную перед запросом на слияние.

Что это показывает: перечисленные правки не проходят незамеченными. Чего не показывает: что список правок
полон, и что тесты ловят ошибки, которых в списке нет.
Код возврата 0, если каждая правка применилась и убита.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Тесты, которые убили бы любую правку сами по себе (хеши фиксации правил, список правок в отчёте),
# в мутационном прогоне сняты.
DESELECT = ("mc_proof/tests/test_defects_wave3.py::test_rules_are_the_ones_frozen_before_the_new_variants",
            "mc_proof/tests/test_evidence.py::test_mutation_report_matches_the_current_list_of_mutants",
            "mc_proof/tests/test_evidence.py::test_wave3_delivery_hashes_match_the_files")

# (файл в mc_proof/, исходная строка, замена, что испорчено); исходная строка обязана встречаться ровно один раз
MUTANTS = [
    ("axes.py", 'if o["epistemic_status"] != "observed")', "if False)", "DQ-1 выключено"),
    ("axes.py", 'if len(units) > 1 else Finding(DQ, "DQ-2"', 'if False else Finding(DQ, "DQ-2"', "DQ-2 выключено"),
    ("axes.py", 'if o["available_at"] > stated)', 'if o["available_at"] > "9999")', "DQ-3 выключено"),
    ("axes.py", 'if o["available_at"] > stated)', 'if o["available_at"] >= stated)', "DQ-3: равенство времени считается опозданием"),
    ("axes.py", 'if ctx.base["value"] <= 0', 'if ctx.base["value"] < 0', "DQ-4: нулевая база допущена"),
    ("axes.py", 'if canon_unit(formal["unit"]) != canon_unit(ctx.calc_unit):', "if False:", "FC-3 выключено"),
    ("axes.py", "    if not well_formed(formal):\n", "    if False:\n", "FC-4 выключено"),
    ("axes.py", "return abs(x - v) <= tol", "return abs(x - v) < tol", "FC-5: eq строгое"),
    ("axes.py", "return x <= v + tol", "return x <= v", "FC-5: le без допуска"),
    ("axes.py", "return x >= v - tol", "return x >= v", "FC-5: ge без допуска"),
    ("axes.py", "return lo - tol <= x <= hi + tol", "return lo <= x <= hi", "FC-5: in без допуска"),
    ("axes.py", "    if sampled or uncertain:\n", "    if sampled:\n", "SS-2: неопределённость не учитывается"),
    ("axes.py", "    if sampled or uncertain:\n", "    if uncertain:\n", "SS-2: выборка не учитывается"),
    ("axes.py", '    if claim["hypothesis_ids"]:\n', "    if False:\n", "CI-2 выключено"),
    ("axes.py", "    if hits:\n", "    if False:\n", "CI-3 выключено"),
    ("axes.py", 'if others and axes[FC]["result"] == FAIL and value_verdict is False:', 'if others and axes[FC]["result"] == FAIL:',
     "ST-3: опровержение без сравнения значения"),
    ("axes.py", 'if others and axes[FC]["result"] == FAIL and value_verdict is False:', 'if axes[FC]["result"] == FAIL and value_verdict is False:',
     "ST-3: опровержение при нечистых осях"),
    ("axes.py", 'if others and axes[FC]["result"] == PASS:', 'if axes[FC]["result"] == PASS:', "ST-2: поддержка при нечистых осях"),
    ("axes.py", "max(rated, key=_RANK.__getitem__)", "min(rated, key=_RANK.__getitem__)", "сведение оси: лучший результат вместо худшего"),
    ("axes.py", "_RANK = {FAIL: 3, NOT_ASSESSED: 2, PASS: 1, NOT_APPLICABLE: 0}", "_RANK = {FAIL: 3, NOT_ASSESSED: 0, PASS: 1, NOT_APPLICABLE: 2}",
     "сведение оси: not_assessed слабее pass"),
    ("axes.py", "return PERCENTAGE_POINT if canon_unit(input_unit) in (PERCENT, PERCENTAGE_POINT) else",
     "return PERCENT if canon_unit(input_unit) in (PERCENT, PERCENTAGE_POINT) else", "разность процентов объявлена процентом"),
    # область утверждения (контракт 0.3.0, C1): mc_proof/scope.py, правила CM-1..CM-5, SA-2/SA-3, SEL-3/SEL-4
    ("axes.py", "    if not real:\n", "    if real:\n", "SA-1/SA-2 перепутаны"),
    ("axes.py", "    if foreign:\n", "    if False:\n", "SA-3: несовпадение с доверенной передачей допущено"),
    ("axes.py", "    if scope is None:\n        return [Finding(CM, \"CM-1\"", "    if False:\n        return [Finding(CM, \"CM-1\"",
     "CM-1: утверждение без области не останавливает"),
    ("axes.py", "        if missing:\n            lost = sum(sc.days(g) for g in missing)\n            out.append(Finding(CM, rule, FAIL,",
     "        if False:\n            lost = sum(sc.days(g) for g in missing)\n            out.append(Finding(CM, rule, FAIL,",
     "CM-3/CM-4: непокрытые дни не дают fail"),
    ("scope.py", '    if obs["variable"] != scope["variable"]:', "    if False:", "область: переменная не сверяется"),
    ("scope.py", '    if scope["product"] is not None and obs["entity"]["product"] != scope["product"]:', "    if False:",
     "область: товар не сверяется"),
    ("scope.py", '    if obs["entity"]["region"] not in scope["regions"]:', "    if False:", "область: регион не сверяется"),
    ("scope.py", '    return _d(outer["start"]) <= _d(inner["start"]) and _d(inner["end"]) <= _d(outer["end"])',
     '    return _d(outer["start"]) <= _d(inner["start"])', "область: конец периода наблюдения не сверяется"),
    ("scope.py", '    return _d(outer["start"]) <= _d(inner["start"]) and _d(inner["end"]) <= _d(outer["end"])',
     '    return overlap(inner, outer)', "область: пересечения периодов достаточно"),
    ("scope.py", "    if cursor <= end:\n", "    if False:\n", "покрытие: хвост периода не проверяется"),
    ("scope.py", "        if start > cursor:\n", "        if False:\n", "покрытие: дыры внутри периода не проверяются"),
    ("scope.py", "        return self.covered and len(self.current) == 1 and len(self.base) == 1",
     "        return self.covered and len(self.current) >= 1 and len(self.base) >= 1", "CM-5: несколько наблюдений в периоде допущены"),
    ("scope.py", "    if scope[\"base_period\"] is None:\n        out.append", "    if False:\n        out.append", "CM-2: база не обязательна"),
    ("scope.py", "        elif not why and inside(seen, base):\n            sel.base.append(obs)",
     "        elif not why:\n            sel.base.append(obs)", "SEL-3: в базу берётся наблюдение вне базового периода"),
    ("engine.py", "        ctx.base, ctx.current = sel.base[0], sel.current[0]", "        ctx.base, ctx.current = sel.current[0], sel.base[0]",
     "SEL-4: роли переставлены"),
    ("engine.py", "    elif not sel.covered:\n", "    elif False:\n", "SEL-3: неполное покрытие не останавливает подбор"),
    ("engine.py", 'heads = [o for o in observations if o["id"] not in replaced]', "heads = list(observations)", "SEL-1 выключено"),
    ("engine.py", '    if len(claim["readings"]) >= 2:                                               # ST-1',
     '    if len(claim["readings"]) > 2:                                               # ST-1', "ST-1: два прочтения не считаются неоднозначностью"),
    ("engine.py", '"epistemic_status": "computed" if status == ax.SUPPORTED else "unverified"', '"epistemic_status": "computed"',
     "UPD-2: опровергнутое утверждение получает computed"),
    ("engine.py", "    if status in (ax.SUPPORTED, ax.REFUTED):", "    if status in (ax.SUPPORTED,):", "UPD-2 не применяется"),
    ("engine.py", "    if status in (ax.SUPPORTED, ax.REFUTED):", "    if calc_rec is not None:", "UPD-3: утверждение меняется без определённого вердикта"),
    ("engine.py", "    if ctx.base is not None and not ctx.calc_blockers:", "    if ctx.base is not None:", "запрет расчёта снят"),
    ("engine.py", "        if as_of is not None and as_of < floor:", "        if False:", "as_of раньше входа допущен"),
    ("engine.py", 'return max([claim["stated_at"], *(o["retrieved_at"] for o in observations)])', 'return claim["stated_at"]',
     "as_of не учитывает время получения наблюдений"),
    ("engine.py", '    if claim["stated_by"]["kind"] == "system":', "    if False:", "системные утверждения не пропускаются"),
    ("engine.py", '    if claim["id"] in judged:', "    if False:", "утверждение с вердиктом проверяется повторно"),
    ("engine.py", "    if self_check:\n", "    if False:\n", "самопроверка выхода выключена"),
    ("engine.py", 'data_basis = "mixed" if len(flags) == 2 else "synthetic" if True in flags else "real"', 'data_basis = "synthetic"',
     "data_basis всегда synthetic"),
    ("defects_run.py", '[events, n], {"alpha": ALPHA})', '[events, n], {"alpha": 0.1})', "отчёт: граница с другим alpha"),
    ("defects_run.py", '"supported_within_limits": sum(r["status"] == SUPPORTED for r in rows),', '"supported_within_limits": 0,',
     "отчёт: пропуски обнулены"),
    ("defects.py", '            variant = variants[i % len(variants)]\n            case = f"{slug}_{i:03d}"',
     '            variant = variants[0]\n            case = f"{slug}_{i:03d}"', "генератор: только первый вариант каждого класса"),
    ("defects.py", "    if abs(right - formal[\"value\"]) <= 10 * formal[\"tolerance\"]:\n        raise Resample(s.case)\n", "",
     "генератор: не проверяет, что подложенное число расходится с верным"),
]


def run_mutant(work: Path, name: str, old: str, new: str) -> tuple[bool, bool]:
    """(применилась ли правка, упали ли тесты)."""
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "ci"))
    target = work / "mc_proof" / name
    text = target.read_text(encoding="utf-8")
    if text.count(old) != 1:
        return False, False
    target.write_text(text.replace(old, new), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "mc_proof",
                           *(arg for item in DESELECT for arg in ("--deselect", item))],
                          cwd=work, capture_output=True, text=True)
    return True, proc.returncode != 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Мутационная проверка тестов PROOF ENGINE")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for name, old, new, label in MUTANTS:
            applied, killed = run_mutant(Path(tmp) / "repo", name, old, new)
            results.append({"file": f"mc_proof/{name}", "mutation": label, "applied": applied, "killed": killed})
            print(f"{'убита ' if killed else 'НЕ ПРИМЕНЕНА' if not applied else 'ВЫЖИЛА'}: {name}: {label}")
    survived = [r["mutation"] for r in results if r["applied"] and not r["killed"]]
    not_applied = [r["mutation"] for r in results if not r["applied"]]
    summary = {
        "command": "python mc_proof/tests/mutation_check.py --out evidence/w4/mutation_check.json",
        "what": "каждая правка вносится в копию репозитория; правка убита, если pytest -x mc_proof завершился с ошибкой",
        "deselected": list(DESELECT),
        "mutants": len(results), "killed": sum(r["killed"] for r in results), "survived": survived, "not_applied": not_applied,
        "limits": "список правок составлен автором кода и не полон; правки вне списка этой проверкой не охвачены",
        "results": results,
    }
    if args.out:
        Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"правок {summary['mutants']}, убито {summary['killed']}, выжило {len(survived)}, не применено {len(not_applied)}")
    return 0 if not survived and not not_applied else 1


if __name__ == "__main__":
    raise SystemExit(main())
