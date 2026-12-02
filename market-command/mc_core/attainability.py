"""Достижимость ответа (mc_contracts/README.md, определения перед таблицей R1–R7, валидатор 0.2.5).

Ответ достижим, если существует сочетание исходов ещё возможных измерений, при котором все неисключённые
гипотезы вопроса, согласованные с этим сочетанием, дают один ответ. Ещё возможные измерения:
невыполненные знаковые — любой исход из объявленных, при любой доступности и стоимости; выполненные с
неоднозначным из-за шума исходом — один из полученных исходов. Сочетание, с которым не согласуется ни
одна гипотеза, ответа не даёт: это противоречие, а не ответ.

Реализовано по тексту README независимо от кода валидатора. Модуль не знает ни о бюджете, ни о
доступности: он отвечает только на вопрос, может ли ответ определиться в принципе, и при каких исходах.

Условие — набор «измерение = исход» по части измерений. Условие достаточно, если все гипотезы,
согласованные с ним, дают один ответ и хотя бы одна из них согласуется с каким-нибудь исходом каждого
из остальных измерений (то есть условие продолжается до полного сочетания без противоречия).
Условие минимально, если никакая его часть не достаточна. Ответ достижим тогда и только тогда, когда
есть хотя бы одно достаточное условие.
"""
from __future__ import annotations

from itertools import combinations, product

MAX_MEASUREMENTS_FOR_CONDITIONS = 8      # при большем числе оставшихся измерений условия не перечисляются


def attainable(options: dict, sets: dict, answers: dict) -> bool:
    """Есть ли полное сочетание исходов, при котором согласованные гипотезы существуют и дают один ответ.

    options  {измерение: возможные исходы}
    sets     {гипотеза: {измерение: множество допустимых исходов}} — только неисключённые гипотезы вопроса
    answers  {гипотеза: метка ответа}
    """
    order = sorted(options)

    def search(i: int, alive: list) -> bool:
        if not alive:
            return False
        if i == len(order):
            return len({answers[h] for h in alive}) == 1
        m = order[i]
        return any(search(i + 1, [h for h in alive if o in sets[h][m]]) for o in options[m])

    return search(0, sorted(sets))


def minimal_conditions(options: dict, sets: dict, answers: dict) -> list | None:
    """Минимальные достаточные условия: [(((измерение, исход), ...), ответ), ...] в детерминированном порядке.

    None — условия не перечислялись: оставшихся измерений больше MAX_MEASUREMENTS_FOR_CONDITIONS.
    """
    order = sorted(options)
    if len(order) > MAX_MEASUREMENTS_FOR_CONDITIONS:
        return None
    found: list = []
    for size in range(1, len(order) + 1):
        for subset in combinations(order, size):
            rest = [m for m in order if m not in subset]
            for outcomes in product(*(options[m] for m in subset)):
                condition = tuple(zip(subset, outcomes))
                if any(set(smaller) <= set(condition) for smaller, _ in found):
                    continue                                  # часть этого условия уже достаточна
                alive = [h for h in sorted(sets) if all(o in sets[h][m] for m, o in condition)]
                if not alive or len({answers[h] for h in alive}) != 1:
                    continue
                if any(all(sets[h][m] & set(options[m]) for m in rest) for h in alive):
                    found.append((condition, answers[alive[0]]))
    return found


def analyse(options: dict, sets: dict, answers: dict) -> dict:
    """Достижимость и то, что из неё выводится для текста вердикта.

    attainable  достижим ли ответ
    conditions  минимальные достаточные условия или None, если они не перечислялись
    necessary   измерения, входящие в каждое минимальное условие: без любого из них ответ недостижим
    useful      измерения, входящие хотя бы в одно минимальное условие
    answers     ответы, которые могут определиться
    """
    can = attainable(options, sets, answers)
    conditions = minimal_conditions(options, sets, answers) if can else []
    if conditions is None:
        return {"attainable": can, "conditions": None, "necessary": None, "useful": None, "answers": None}
    if bool(conditions) != can:
        raise AssertionError("перебор полных сочетаний и перебор условий дали разный ответ о достижимости")
    supports = [{m for m, _ in condition} for condition, _ in conditions]
    return {
        "attainable": can, "conditions": conditions,
        "necessary": sorted(set.intersection(*supports)) if supports else [],
        "useful": sorted(set.union(*supports)) if supports else [],
        "answers": sorted({answer for _, answer in conditions}),
    }


def describe(conditions: list | None, limit: int = 12) -> str:
    """Условия словами: «измерение = исход и измерение = исход → ответ; ...»."""
    if conditions is None:
        return "перечень сочетаний исходов не выводился: оставшихся измерений слишком много"
    shown = ["{} → {}".format(" и ".join(f"{m} = {o}" for m, o in condition), answer)
             for condition, answer in conditions[:limit]]
    tail = "; остальные сочетания не перечислены" if len(conditions) > limit else ""
    return "; ".join(shown) + tail
