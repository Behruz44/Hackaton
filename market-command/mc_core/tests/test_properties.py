"""Свойства ядра из раздела «Свои тесты» tasks/W3.md: семейства, перестановки, воспроизводимость, шум."""
from __future__ import annotations

import copy
import itertools
import random

import pytest

from mc_contracts.validate import validate
from mc_core import signatures
from mc_core.engine import run_case, verdict_of
from mc_core.files import dump
from mc_model import declared
from mc_model.scenario import build_input, example

from . import exhaustive
from .helpers import ALL_PUBLIC, REFUSALS, VECTORS, executed, records, reseal, summary, vector
from .inputs import DEFAULT_SEED, make_inputs, random_world, shifted, with_families

RESOLVED = "resolved_within_limits"


def fast(doc: dict, **kw) -> dict:
    return run_case(doc, check_input=False, self_check=False, **kw)


# ---------- добавление семейства не превращает отказ в определённый ответ ----------

def test_adding_family_never_turns_refusal_into_determinate_answer_on_generated_inputs():
    """Каждый вход решается с одним объявленным семейством и с двумя; истина при этом может оказаться вне меньшего набора."""
    changed = 0
    for _, doc, _ in make_inputs(300, DEFAULT_SEED + 1):
        both = summary(fast(doc))
        for family in declared.FAMILIES:
            one = summary(fast(with_families(doc, [family])))
            assert not (one[0] in REFUSALS and both[0] == RESOLVED), (family, one, both)
            if one[0] == RESOLVED and both[0] == RESOLVED:
                assert one[2] == both[2]              # определённые ответы не расходятся
            changed += one != both
    assert changed > 0                                # проверка не пустая: семейство меняет часть результатов


def test_adding_family_never_turns_refusal_into_determinate_answer_for_every_outcome_combination():
    """Полный перебор: одиночные исходы четырёх измерений x открыто/по запросу x бюджет (нет, 7).

    Тот же перебор с неоднозначными из-за шума исходами — python -m mc_core.tests.exhaustive (дольше минуты).
    """
    table = signatures.load_frozen()          # перебор сравнивает только fam_ces с объединением: линейное с ним совпадает
    assert signatures.union(table, ["fam_linear_conduct"]) == signatures.union(table, declared.FAMILIES)
    seen, violations = exhaustive.transitions(exhaustive.SINGLE, (None, 7.0))
    assert violations == []
    assert sum(seen.values()) == 3 ** 4 * 2 ** 4 * 2
    assert seen[("resolved_within_limits", "non_identifiable")] > 0       # перебор задел содержательные случаи
    assert seen[("model_rejected", "resolved_within_limits")] > 0


def test_engine_agrees_with_table_on_all_81_outcome_combinations():
    """Все измерения открыты, бюджет не ограничен: вердикт ядра на каждом из 81 сочетания исходов совпадает с тем,
    что следует из совместной таблицы без ядра. Один ответ — тот же ответ; разные ответы — R7; ни одной гипотезы — тревога.

    Вручную выводится одно: «не менялось» определяется только при четырёх flat. У каждой гипотезы «не менялось»
    с шоком есть гипотеза «изменилось», допускающая те же исходы и больше (например, hyp_cost_up u|u|df|df и
    hyp_cost_up_conduct_up_demand_up u|u|dfu|dfu), поэтому исключить все «изменилось» можно, только когда
    не двигалось ничего. Остальные числа сводки получены перебором таблицы и записаны как регрессия.
    """
    classes = exhaustive.classify_combinations()
    missed = []
    for combo, (kind, label) in classes.items():
        out = fast(exhaustive.pattern(combo, exhaustive.SINGLE, ALL_PUBLIC, None))
        got = summary(out)
        if kind == "answer":
            assert got == (RESOLVED, "protocol_complete", label), combo
        elif kind == "refusal":
            assert got == ("non_identifiable", "non_identifiable", None), combo
        elif got != ("model_rejected", "model_rejected", None):
            # Противоречие лежит в измерении, которое не информативно и не входит в M*: по D8 оно не кандидат
            # продолжения, ядро останавливается по R7 и тревоги не поднимает (evidence/w3/deferred.md, M26).
            assert got == ("non_identifiable", "non_identifiable", None) and len(executed(out)) == 3, combo
            missed.append(combo)
    assert len(missed) == 8
    unchanged = [combo for combo, (kind, label) in classes.items() if label == "conduct_unchanged"]
    assert unchanged == [("flat", "flat", "flat", "flat")]
    # по совместной таблице (ядро 0.4.0); по множествам отдельных переменных (ядро 0.3.0) было 41 / 34 / 6:
    # совместные исходы делают 28 сочетаний недостижимыми ни для одной гипотезы (тревога при таком наблюдении)
    assert exhaustive.summarize(classes) == {"combinations": 81, "determinate": 23,
                                             "by_answer": {"conduct_changed": 22, "conduct_unchanged": 1},
                                             "refusal": 24, "contradiction": 34}
    # каждую гипотезу «не менялось» с шоком покрывает гипотеза «изменилось»: её совместные исходы — подмножество
    from mc_core import joint
    rows = {h: set(joint.allowed(h, declared.FAMILIES)) for h in declared.HYPOTHESES}
    answer = {h: a["label"] for a in declared.QUESTION["answers"] for h in a["hypothesis_ids"]}
    for h in declared.HYPOTHESES:
        if answer[h] == "conduct_unchanged" and h != "hyp_none":
            assert any(answer[c] == "conduct_changed" and rows[h] <= rows[c] for c in declared.HYPOTHESES), h


