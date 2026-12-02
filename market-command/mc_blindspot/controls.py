"""Отрицательные контроли и точный перебор BLINDSPOT.

    python -m mc_blindspot.controls [--out-dir <каталог>]        # по умолчанию evidence/w5

Проверяемая процедура — семейство из двух прогонов: первая проверка и, после отказа, одна повторная
(новая выборка той же совокупности по новому протоколу), обе на уровне alpha / 2.

Создаёт два файла:
    negative_controls.json  нарушения, обнаружимые протоколом (четыре вида), и нарушения правила семейства S2
                            (один вид: BLINDSPOT отказывается выдавать вердикт), по CASES_PER_KIND случаев;
                            чувствительность к ошибающейся эталонной процедуре, которую протокол не
                            обнаруживает (REALIZATIONS реализаций на сценарий);
    exact_error.json        точный перебор вероятности неверного определённого вердикта при выполненных
                            предпосылках по всем значениям числа пропусков M: для отдельного прогона и для
                            процедуры из двух прогонов целиком.

Нарушение предпосылки не обязано давать неверный вывод на каждой реализации. Проверяется другое:
нарушение обнаружено и гарантия отозвана. Все случаи порождаются детерминированно из зерна MASTER.
Каждое число в отчётах — счётчик случаев либо значение функции реестра (запись с function, inputs, output).
В реестре нет сложения и умножения, поэтому составные вероятности собраны цепочкой вызовов difference и
ratio: a + b = a - (0 - b), a * b = a / (1 / b).
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from mc_contracts import calc
from mc_contracts.validate import validate

from . import VERSION, protocol
from .synthetic import (det_bytes, det_hex, det_int, det_uniform, honest_protocol, labelled, log_from, make_ids,
                        make_input, next_run_input)
from .verdict import (DEFINITE, FAMILY_COUNTED, NEW_SAMPLE, FamilyRuleError, build_output, evaluate, registry,
                      stat_status, verdicts)
from .verify_protocol import ROOT, check_documents

MASTER = "mc_blindspot.controls/2"
CONFIDENCE_ALPHA = 0.05
CASES_PER_KIND = 60
REALIZATIONS = 500
ALPHA = 0.05
FAMILY = 2                                    # первая проверка и одна повторная после отказа
DEMO = {"N0": 9500, "T1": 100, "tau": 0.2, "alpha": ALPHA}
DEMO_RUNS = (300, 1255)                       # объёмы первого и повторного прогона демонстрации
FIRST_DAY, SECOND_DAY = "2026-11-10", "2026-11-14"

# Вид нарушения -> (предпосылка, которая обязана получить violated; варианты нарушения).
KINDS = {
    "sample_mismatch": ("sample_matches_committed_draw", (
        "one_record_replaced", "several_records_replaced", "middle_record_dropped",
        "extra_record_added", "last_n_instead_of_first", "drawn_with_other_seed")),
    "frame_changed_after_seed": ("frame_committed_before_seed", (
        "frame_file_edited", "recommit_after_seed", "commit_logged_after_seed", "seed_issued_for_other_frame")),
    "n_changed_after_results": ("fixed_n_no_interim_looks", (
        "n_increased_after_look", "n_decreased_after_look", "n_first_fixed_after_look")),
    "multiple_looks": ("fixed_n_no_interim_looks", (
        "interim_then_final", "two_interim_then_final", "final_viewed_twice")),
}
# Нарушения правила семейства S2: их видно не из протокола прогона, а из учёта прежних прогонов.
FAMILY_KIND = "family_rule_s2"
FAMILY_VARIANTS = (
    "first_run_spent_level_repeat_design_two",   # первый прогон с family_size = 1, повторный объявил 2
    "first_run_spent_level_repeat_design_one",   # первый прогон с family_size = 1, повторный объявил 1
    "third_run_without_recount",                 # два прогона на alpha / 2, третий без пересчёта семейства
    "repeat_run_with_other_alpha",               # повторный прогон объявил другой alpha
)
OTHER_ALPHA = 0.1
KIND_TEXT = {
    "sample_mismatch": "выборка не совпадает с жребием",
    "frame_changed_after_seed": "список изменён после зерна",
    "n_changed_after_results": "объём изменён после результатов",
    "multiple_looks": "несколько просмотров при фиксированном объёме",
    FAMILY_KIND: "новый вердикт нарушил бы правило S2: уровень семейства израсходован прежними прогонами либо "
                 "у нового прогона другой alpha",
}


def registry_call(name: str, inputs: list, params: dict | None = None) -> dict:
    """Число отчёта как вызов функции реестра: по записи его можно пересчитать."""
    return {"function": {"name": name, "version": calc.VERSION}, "inputs": list(inputs),
            "params": dict(params or {}), "output": registry(name, inputs, params)}


def bound(events: int, trials: int) -> dict:
    """Односторонняя верхняя граница Клоппера–Пирсона для доли events / trials.

    Граница обязана быть строго выше точечной доли (кроме events = trials, где она равна единице).
    Нарушение означает, что функция реестра выродилась в точечную долю, как было до реестра 0.2.2
    при больших n; тогда отчёт не строится вовсе, а не выдаёт такое число за границу.
    """
    call = registry_call("clopper_pearson_upper", [events, trials], {"alpha": CONFIDENCE_ALPHA})
    if events < trials and not call["output"] > registry("ratio", [events, trials]):
        raise RuntimeError(f"граница реестра для {events} из {trials} не выше точечной доли: {call['output']}")
    return call


# ---------- корректный протокол: точный перебор ----------

def decision_sets(N0: int, n: int, m_star: int, alpha: float, family_size: int) -> dict:
    """Множества k, дающих поддержку и опровержение, тем же правилом, что и вердикт.

    Для k от 0 до m* + 2 p-значения считает реестр. При k > m* + 1 результат известен без счёта: в выборке
    не может быть больше пропусков, чем в совокупности, поэтому P(K <= k | M = m* + 1) = 1 и
    P(K >= k | M = m*) = 0, то есть статус — refuted. Это сверяется вызовом реестра на двух значениях:
    k = m* + 2 и k = n.
    """
    def status(k):
        return stat_status(registry("hypergeom_support_pvalue", [N0, n, k, m_star]),
                           registry("hypergeom_refute_pvalue", [N0, n, k, m_star]), alpha, family_size)

    exact_to = min(n, m_star + 2)
    by_k = [status(k) for k in range(exact_to + 1)]
    if n > exact_to:
        if by_k[exact_to] != "refuted" or status(n) != "refuted":
            raise RuntimeError("при k > m* + 1 ожидался статус refuted: правило вердикта изменилось")
        by_k += ["refuted"] * (n - exact_to)
    support = [k for k, s in enumerate(by_k) if s == "supported_within_limits"]
    refute = [k for k, s in enumerate(by_k) if s == "refuted"]
    # Перебор по M ниже опирается на то, что поддержка — начальный отрезок k, опровержение — конечный.
    if support != list(range(len(support))) or refute != list(range(n + 1 - len(refute), n + 1)):
        raise RuntimeError("множества решений не являются отрезками: перебор хвостами неприменим")
    return {
        "values_of_k": n + 1,
        "k_evaluated_by_registry": exact_to + 1 + (1 if n > exact_to else 0),
        "support_if_k_at_most": support[-1] if support else None,
        "refute_if_k_at_least": refute[0] if refute else None,
        "support_values_of_k": len(support),
        "refute_values_of_k": len(refute),
    }


def _tail_calls(N0: int, n: int, sets: dict, m_star: int, m: int) -> tuple:
    """Вызовы реестра для вероятностей (неверного, верного) определённого вердикта одного прогона при M = m.

    P(K <= k | M) = hypergeom_support_pvalue([N0, n, k, M - 1]); P(K >= k | M) = hypergeom_refute_pvalue([N0, n, k, M]).
    None — событие пусто: ни при одном k такой вердикт не выдаётся.
    """
    k_support, k_refute = sets["support_if_k_at_most"], sets["refute_if_k_at_least"]
    if k_support is None:
        support = None
    elif m == 0:          # при M = 0 в выборке всегда K = 0: достоверное событие, записанное как P(K >= 0 | M = 0)
        support = ("hypergeom_refute_pvalue", [N0, n, 0, 0])
    else:
        support = ("hypergeom_support_pvalue", [N0, n, k_support, m - 1])
    refute = None if k_refute is None else ("hypergeom_refute_pvalue", [N0, n, k_refute, m])
    return (refute, support) if m <= m_star else (support, refute)


def exact_error(N0: int, T1: int, tau: float, alpha: float, family_size: int, n: int) -> dict:
    """Один прогон: вероятность неверного определённого вердикта при каждом M от 0 до N0 и её максимум.

    Неверный вердикт: refuted при M <= m* (утверждение верно) либо supported_within_limits при M > m*.
    """
    level = alpha / family_size
    m_star_call = registry_call("fnr_threshold_count", [T1], {"tau": tau})
    m_star = m_star_call["output"]
    sets = decision_sets(N0, n, m_star, alpha, family_size)

    def wrong(m):
        call = _tail_calls(N0, n, sets, m_star, m)[0]
        return None if call is None else registry_call(*call)

    def worst(ms):
        best = None
        for m in ms:
            c = wrong(m)
            if c is not None and (best is None or c["output"] > best[1]["output"]):
                best = (m, c)
        return best

    def side(found, ms, status, impossible):
        doc = {"M_from": ms[0], "M_to": ms[1], "values_of_M": max(0, ms[1] - ms[0] + 1), "wrong_status": status}
        if found is None:
            doc.update(wrong_verdict_possible=False, note=impossible, argmax_M=None, max_probability=None)
        else:
            doc.update(wrong_verdict_possible=True, argmax_M=found[0], max_probability=found[1])
        return doc

    true_side = worst(range(0, min(m_star, N0) + 1))
    false_side = worst(range(m_star + 1, N0 + 1))
    sides = [s for s in (true_side, false_side) if s is not None]
    top = max(sides, key=lambda s: s[1]["output"]) if sides else None
    probes = sorted({m for m in (0, 1, 5, 10, 20, m_star - 1, m_star, m_star + 1, m_star + 2, 30, 40, 50, 100,
                                 500, 1000, N0) if 0 <= m <= N0})
    return {
        "design": {"N0": N0, "T1": T1, "tau": tau, "alpha": alpha, "family_size": family_size, "n": n},
        "m_star": m_star_call,
        "decision_sets": sets,
        "values_of_M_enumerated": N0 + 1,
        "claim_true": side(true_side, (0, min(m_star, N0)), "refuted", "ни при одном k опровержение не выдаётся"),
        "claim_false": side(false_side, (m_star + 1, N0), "supported_within_limits",
                            "ни при одном k поддержка не выдаётся: объём мал для поддержки"),
        "max_wrong_definite": None if top is None else {"argmax_M": top[0], "probability": top[1]},
        "max_not_above_level": top is None or top[1]["output"] <= level,
        "selected_M": [{"M": m, "wrong_status": "refuted" if m <= m_star else "supported_within_limits",
                        "probability": wrong(m)} for m in probes],
    }


class _Chain:
    """Арифметика вероятностей вызовами реестра; при sink шаги записываются для отчёта."""

    def __init__(self, sink: list | None = None):
        self.sink = sink

    def call(self, name: str, fn: str, inputs: list, cached: bool = False):
        out = registry(fn, inputs) if cached else calc.compute(fn, calc.VERSION, list(inputs), {})
        if self.sink is not None:
            self.sink.append({"name": name, "function": {"name": fn, "version": calc.VERSION},
                              "inputs": list(inputs), "params": {}, "output": out})
        return out

    def tail(self, name: str, call):
        if call is None:
            if self.sink is not None:
                self.sink.append({"name": name, "empty_event": "ни при одном k такой вердикт не выдаётся", "output": 0})
            return 0
        return self.call(name, call[0], call[1], cached=True)

    def minus(self, name: str, a, b):
        return self.call(name, "difference", [a, b])

    def plus(self, name: str, a, b):
        return self.call(name, "difference", [a, self.call(name + "_negated_term", "difference", [0, b])])

    def times(self, name: str, a, b):
        if a == 0 or b == 0:
            return self.call(name, "ratio", [0, 1])
        return self.call(name, "ratio", [a, self.call(name + "_inverse_factor", "ratio", [1, b])])


def family_model(N0: int, T1: int, tau: float, alpha: float, runs: list[dict]) -> dict:
    """Процедура из нескольких прогонов: вероятность неверного определённого вердикта при заданном M.

    runs — список {"n", "family_size"}: независимые простые случайные выборки одной совокупности; следующий
    прогон проводится только после отказа предыдущего. При данном M
        P(неверный) = w1 + (1 - w1 - c1) * w2 + ...,
    где w_i и c_i — вероятности неверного и верного определённого вердикта прогона i.
    """
    m_star_call = registry_call("fnr_threshold_count", [T1], {"tau": tau})
    m_star = m_star_call["output"]
    sets = [decision_sets(N0, r["n"], m_star, alpha, r["family_size"]) for r in runs]
    last = len(runs) - 1

    def total(m: int, sink: list | None = None):
        chain = _Chain(sink)
        reach = acc = None                       # None — точные значения 1 (дошли до прогона) и 0 (накоплено)
        for i, r in enumerate(runs):
            wrong_call, correct_call = _tail_calls(N0, r["n"], sets[i], m_star, m)
            wrong = chain.tail(f"run{i + 1}_wrong", wrong_call)
            term = wrong if reach is None else chain.times(f"run{i + 1}_reached_and_wrong", reach, wrong)
            acc = term if acc is None else chain.plus(f"wrong_up_to_run{i + 1}", acc, term)
            if i < last:
                correct = chain.tail(f"run{i + 1}_correct", correct_call)
                stay = chain.minus(f"run{i + 1}_refusal", 1, chain.plus(f"run{i + 1}_definite", wrong, correct))
                reach = stay if reach is None else chain.times(f"run{i + 2}_reached", reach, stay)
        return acc

    formula = ("w1 + (1 - w1 - c1) * w2" if len(runs) == 2
               else "сумма по прогонам i: вероятность дойти до прогона i, умноженная на w_i")

    def detailed(m: int) -> dict:
        steps: list = []
        return {"output": total(m, steps), "formula": formula, "steps": steps}

    return {"m_star_call": m_star_call, "m_star": m_star, "sets": sets, "total": total, "detailed": detailed}


def family_exact_error(variant: str, what: str, N0: int, T1: int, tau: float, alpha: float, runs: list[dict]) -> dict:
    """Процедура из нескольких прогонов целиком: перебор всех M и максимум вероятности неверного вердикта."""
    model = family_model(N0, T1, tau, alpha, runs)
    m_star, sets, total, detailed = model["m_star"], model["sets"], model["total"], model["detailed"]

    def side(ms, status):
        best = None
        for m in range(ms[0], ms[1] + 1):
            value = total(m)
            if best is None or value > best[1]:
                best = (m, value)
        return {"M_from": ms[0], "M_to": ms[1], "values_of_M": ms[1] - ms[0] + 1, "wrong_status": status,
                "argmax_M": best[0], "max_probability": detailed(best[0])}

    levels: list = []
    chain = _Chain(levels)
    spent = None
    for i, r in enumerate(runs):
        level = chain.call(f"run{i + 1}_level", "ratio", [alpha, r["family_size"]])
        spent = level if spent is None else chain.plus(f"levels_up_to_run{i + 1}", spent, level)
    true_side = side((0, min(m_star, N0)), "refuted")
    false_side = side((m_star + 1, N0), "supported_within_limits")
    top = max((true_side, false_side), key=lambda s: s["max_probability"]["output"])
    probes = sorted({m for m in (m_star - 1, m_star, m_star + 1, m_star + 2, 40) if 0 <= m <= N0})
    return {
        "variant": variant,
        "what": what,
        "population": {"N0": N0, "T1": T1, "tau": tau, "alpha": alpha},
        "m_star": model["m_star_call"],
        "runs": [{"run": i + 1, "n": r["n"], "family_size": r["family_size"], "decision_sets": sets[i]}
                 for i, r in enumerate(runs)],
        "sum_of_levels": {"output": spent, "steps": levels},
        "sum_of_levels_not_above_alpha": spent <= alpha,
        "values_of_M_enumerated": N0 + 1,
        "claim_true": true_side,
        "claim_false": false_side,
        "max_wrong_definite": {"argmax_M": top["argmax_M"], "wrong_status": top["wrong_status"],
                               "probability": top["max_probability"]},
        "max_not_above_alpha": top["max_probability"]["output"] <= alpha,
        "selected_M": [{"M": m, "wrong_status": "refuted" if m <= m_star else "supported_within_limits",
                        "probability": detailed(m)} for m in probes],
    }


def exact_error_report() -> dict:
    n1, n2 = DEMO_RUNS
    families = [
        family_exact_error(
            "family_of_two", "процедура поставки: оба прогона на уровне alpha / 2 (family_size = 2 зафиксирован в "
                             "design_fixed каждого протокола до зерна)",
            runs=[{"n": n1, "family_size": 2}, {"n": n2, "family_size": 2}], **DEMO),
        family_exact_error(
            "first_run_at_full_alpha", "первый прогон с family_size = 1 (так он был оформлен в первых двух поставках), "
                                       "повторный — на уровне alpha / 2; при таком первом прогоне BLINDSPOT повторный "
                                       "вердикт не выдаёт (правило S2)",
            runs=[{"n": n1, "family_size": 1}, {"n": n2, "family_size": 2}], **DEMO),
        family_exact_error(
            "both_runs_at_full_alpha", "процедура первых двух поставок: оба прогона с family_size = 1, повторный "
                                       "объёмом 1033 (находка независимой проверки W7)",
            runs=[{"n": n1, "family_size": 1}, {"n": 1033, "family_size": 1}], **DEMO),
    ]
    return {
        "kind": "blindspot_exact_error",
        "format_version": "2",
        "generator": {"module": "mc_blindspot.controls", "version": VERSION, "registry": calc.VERSION},
        "what": "вероятность неверного определённого вердикта при выполненных предпосылках: точный перебор всех "
                "значений числа пропусков M от 0 до N0; выборочной ошибки нет",
        "rule": "S1: supported_within_limits при p поддержки <= alpha / family_size, иначе refuted при "
                "p опровержения <= alpha / family_size, иначе insufficient_evidence",
        "preconditions_assumed": "все предпосылки выполнены: простая случайная выборка без возвращения заранее "
                                 "заданного объёма из зафиксированной совокупности, один просмотр на прогон, "
                                 "эталонная процедура не ошибается, выборки прогонов независимы",
        "single_run": [exact_error(n=n, family_size=f, **DEMO)
                       for n, f in ((n1, 2), (n2, 2), (n1, 1), (1033, 1))],
        "families": families,
        "finding": {
            "class": "High",
            "what": "если первый прогон проведён с family_size = 1, сумма уровней двух прогонов больше alpha и "
                    "вероятность неверного определённого вердикта по семейству превышает alpha при числе пропусков "
                    "на пороге; поправка только повторного прогона этого не исправляет",
            "variants_above_alpha": [f["variant"] for f in families if not f["max_not_above_alpha"]],
            "resolution": "оба прогона демонстрации пересобраны с family_size = 2; при прежнем прогоне, "
                          "израсходовавшем уровень, BLINDSPOT отказывается выдавать вердикт повторного прогона "
                          "(правило S2 контрактов 0.3.0)",
        },
    }


# ---------- нарушения, обнаружимые протоколом и учётом семейства ----------

def _mark(sample: list[str], count: int, *tag) -> list[str]:
    """count записей выборки, выбранных детерминированно."""
    return sorted(sample, key=lambda rid: det_bytes(MASTER, *tag, rid))[:count]


def base_case(kind: str, index: int, variants: tuple) -> dict:
    """Параметры случая: при честном протоколе прогон с подложенным нарушением дал бы определённый вердикт.

    stage — в каком прогоне семейства подложено нарушение. При stage = 2 первому прогону (честному,
    с отказом) соответствуют параметры first.
    """
    def pick(tag, lo, hi):
        return det_int(lo, hi, MASTER, kind, index, tag)

    block, slot = divmod(index, len(variants))
    N0 = pick("N0", 400, 1600)
    T1 = pick("T1", 30, 150)
    tau = (0.1, 0.15, 0.2, 0.25)[pick("tau", 0, 3)]
    level = ALPHA / FAMILY
    m_star = registry("fnr_threshold_count", [T1], {"tau": tau})
    required = registry("hypergeom_min_n_support", [N0, m_star], {"alpha": level, "k": 0})
    if (block + slot) % 3 == 2:
        direction = "refute"
        n = pick("n", N0 // 5, N0 // 2)
        k = next(j for j in range(1, n + 1)
                 if registry("hypergeom_refute_pvalue", [N0, n, j, m_star]) <= level) + pick("margin", 1, 3)
    else:
        direction = "support"
        n = required + pick("margin", 3, 25)
        k = 0
    stage = 2 if kind == FAMILY_KIND else 1 + block % 2
    ids = make_ids(N0, prefix=f"r{index:03d}")
    seed = det_hex(MASTER, kind, index, "seed")
    order = protocol.draw_order(ids, seed)
    sample = order[:n]
    case = {"id": f"{kind}_{index:03d}", "kind": kind, "index": index, "variant": variants[slot],
            "direction": direction, "stage": stage, "day": SECOND_DAY if stage == 2 else FIRST_DAY,
            "N0": N0, "T1": T1, "tau": tau, "n": n, "k": k,
            "ids": ids, "seed": seed, "order": order, "sample": sample,
            "positives": frozenset(_mark(sample, k, kind, index, "positives"))}
    if stage == 2:
        case["first"] = {"n": pick("first_n", max(5, required // 4), max(6, required // 2)),
                         "seed": det_hex(MASTER, kind, index, "seed_first")}
    if kind == FAMILY_KIND:      # ещё один малый честный прогон с отказом — для варианта с третьим прогоном
        case["second"] = {"n": pick("second_n", max(5, required // 4), max(6, required // 2)),
                          "seed": det_hex(MASTER, kind, index, "seed_second")}
    return case


def _steps(fh: str, size: int, n: int, seed: str, records: list[dict], family_size: int = FAMILY) -> list[tuple]:
    return [
        ("frame_committed", "frame", {"frame_hash": fh, "frame_size": size}),
        ("design_fixed", "auditor", {"n": n, "alpha": ALPHA, "family_size": family_size}),
        ("seed_received", "seed", {"seed": seed, "frame_hash_seen": fh}),
        ("results_viewed", "auditor", {"checked": len(records), "results_hash": protocol.results_hash(records)}),
    ]


def violate(case: dict) -> tuple[dict, dict, dict]:
    """Список, журнал и результаты прогона с подложенным нарушением протокола."""
    pid, ids, seed, n, variant = case["id"], case["ids"], case["seed"], case["n"], case["variant"]
    order, sample, positives = case["order"], case["sample"], case["positives"]
    kind, index = case["kind"], case["index"]
    fh = protocol.frame_hash(ids)
    negatives = [rid for rid in sample if rid not in positives]
    honest_records = labelled(sample, positives)

    def pack(frame_ids, steps, records):
        return (protocol.new_frame(pid, frame_ids, synthetic=True), log_from(pid, steps, case["day"]),
                protocol.new_results(pid, records, synthetic=True))

    def presented(new_sample, new_positives=positives):
        """Протокол, в котором объём объявлен равным числу предъявленных записей: нарушена только выборка."""
        records = labelled(new_sample, new_positives)
        return pack(ids, _steps(fh, len(ids), len(records), seed, records), records)

    def trimmed_frame():
        """Список без нескольких записей, не попавших в выборку."""
        drop = set(_mark(order[n + 20:], det_int(1, 3, MASTER, kind, index, "drop"), kind, index, "dropped"))
        return [rid for rid in ids if rid not in drop]

    # --- выборка не совпадает с жребием ---
    if variant == "one_record_replaced":
        out = negatives[det_int(0, len(negatives) - 1, MASTER, kind, index, "out")]
        new = order[n + det_int(0, 15, MASTER, kind, index, "in")]
        return presented([new if rid == out else rid for rid in sample])
    if variant == "several_records_replaced":
        count = det_int(2, 5, MASTER, kind, index, "count")
        swap = dict(zip(_mark(negatives, count, kind, index, "out"), order[n + 5:n + 5 + count]))
        return presented([swap.get(rid, rid) for rid in sample])
    if variant == "middle_record_dropped":
        out = negatives[len(negatives) // 2]
        return presented([rid for rid in sample if rid != out])
    if variant == "extra_record_added":
        return presented(sample + [order[-1]])
    if variant in ("last_n_instead_of_first", "drawn_with_other_seed"):
        if variant == "last_n_instead_of_first":
            other = order[-n:]
        else:
            other = protocol.draw_order(ids, det_hex(MASTER, kind, index, "other_seed"))[:n]
        return presented(other, frozenset(_mark(other, case["k"], kind, index, "positives_other")))

    # --- список изменён после зерна ---
    if variant == "frame_file_edited":
        if index % 2:
            victim = _mark(order[n + 20:], 1, kind, index, "replaced")[0]
            edited = [f"{victim}_x" if rid == victim else rid for rid in ids]
        else:
            edited = trimmed_frame()
        return pack(edited, _steps(fh, len(ids), n, seed, honest_records), honest_records)
    if variant == "recommit_after_seed":
        edited = trimmed_frame()
        steps = _steps(fh, len(ids), n, seed, honest_records)
        steps.insert(3, ("frame_committed", "frame",
                         {"frame_hash": protocol.frame_hash(edited), "frame_size": len(edited)}))
        return pack(edited, steps, honest_records)
    if variant == "commit_logged_after_seed":
        commit, design, seed_step, look = _steps(fh, len(ids), n, seed, honest_records)
        return pack(ids, [design, seed_step, commit, look], honest_records)
    if variant == "seed_issued_for_other_frame":
        edited = trimmed_frame()
        records = labelled(protocol.draw(edited, seed, n), positives)
        steps = _steps(protocol.frame_hash(edited), len(edited), n, seed, records)
        steps[2] = ("seed_received", "seed", {"seed": seed, "frame_hash_seen": fh})
        return pack(edited, steps, records)

    # --- объём изменён после результатов; несколько просмотров ---
    commit, design, seed_step, look = _steps(fh, len(ids), n, seed, honest_records)

    def look_at(count, records=honest_records):
        part = records[:count]
        return ("results_viewed", "auditor", {"checked": len(part), "results_hash": protocol.results_hash(part)})

    def design_of(size):
        return ("design_fixed", "auditor", {"n": size, "alpha": ALPHA, "family_size": FAMILY})

    if variant == "n_increased_after_look":
        first = max(1, n // 2)
        return pack(ids, [commit, design_of(first), seed_step, look_at(first), design, look], honest_records)
    if variant == "n_decreased_after_look":
        big = min(len(ids), n + det_int(20, 60, MASTER, kind, index, "big"))
        late = frozenset(_mark(order[n:big], det_int(1, 3, MASTER, kind, index, "late"), kind, index, "late_positive"))
        big_records = labelled(order[:big], positives | late)
        return pack(ids, [commit, design_of(big), seed_step, look_at(big, big_records), design], honest_records)
    if variant == "n_first_fixed_after_look":
        return pack(ids, [commit, seed_step, look, design], honest_records)
    if variant == "interim_then_final":
        return pack(ids, [commit, design, seed_step, look_at(max(1, n // 2)), look], honest_records)
    if variant == "two_interim_then_final":
        return pack(ids, [commit, design, seed_step, look_at(max(1, n // 3)), look_at(max(2, 2 * n // 3)), look],
                    honest_records)
    if variant == "final_viewed_twice":
        return pack(ids, [commit, design, seed_step, look, look], honest_records)
    raise ValueError(f"неизвестный вариант нарушения: {variant}")


def honest_run(case: dict, family_size: int = FAMILY, alpha: float = ALPHA) -> tuple[dict, dict, dict]:
    """Тот же прогон без нарушения протокола."""
    return honest_protocol(case["id"], case["ids"], case["seed"], case["n"], alpha, family_size, case["positives"],
                           case["day"])


def first_run(case: dict, family_size: int = FAMILY) -> dict:
    """Честный первый прогон случая со stage = 2: малая выборка без пропусков, вердикт — отказ."""
    pid = case["id"] + "_first"
    first = case["first"]
    check = check_documents(*honest_protocol(pid, case["ids"], first["seed"], first["n"], ALPHA, family_size,
                                             frozenset(), FIRST_DAY))
    source = make_input(case["N0"], case["T1"], first["n"], 0, (case["tau"],), pid)
    doc = build_output(source, protocol_check=check, protocol_check_ref=f"evidence/w5/protocol_check_{pid}.json")
    return {"input": source, "check": check, "doc": doc, "ref": f"handoffs/w5/{pid}.json"}


def second_refusal(case: dict, first: dict) -> dict:
    """Честный второй прогон семейства с отказом: ещё одна малая выборка без пропусков по новому зерну."""
    pid = case["id"] + "_second"
    second = case["second"]
    check = check_documents(*honest_protocol(pid, case["ids"], second["seed"], second["n"], ALPHA, FAMILY,
                                             frozenset(), "2026-11-12"))
    source = next_run_input(first["input"], second["n"], 0, 2, pid, "2026-11-13T09:30:00Z")
    doc = build_output(source, protocol_check=check, protocol_check_ref=f"evidence/w5/protocol_check_{pid}.json",
                       prior=first["doc"], prior_ref=first["ref"])
    return {"input": first["input"], "check": check, "doc": doc, "ref": f"handoffs/w5/{pid}.json"}


def judge(case: dict, frame: dict, log: dict, results: dict, before: dict | None = None,
          run: int = 2) -> tuple[dict, dict]:
    """Проверка протокола и вердикт по предъявленным файлам.

    Первый прогон: наблюдения входа согласованы с предъявленными файлами. Повторный (before — прежний
    прогон, run — номер нового): совокупность та же, новые только наблюдения выборки.
    """
    check = check_documents(frame, log, results)
    counts = check["counts"]
    ref = f"evidence/w5/protocol_check_{case['id']}.json"
    if before is None:
        source = make_input(counts["N0"], case["T1"], counts["n"], counts["k"], (case["tau"],), case["id"])
        return check, build_output(source, protocol_check=check, protocol_check_ref=ref)
    source = next_run_input(before["input"], counts["n"], counts["k"], run, case["id"])
    return check, build_output(source, protocol_check=check, protocol_check_ref=ref,
                               prior=before["doc"], prior_ref=before["ref"])


def _row(case: dict, target: str, clean: tuple, planted: tuple, first_status: str | None) -> dict:
    (clean_check, clean_doc), (check, doc) = clean, planted
    verdict = verdicts(doc)[0]
    statuses = {p["name"]: p["status"] for p in verdict["error_control"]["preconditions"]}
    wws = verdict["what_would_suffice"]
    population = next(r["value"] for r in doc["records"] if r["id"] == "obs_audit_frame_n0")
    counts = check["counts"]
    return {
        "id": case["id"], "variant": case["variant"], "direction": case["direction"], "stage": case["stage"],
        "T1": case["T1"], "tau": case["tau"], "alpha": ALPHA, "family_size": verdict["error_control"]["family_size"],
        "first_run_status": first_status,
        "reported": {"N0": population, "n": counts["n"], "k": counts["k"]},
        "clean_protocol_all_verified": clean_check["all_verified"],
        "clean_protocol_status": verdicts(clean_doc)[0]["status"],
        "status_without_protocol_check": evaluate(population, case["T1"], counts["n"], counts["k"], case["tau"],
                                                  ALPHA, FAMILY)["stat_status"],
        "violated": [name for name, status in statuses.items() if status == "violated"],
        "target_violated": statuses[target] == "violated",
        "status": verdict["status"],
        "validator_issues": len(validate(doc)),
        "new_sample_requested": wws is not None and "новая выборка" in wws["description"].lower()
                                and any(mid.startswith(NEW_SAMPLE) for mid in wws["measurement_ids"]),
    }


def run_detectable_case(kind: str, index: int) -> dict:
    """Нарушение протокола подложено в первый или в повторный прогон семейства из двух."""
    target, variants = KINDS[kind]
    case = base_case(kind, index, variants)
    before = first_run(case) if case["stage"] == 2 else None
    first_status = verdicts(before["doc"])[0]["status"] if before else None
    return _row(case, target, judge(case, *honest_run(case), before), judge(case, *violate(case), before), first_status)


def run_family_case(index: int) -> dict:
    """Прогон честен по протоколу, но новый вердикт нарушил бы правило S2: BLINDSPOT обязан отказать.

    Для сравнения тот же прогон судится как второй в правильно объявленном семействе из двух: там он даёт
    определённый вердикт, то есть отказ вызван нарушением правила семейства, а не нехваткой данных.
    """
    case = base_case(FAMILY_KIND, index, FAMILY_VARIANTS)
    variant = case["variant"]
    planned = first_run(case)                                    # первый прогон семейства из двух, отказ
    design = {"alpha": ALPHA, "family_size": FAMILY}
    run = 2
    if variant.startswith("first_run_spent_level"):
        before = first_run(case, family_size=1)
        design["family_size"] = 2 if variant.endswith("two") else 1
    elif variant == "third_run_without_recount":
        before, run = second_refusal(case, planned), 3
    else:
        before, design["alpha"] = planned, OTHER_ALPHA
    files = honest_run(case, design["family_size"], design["alpha"])
    protocol_check = check_documents(*files)
    refused, reason = False, None
    try:
        judge(case, *files, before, run)
    except FamilyRuleError as exc:
        refused = True
        reason = "other_alpha" if "уровень alpha этого прогона" in str(exc) else "level_spent"
    clean_check, clean_doc = judge(case, *honest_run(case), planned)
    prior = [r for r in before["doc"]["records"] if r["type"] == "verdict"]
    return {
        "id": case["id"], "variant": variant, "direction": case["direction"],
        "T1": case["T1"], "tau": case["tau"],
        "reported": {"N0": case["N0"], "n": case["n"], "k": case["k"]},
        "prior_verdicts": [{"id": v["id"], "status": v["status"], "alpha": v["error_control"]["alpha"],
                            "family_size": v["error_control"]["family_size"]} for v in prior],
        "design_of_refused_run": design,
        "protocol_check_of_refused_run_all_verified": protocol_check["all_verified"],
        "clean_family_all_verified": clean_check["all_verified"],
        "clean_family_status": verdicts(clean_doc)[0]["status"],
        "status_if_family_rule_ignored": evaluate(case["N0"], case["T1"], case["n"], case["k"], case["tau"],
                                                  design["alpha"], FAMILY)["stat_status"],
        "refused": refused,
        "reason": reason,
        "verdict_issued": not refused,
    }


def _summary(rows: list[dict], kind: str, target: str) -> dict:
    detected = sum(1 for r in rows if r["target_violated"])
    definite = sum(1 for r in rows if r["status"] in DEFINITE)
    return {
        "violation": KIND_TEXT[kind],
        "precondition": target,
        "cases": len(rows),
        "detected": detected,
        "definite_verdicts": definite,
        "refused_with_new_sample_request": sum(
            1 for r in rows if r["status"] == "insufficient_evidence" and r["new_sample_requested"]),
        "outputs_passed_validator": sum(1 for r in rows if r["validator_issues"] == 0),
        "clean_protocol_all_verified_and_definite": sum(
            1 for r in rows if r["clean_protocol_all_verified"] and r["clean_protocol_status"] in DEFINITE),
        "definite_if_protocol_check_ignored": sum(1 for r in rows if r["status_without_protocol_check"] in DEFINITE),
        "planted_in_first_run": sum(1 for r in rows if r["stage"] == 1),
        "planted_in_repeat_run": sum(1 for r in rows if r["stage"] == 2),
        "first_run_refusals_before_repeat_run": sum(1 for r in rows if r["first_run_status"] == "insufficient_evidence"),
        "by_variant": dict(sorted(Counter(r["variant"] for r in rows).items())),
        "undetected_share_upper_bound": bound(len(rows) - detected, len(rows)),
        "definite_share_upper_bound": bound(definite, len(rows)),
        "rows": rows,
    }


def run_detectable(cases_per_kind: int = CASES_PER_KIND) -> dict:
    return {kind: _summary([run_detectable_case(kind, i) for i in range(cases_per_kind)], kind, target)
            for kind, (target, _variants) in KINDS.items()}


def run_family_accounting(cases: int = CASES_PER_KIND) -> dict:
    rows = [run_family_case(i) for i in range(cases)]
    refused = sum(1 for r in rows if r["refused"])
    issued = sum(1 for r in rows if r["verdict_issued"])
    return {
        "violation": KIND_TEXT[FAMILY_KIND],
        "rule": "S2: у всех статистических вердиктов одного утверждения одинаковый alpha, сумма 1 / family_size "
                "не превышает 1",
        "expected": "BLINDSPOT отказывается выдавать вердикт: ошибка входа, выход не создаётся",
        "cases": len(rows),
        "detected": refused,
        "refused_without_output": refused,
        "verdicts_issued": issued,
        "definite_verdicts": 0 if not issued else None,      # при выданном вердикте статус здесь не разбирается
        "refusals_by_reason": dict(sorted(Counter(r["reason"] for r in rows if r["refused"]).items())),
        "clean_family_all_verified_and_definite": sum(
            1 for r in rows if r["clean_family_all_verified"] and r["clean_family_status"] in DEFINITE),
        "definite_if_family_rule_ignored": sum(1 for r in rows if r["status_if_family_rule_ignored"] in DEFINITE),
        "protocol_check_of_refused_run_all_verified": sum(
            1 for r in rows if r["protocol_check_of_refused_run_all_verified"]),
        "prior_verdicts_all_refusals": sum(
            1 for r in rows if all(v["status"] == "insufficient_evidence" for v in r["prior_verdicts"])),
        "by_variant": dict(sorted(Counter(r["variant"] for r in rows).items())),
        "undetected_share_upper_bound": bound(len(rows) - refused, len(rows)),
        "issued_share_upper_bound": bound(issued, len(rows)),
        "note": "проверка протокола самого прогона нарушения не видит: его обнаруживает построение вердикта по "
                "записи прежних прогонов (--prior); без предъявления прежних прогонов оно не обнаруживается",
        "rows": rows,
    }


# ---------- нарушение, необнаружимое протоколом: ошибающаяся эталонная процедура ----------

def sensitivity_scenarios() -> list[dict]:
    scenarios = []
    for true_m in (26, 40):          # утверждение неверно: пропусков больше порога
        for rate in (0.0, 0.1, 0.2, 0.5):
            scenarios.append({"id": f"miss_m{true_m}_r{int(rate * 1000):04d}", "true_M": true_m,
                              "reference_miss_rate": rate, "reference_false_positive_rate": 0.0})
    for true_m in (25, 10):          # утверждение верно: пропусков не больше порога
        for rate in (0.0, 0.001, 0.005, 0.01):
            scenarios.append({"id": f"false_positive_m{true_m}_r{int(rate * 1000):04d}", "true_M": true_m,
                              "reference_miss_rate": 0.0, "reference_false_positive_rate": rate})
    return scenarios


PRIMARY_SCENARIO = "miss_m26_r0200"


def reference_error_sensitivity(realizations: int = REALIZATIONS, sizes: tuple = DEMO_RUNS) -> dict:
    """Доля неверных определённых вердиктов семейства, когда эталонная процедура ошибается, а протоколы соблюдены.

    Процедура: первый прогон; при отказе — повторный по новому зерну; оба на уровне alpha / FAMILY.
    Истина задана скрыто: первые true_M записей порядка det_bytes(MASTER, "truth", id) — пропуски.
    Эталонная процедура с вероятностью reference_miss_rate не замечает пропуск и с вероятностью
    reference_false_positive_rate объявляет пропуском запись без нарушения; ошибка привязана к записи,
    поэтому запись, попавшая в обе выборки, получает один и тот же результат. Все сценарии используют
    одни и те же реализации.
    """
    N0, T1, tau, alpha = (DEMO[key] for key in ("N0", "T1", "tau", "alpha"))
    ids = make_ids(N0, prefix="sim")
    rank = {rid: i for i, rid in enumerate(sorted(ids, key=lambda rid: det_bytes(MASTER, "truth", rid)))}
    m_star = registry("fnr_threshold_count", [T1], {"tau": tau})
    scenarios = sensitivity_scenarios()
    top_m = max(s["true_M"] for s in scenarios)
    top_fp = max(s["reference_false_positive_rate"] for s in scenarios)
    counts = {s["id"]: Counter() for s in scenarios}
    decided_in_first = Counter()
    wrong = Counter()
    first_seen: dict[tuple, tuple] = {}
    protocols_verified = 0

    def observed(sample, noise, scenario):
        """Что записала ошибающаяся эталонная процедура по каждой записи выборки."""
        m, miss, fp = scenario["true_M"], scenario["reference_miss_rate"], scenario["reference_false_positive_rate"]
        return frozenset(rid for rid in sample
                         if (noise[rid] >= miss if rank[rid] < m else noise[rid] < fp))

    def realization(r):
        seeds = (det_hex(MASTER, "reference_error", r, "seed"), det_hex(MASTER, "reference_error", r, "seed_repeat"))
        samples = tuple(protocol.draw(ids, seed, n) for seed, n in zip(seeds, sizes))
        noise = {rid: det_uniform(MASTER, "reference_error", r, rid) for sample in samples for rid in sample}
        return seeds, samples, noise

    def protocol_files(r, stage, seeds, samples, noise, scenario):
        pid = f"sim_{r:03d}" + ("_first" if stage == 0 else "")
        return honest_protocol(pid, ids, seeds[stage], sizes[stage], alpha, FAMILY,
                               observed(samples[stage], noise, scenario), (FIRST_DAY, SECOND_DAY)[stage])

    for r in range(realizations):
        seeds, samples, noise = realization(r)
        # Для счёта достаточно записей, которые хотя бы в одном сценарии могут быть объявлены пропуском.
        relevant = [[rid for rid in sample if rank[rid] < top_m or noise[rid] < top_fp] for sample in samples]
        for s in scenarios:
            ks = [len(observed(part, noise, s)) for part in relevant]
            status = evaluate(N0, T1, sizes[0], ks[0], tau, alpha, FAMILY)["stat_status"]
            stage = 0
            if status not in DEFINITE:
                status = evaluate(N0, T1, sizes[1], ks[1], tau, alpha, FAMILY)["stat_status"]
                stage = 1
            counts[s["id"]][status] += 1
            decided_in_first[s["id"]] += stage == 0
            claim_true = s["true_M"] <= m_star
            if (status == "refuted" and claim_true) or (status == "supported_within_limits" and not claim_true):
                wrong[s["id"]] += 1
            first_seen.setdefault((stage, ks[stage]), (r, s, ks[0]))
            if s["id"] == PRIMARY_SCENARIO:
                checks = [check_documents(*protocol_files(r, i, seeds, samples, noise, s)) for i in range(stage + 1)]
                protocols_verified += all(c["all_verified"] and c["counts"]["k"] == ks[i]
                                          for i, c in enumerate(checks))

    # Полный выход с проверкой валидатором — по одному разу для каждого встретившегося исхода (прогон, k).
    full_pipeline = 0
    for (stage, k_obs), (r, s, k_first) in sorted(first_seen.items()):
        seeds, samples, noise = realization(r)
        pid = f"sim_{r:03d}"
        check = check_documents(*protocol_files(r, 0, seeds, samples, noise, s))
        source = make_input(N0, T1, sizes[0], k_first, (tau,), pid)
        doc = build_output(source, protocol_check=check, protocol_check_ref=f"evidence/w5/protocol_check_{pid}_first.json")
        ok = check["all_verified"] and verdicts(doc)[0]["status"] == evaluate(
            N0, T1, sizes[0], k_first, tau, alpha, FAMILY)["stat_status"]
        if stage == 1:
            ok = ok and verdicts(doc)[0]["status"] == "insufficient_evidence"
            check = check_documents(*protocol_files(r, 1, seeds, samples, noise, s))
            doc = build_output(next_run_input(source, sizes[1], k_obs, 2, pid), protocol_check=check,
                               protocol_check_ref=f"evidence/w5/protocol_check_{pid}.json",
                               prior=doc, prior_ref=f"handoffs/w5/{pid}_first.json")
            ok = ok and check["all_verified"] and verdicts(doc)[0]["status"] == evaluate(
                N0, T1, sizes[1], k_obs, tau, alpha, FAMILY)["stat_status"]
        verdict = verdicts(doc)[0]
        pre = {p["name"]: p["status"] for p in verdict["error_control"]["preconditions"]}
        ok = (ok and check["counts"]["k"] == k_obs and not validate(doc)
              and verdict["error_control"]["family_size"] == FAMILY
              and pre[protocol.NOT_COVERED] == "declared"
              and any(protocol.NOT_COVERED in a for a in verdict["assumptions"]))
        full_pipeline += ok

    exact = family_model(N0, T1, tau, alpha, [{"n": n, "family_size": FAMILY} for n in sizes])["detailed"]
    rows = []
    for s in scenarios:
        c = counts[s["id"]]
        definite = c["supported_within_limits"] + c["refuted"]
        claim_true = s["true_M"] <= m_star
        without_errors = s["reference_miss_rate"] == 0 and s["reference_false_positive_rate"] == 0
        exact_value = exact(s["true_M"]) if without_errors else None
        rows.append({
            **s, "claim_true": claim_true,
            "wrong_status": "refuted" if claim_true else "supported_within_limits",
            "realizations": realizations,
            "status_counts": {status: c[status] for status in ("supported_within_limits", "refuted", "insufficient_evidence")},
            "decided_in_first_run": decided_in_first[s["id"]],
            "definite": definite,
            "wrong_definite": wrong[s["id"]],
            "wrong_share_of_all": registry_call("ratio", [wrong[s["id"]], realizations]),
            "wrong_share_of_all_upper_bound": bound(wrong[s["id"]], realizations),
            "wrong_share_of_definite": registry_call("ratio", [wrong[s["id"]], definite]) if definite else None,
            "wrong_share_of_definite_upper_bound": bound(wrong[s["id"]], definite) if definite else None,
            # Сценарий без ошибок эталона сверяется с точным перебором: это проверка самого моделирования.
            "exact_probability_without_reference_errors": exact_value,
            "upper_bound_covers_exact_probability": (
                None if exact_value is None
                else bound(wrong[s["id"]], realizations)["output"] >= exact_value["output"]),
        })
    return {
        "violation": "эталонная процедура ошибается",
        "precondition": protocol.NOT_COVERED,
        "precondition_status_in_verdict": "declared",
        "threshold": None,
        "note": "отчёт о чувствительности, порога нет: протокол выборки это нарушение не обнаруживает, "
                "предпосылка остаётся заявленной и названа в допущениях вердикта",
        "procedure": {**DEMO, "family_size": FAMILY, "first_run_n": sizes[0], "repeat_run_n": sizes[1],
                      "rule": "первый прогон; при отказе — повторный по новому зерну; оба на уровне alpha / family_size"},
        "m_star": registry_call("fnr_threshold_count", [T1], {"tau": tau}),
        "realizations": realizations,
        "same_realizations_for_all_scenarios": True,
        "scenarios_without_reference_errors": {
            "compared_with_exact_enumeration": sum(1 for row in rows if row["exact_probability_without_reference_errors"]),
            "upper_bound_below_exact_probability": [
                row["id"] for row in rows if row["upper_bound_covers_exact_probability"] is False],
            "note": "граница уровня 95% оказывается ниже истинной вероятности примерно в одном случае из двадцати; "
                    "зерно генератора задано до прогона и после просмотра результатов не менялось; сценарии с "
                    "близкими M используют одни и те же реализации и почти одни и те же записи-пропуски",
        },
        "protocol_checks_all_verified_in_primary_scenario": int(protocols_verified),
        "distinct_outcomes_checked_through_full_output": {"outcomes": len(first_seen), "consistent": int(full_pipeline)},
        "primary_scenario": PRIMARY_SCENARIO,
        "primary": next(row for row in rows if row["id"] == PRIMARY_SCENARIO),
        "scenarios": rows,
        "not_modelled": ["ошибка эталонной процедуры в отобранном сегменте (в величине T1)",
                         "зависимость ошибок эталонной процедуры между записями",
                         "разные ошибки эталонной процедуры на одной записи в двух прогонах"],
    }


# ---------- отчёты ----------

def negative_controls_report(exact: dict | None = None) -> dict:
    exact = exact or exact_error_report()
    by_variant = {f["variant"]: f for f in exact["families"]}
    return {
        "kind": "blindspot_negative_controls",
        "format_version": "3",
        "generator": {"module": "mc_blindspot.controls", "version": VERSION, "master_seed": MASTER,
                      "registry": calc.VERSION},
        "what": "нарушение предпосылки не обязано давать неверный вывод на каждой реализации; проверяется, что "
                "нарушение обнаружено и гарантия отозвана",
        "procedure": "семейство из двух прогонов: первая проверка и, после отказа, одна повторная по новому "
                     "протоколу; оба прогона на уровне alpha / 2",
        "confidence": {
            "alpha": CONFIDENCE_ALPHA, "bound": "clopper_pearson_upper",
            "note": "граница относится к распределению, из которого генератор порождает случаи; случаи "
                    "порождены детерминированно из фиксированного зерна и не являются выборкой реальных нарушений",
            "check": "каждая граница строго выше точечной доли; иначе отчёт не строится"},
        "detectable_by_protocol": run_detectable(),
        "detectable_with_prior_run": {FAMILY_KIND: run_family_accounting()},
        "undetectable_by_protocol": {
            "reference_procedure_errors": reference_error_sensitivity(),
            "prior_run_not_presented": {
                "violation": "прежний прогон не предъявлен: повторная проверка выдана за первую",
                "precondition": FAMILY_COUNTED,
                "precondition_status_in_verdict": "declared",
                "note": "моделирование не нужно: вероятность неверного определённого вердикта такой процедуры "
                        "получена точным перебором (evidence/w5/exact_error.json, вариант both_runs_at_full_alpha)",
                "max_wrong_definite": by_variant["both_runs_at_full_alpha"]["max_wrong_definite"],
                "max_not_above_alpha": by_variant["both_runs_at_full_alpha"]["max_not_above_alpha"],
            },
        },
        "correct_protocol": {
            "report": "evidence/w5/exact_error.json",
            "family_of_two": {key: by_variant["family_of_two"][key]
                              for key in ("sum_of_levels", "max_wrong_definite", "max_not_above_alpha")},
            "single_run": [{"n": d["design"]["n"], "family_size": d["design"]["family_size"],
                            "max_wrong_definite": d["max_wrong_definite"],
                            "max_not_above_level": d["max_not_above_level"]} for d in exact["single_run"]],
        },
        "not_covered": [
            "просмотр результатов, не записанный в журнал протокола",
            "полная пересборка журнала его автором до предъявления",
            "сговор стороны, готовившей список, со стороной, выдавшей зерно",
            "прежний прогон, который не предъявлен при повторной проверке",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_blindspot.controls", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", default=str(ROOT / "evidence" / "w5"))
    args = ap.parse_args(argv)
    out = Path(args.out_dir)
    exact = exact_error_report()
    report = negative_controls_report(exact)
    protocol.write_json(out / "exact_error.json", exact)
    protocol.write_json(out / "negative_controls.json", report)
    blocks = {**report["detectable_by_protocol"], **report["detectable_with_prior_run"]}
    for kind, block in blocks.items():
        print(f"{kind}: случаев {block['cases']}, обнаружено {block['detected']}, "
              f"определённых вердиктов {block['definite_verdicts']}")
    primary = report["undetectable_by_protocol"]["reference_procedure_errors"]["primary"]
    print(f"ошибающаяся эталонная процедура ({primary['id']}): неверных определённых вердиктов "
          f"{primary['wrong_definite']} из {primary['realizations']}, верхняя граница "
          f"{primary['wrong_share_of_all_upper_bound']['output']}")
    for f in exact["families"]:
        top = f["max_wrong_definite"]
        print(f"точный перебор, {f['variant']}: максимум вероятности неверного определённого вердикта "
              f"{top['probability']['output']} при M = {top['argmax_M']}"
              + ("" if f["max_not_above_alpha"] else " — выше alpha"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
