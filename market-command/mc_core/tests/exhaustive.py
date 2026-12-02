"""Полный перебор по объявленной модели: 81 сочетание исходов и свойство о добавлении семейства.

    python -m mc_core.tests.exhaustive            # перебор для свойства о семействах, включая неоднозначные из-за шума исходы

Сочетания исходов. Для каждого из 3 ** 4 сочетаний одиночных исходов четырёх объявленных измерений по таблице
следствий (объединение семейств) определяется, какие гипотезы с ним согласуются: один ответ, разные ответы
(отказ: объявленными измерениями вопрос неразрешим) или ни одной гипотезы (противоречие).

Свойство о семействах. Перебираются: множество исходов каждого из четырёх объявленных измерений, доступность
каждого измерения (открыто или по запросу) и бюджет. Каждый вход решается с одним семейством fam_ces и с двумя
объявленными семействами (таблица линейного семейства совпадает с объединением, это проверяет тест).
Стоимости измерений — объявленные по умолчанию; для других стоимостей перебор ничего не утверждает.
"""
from __future__ import annotations

import collections
import copy
import itertools

from mc_core import joint, signatures
from mc_core.engine import run_case, verdict_of
from mc_model import declared
from mc_model.scenario import build_input

from .inputs import with_families

REFUSALS = ("insufficient_evidence", "non_identifiable")
RESOLVED = "resolved_within_limits"
# множество исходов -> (наблюдаемое изменение, полуширина шума), обе величины в долях dead_zone
SINGLE = {"down": (-5.0, 0.0), "flat": (0.0, 0.0), "up": (5.0, 0.0)}
NOISY = {"down+flat": (-1.5, 1.0), "flat+up": (1.5, 1.0), "down+flat+up": (0.0, 3.0)}


def pattern(combo: tuple, outcome_sets: dict, availability: dict, budget) -> dict:
    """Вход, в котором каждое объявленное измерение даёт множество исходов combo[i] из outcome_sets."""
    observed, noise = {}, {}
    for m, key in zip(declared.MEASUREMENTS, combo):
        shift, half = (x * m["dead_zone"] for x in outcome_sets[key])
        observed[m["variable"]] = (100.0, 100.0 + shift) if m["change"] == "pct_change" else (0.5, 0.5 + shift)
        noise[m["id"]] = half
    return copy.deepcopy(build_input("x", observed, availability, noise, budget))


def classify_combinations(families=declared.FAMILIES) -> dict:
    """Что даёт каждое из 81 сочетания одиночных исходов по совместной таблице следствий (без ядра).

    Возвращает {сочетание: ("answer", метка) | ("refusal", None) | ("contradiction", None)};
    сочетание — кортеж исходов в порядке declared.MEASUREMENTS.
    """
    # контракты 0.3.0: согласованность по совместным исходам (mc_core/joint_table.json), а не по множествам
    # отдельных переменных; одиночные исходы всех четырёх измерений — это одна строка совместной таблицы
    rows = {h: {tuple(r) for r in joint.allowed(h, families)} for h in declared.HYPOTHESES}
    answer = {h: a["label"] for a in declared.QUESTION["answers"] for h in a["hypothesis_ids"]}
    out = {}
    for combo in itertools.product(signatures.LABELS, repeat=len(signatures.VARIABLES)):
        fit = [h for h, allowed in rows.items() if combo in allowed]
        labels = {answer[h] for h in fit}
        out[combo] = ("contradiction", None) if not fit else ("answer", labels.pop()) if len(labels) == 1 else ("refusal", None)
    return out


def summarize(classes: dict) -> dict:
    """Сводка по 81 сочетанию: сколько определённых ответов (и каких), отказов и противоречий."""
    counts = collections.Counter(kind if kind != "answer" else f"answer:{label}" for kind, label in classes.values())
    return {"combinations": len(classes), "determinate": sum(n for k, n in counts.items() if k.startswith("answer:")),
            "by_answer": {k.split(":", 1)[1]: n for k, n in sorted(counts.items()) if k.startswith("answer:")},
            "refusal": counts["refusal"], "contradiction": counts["contradiction"]}


def transitions(outcome_sets: dict, budgets) -> tuple[collections.Counter, list]:
    """Счётчик пар (статус при одном семействе, статус при двух) и список нарушений свойства."""
    ids = [m["id"] for m in declared.MEASUREMENTS]
    seen, violations = collections.Counter(), []
    for combo in itertools.product(outcome_sets, repeat=len(ids)):
        for availability in itertools.product(("available_public", "requires_request"), repeat=len(ids)):
            for budget in budgets:
                doc = pattern(combo, outcome_sets, dict(zip(ids, availability)), budget)
                both = verdict_of(run_case(doc, check_input=False, self_check=False))["status"]
                one = verdict_of(run_case(with_families(doc, ["fam_ces"]), check_input=False, self_check=False))["status"]
                seen[(one, both)] += 1
                if one in REFUSALS and both == RESOLVED:
                    violations.append((combo, availability, budget))
    return seen, violations


def main() -> int:
    seen, violations = transitions({**SINGLE, **NOISY}, (None, 7.0))
    for (one, both), count in sorted(seen.items()):
        print(f"{count:6d}  fam_ces: {one:24s} оба семейства: {both}")
    print(f"случаев {sum(seen.values())}, нарушений {len(violations)}")
    for item in violations[:10]:
        print("нарушение:", item)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