@pytest.mark.parametrize("name", VECTORS)
def test_widening_given_implications_never_turns_refusal_into_determinate_answer(name):
    """Для входов с заданными гипотезами добавление семейства равносильно расширению множеств допустимых исходов."""
    doc = vector(name)
    base = summary(fast(doc))[0]
    hyps = [r for r in doc["records"] if r["type"] == "hypothesis"]
    for h in hyps:
        for index in range(len(h["implications"])):
            for extra in ("down", "flat", "up"):
                wide = copy.deepcopy(doc)
                rec = next(r for r in wide["records"] if r["id"] == h["id"])
                target = rec["implications"][index]
                if extra in target["predicted"]:
                    continue
                target["predicted"].append(extra)
                joint_rows = rec.get("joint_implications")
                if joint_rows:                   # D1: проекция совместных строк обязана равняться predicted
                    col = joint_rows["variables"].index(target["variable"])
                    added = [row[:col] + [extra] + row[col + 1:] for row in joint_rows["allowed"]]
                    joint_rows["allowed"] += [row for row in added if row not in joint_rows["allowed"]]
                for r in wide["records"]:
                    if r["type"] == "measurement":
                        r["discriminates"] = []          # заявленная разделимость относилась к прежним множествам
                    if r["type"] in ("measurement", "hypothesis"):
                        reseal(r)
                assert not (base in REFUSALS and summary(fast(wide))[0] == RESOLVED), (h["id"], index, extra)


# ---------- перестановка гипотез и измерений во входе не меняет результат ----------

def _permutation_cases():
    cases = [(name, vector(name)) for name in VECTORS]
    cases.append(("example_model", copy.deepcopy(example())))
    cases += [(name, doc) for name, doc, _ in make_inputs(12, DEFAULT_SEED + 2)]
    return cases


@pytest.mark.parametrize("name,doc", _permutation_cases(), ids=lambda v: v if isinstance(v, str) else "")
def test_permuting_input_records_gives_byte_identical_output(name, doc):
    want = dump(run_case(doc))
    for seed in range(6):
        shuffled = copy.deepcopy(doc)
        random.Random(seed).shuffle(shuffled["records"])
        assert dump(run_case(shuffled)) == want
    reverse = copy.deepcopy(doc)
    reverse["records"].reverse()
    assert dump(run_case(reverse)) == want


@pytest.mark.parametrize("name", VECTORS + ("example_model",))
def test_permuting_answers_and_their_hypotheses_keeps_records(name):
    doc = copy.deepcopy(example()) if name == "example_model" else vector(name)
    want = run_case(doc)
    for seed in range(4):
        rng = random.Random(seed)
        other = copy.deepcopy(doc)
        answers = other["case"]["questions"][0]["answers"]
        rng.shuffle(answers)
        for a in answers:
            rng.shuffle(a["hypothesis_ids"])
        got = run_case(other)
        assert got["records"] == want["records"] and got["stop_condition"] == want["stop_condition"]


def test_permuting_implications_keeps_verdict_and_states():
    doc = vector("base")
    want = run_case(doc)
    other = copy.deepcopy(doc)
    for r in other["records"]:
        if r["type"] == "hypothesis":
            r["implications"].reverse()
            reseal(r)
    got = run_case(other)
    assert summary(got) == summary(want) and executed(got) == executed(want)
    assert {h["id"]: h["state"] for h in records(got, "hypothesis").values()} == \
           {h["id"]: h["state"] for h in records(want, "hypothesis").values()}
    assert validate(got) == []


# ---------- два запуска дают побайтно одинаковый результат ----------

@pytest.mark.parametrize("name,doc", _permutation_cases(), ids=lambda v: v if isinstance(v, str) else "")
def test_two_runs_are_byte_identical_and_do_not_modify_input(name, doc):
    before = copy.deepcopy(doc)
    first, second = dump(run_case(doc)), dump(run_case(doc))
    assert first == second
    assert doc == before
    assert first.endswith("\n") and "NaN" not in first


# ---------- сдвиг меньше шума не меняет определённый ответ на противоположный ----------

def _two_hypothesis_noise_vector(value: float) -> dict:
    """Эталонный вход noise, сведённый к двум гипотезам с непересекающимися следствиями: издержки up против flat."""
    doc = vector("noise")
    doc["records"] = [r for r in doc["records"] if r["id"] not in ("hyp_cost_and_conduct", "hyp_conduct")]
    doc["case"]["questions"][0]["answers"] = [
        a for a in doc["case"]["questions"][0]["answers"] if a["label"] in ("cost_sufficient", "demand_driven")]
    for r in doc["records"]:
        if r["type"] == "measurement":
            r["discriminates"] = []
            reseal(r)
        if r["id"] == "obs_cost_a_oct":
            r["value"] = value
            reseal(r)
    return doc


def test_shift_smaller_than_noise_never_flips_answer_on_reference_noise_vector():
    """База 15000, порог 2%, шум 1.5%: перебор наблюдаемого изменения от −1% до 6% с шагом 0.125%."""
    grid = [x / 8.0 for x in range(-8, 49)]
    answers = {x: summary(run_case(_two_hypothesis_noise_vector(15000.0 + 150.0 * x)))[2] for x in grid}
    assert {"cost_sufficient", "demand_driven", None} == set(answers.values())    # есть оба ответа и отказ
    for x, y in itertools.combinations(grid, 2):
        if abs(x - y) <= 1.5 and answers[x] and answers[y]:
            assert answers[x] == answers[y], (x, y)
    # проверка содержательна: сдвиг больше двух полуширин шума ответ меняет
    assert answers[0.25] == "demand_driven" and answers[4.0] == "cost_sufficient"


def _noisy_pair(rng: random.Random, world: dict, factor: float):
    """Два входа одного мира: истинные значения и значения со сдвигом меньше объявленной полуширины шума."""
    values = declared.observables(world["family"], world["params"], world["shocks"])
    noise = {m["id"]: factor * m["dead_zone"] for m in declared.MEASUREMENTS}
    moved = {}
    for m in declared.MEASUREMENTS:
        v0, v1 = values[m["variable"]]
        moved[m["variable"]] = (v0, shifted(m, v0, v1, rng.uniform(-0.95, 0.95) * noise[m["id"]]))
    return (copy.deepcopy(build_input("n", values, ALL_PUBLIC, noise, None)),
            copy.deepcopy(build_input("n", moved, ALL_PUBLIC, noise, None)))


def test_shift_smaller_than_noise_never_flips_answer_in_declared_model():
    rng = random.Random(DEFAULT_SEED + 3)
    both_determinate = outcome_changed = 0
    for i in range(300):
        if i % 3 == 0:      # мир у порога: изменение цены при шоке спроса около 1% в ту или другую сторону
            sign = rng.choice(("up", "down"))
            world = {"family": "fam_linear_conduct", "hypothesis": f"hyp_demand_{sign}",
                     "params": {"a": 100.0, "b": 1.0, "c": 30.0, "theta": 0.05},
                     "shocks": {f"demand_{sign}": rng.uniform(0.05, 0.10)}}
            world["true_answer"] = declared.true_answer(world["shocks"])
        else:
            world = random_world(rng)
        a, b = (fast(doc) for doc in _noisy_pair(rng, world, rng.choice((0.25, 0.5, 1.0, 2.0))))
        for out in (a, b):
            status, _, answer = summary(out)
            assert status != "model_rejected"
            if status == RESOLVED:
                assert answer == world["true_answer"]
        if summary(a)[0] == RESOLVED and summary(b)[0] == RESOLVED:
            both_determinate += 1
            assert summary(a)[2] == summary(b)[2]
        labels = lambda out: {mid: tuple(m["outcome"]["labels"]) for mid, m in records(out, "measurement").items() if m["outcome"]}
        outcome_changed += labels(a) != labels(b)
    assert both_determinate >= 20 and outcome_changed >= 20        # проверка не пустая
