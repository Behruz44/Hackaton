"""Правила цикла: выбор измерения, выполнение только после выбора, проверки перед ответом, R1–R7, ошибки входа."""
from __future__ import annotations

import collections
import copy
import random

import pytest

from mc_contracts.validate import validate
from mc_core import engine
from mc_core.engine import InputError, NotExpressibleError, run_case, verdict_of
from mc_model import declared

from .helpers import (CES, IDS, LINEAR, STREAMS, alive, executed, load, model_input, pattern_input, records, reseal,
                      summary, vector)
from .inputs import DEFAULT_SEED, random_table_input

PRICE, COST, VOLUME, MARGIN = IDS


def ok(out: dict) -> dict:
    assert [str(i) for i in validate(out)] == []
    return out


# Ожидаемые значения в тестах этого файла выведены вручную из таблицы следствий модели 0.3.0 (объединение
# двух семейств), а не из выхода ядра. Порядок столбцов: цена, издержки, объём, маржа; d — down, f — flat, u — up.
#
#   «не менялось» (9)                          «изменилось» (18)
#   U1 hyp_none                  f   f f   f   C1  hyp_conduct_up                          u   f d   u
#   U2 hyp_demand_up             fu  f u   fu  C2  hyp_conduct_up_demand_up                u   f dfu u
#   U3 hyp_demand_down           df  f d   df  C3  hyp_conduct_up_demand_down              dfu f d   dfu
#   U4 hyp_cost_up               u   u df  df  C4  hyp_conduct_down                        d   f u   d
#   U5 hyp_cost_up_demand_up     u   u dfu dfu C5  hyp_conduct_down_demand_up              dfu f u   dfu
#   U6 hyp_cost_up_demand_down   dfu u d   df  C6  hyp_conduct_down_demand_down            d   f dfu d
#   U7 hyp_cost_down             d   d fu  fu  C7  hyp_cost_up_conduct_up                  u   u d   dfu
#   U8 hyp_cost_down_demand_up   dfu d u   fu  C8  hyp_cost_up_conduct_up_demand_up        u   u dfu dfu
#   U9 hyp_cost_down_demand_down d   d dfu dfu C9  hyp_cost_up_conduct_up_demand_down      dfu u d   dfu
#                                              C10 hyp_cost_up_conduct_down                dfu u dfu d
#                                              C11 hyp_cost_up_conduct_down_demand_up      dfu u dfu dfu
#                                              C12 hyp_cost_up_conduct_down_demand_down    dfu u dfu d
#                                              C13 hyp_cost_down_conduct_up                dfu d dfu u
#                                              C14 hyp_cost_down_conduct_up_demand_up      dfu d dfu u
#                                              C15 hyp_cost_down_conduct_up_demand_down    dfu d dfu dfu
#                                              C16 hyp_cost_down_conduct_down              d   d u   dfu
#                                              C17 hyp_cost_down_conduct_down_demand_up    dfu d u   dfu
#                                              C18 hyp_cost_down_conduct_down_demand_down  d   d dfu dfu
#
# Стоимости: цена 0, издержки 2, объём 5, маржа 8. Таблица в этом комментарии сверяется с зафиксированной
# таблицей тестом test_hand_table_in_this_file_matches_frozen_table.

HAND_TABLE = {
    "hyp_none": "f f f f", "hyp_demand_up": "fu f u fu", "hyp_demand_down": "df f d df",
    "hyp_cost_up": "u u df df", "hyp_cost_up_demand_up": "u u dfu dfu", "hyp_cost_up_demand_down": "dfu u d df",
    "hyp_cost_down": "d d fu fu", "hyp_cost_down_demand_up": "dfu d u fu", "hyp_cost_down_demand_down": "d d dfu dfu",
    "hyp_conduct_up": "u f d u", "hyp_conduct_up_demand_up": "u f dfu u", "hyp_conduct_up_demand_down": "dfu f d dfu",
    "hyp_conduct_down": "d f u d", "hyp_conduct_down_demand_up": "dfu f u dfu", "hyp_conduct_down_demand_down": "d f dfu d",
    "hyp_cost_up_conduct_up": "u u d dfu", "hyp_cost_up_conduct_up_demand_up": "u u dfu dfu",
    "hyp_cost_up_conduct_up_demand_down": "dfu u d dfu", "hyp_cost_up_conduct_down": "dfu u dfu d",
    "hyp_cost_up_conduct_down_demand_up": "dfu u dfu dfu", "hyp_cost_up_conduct_down_demand_down": "dfu u dfu d",
    "hyp_cost_down_conduct_up": "dfu d dfu u", "hyp_cost_down_conduct_up_demand_up": "dfu d dfu u",
    "hyp_cost_down_conduct_up_demand_down": "dfu d dfu dfu", "hyp_cost_down_conduct_down": "d d u dfu",
    "hyp_cost_down_conduct_down_demand_up": "dfu d u dfu", "hyp_cost_down_conduct_down_demand_down": "d d dfu dfu",
}


def test_hand_table_in_this_file_matches_frozen_table():
    """Таблица, по которой вручную выведены ожидания тестов, совпадает с зафиксированной таблицей ядра."""
    from mc_core import signatures
    letters = {"d": "down", "f": "flat", "u": "up"}
    union = signatures.union(signatures.load_frozen(), declared.FAMILIES)
    assert sorted(HAND_TABLE) == sorted(declared.HYPOTHESES)
    for hid, row in HAND_TABLE.items():
        want = {v: [letters[x] for x in cell] for v, cell in zip(signatures.VARIABLES, row.split())}
        assert union[hid] == want, hid


# ---------- правило выбора ----------

def test_selection_order_follows_documented_rule():
    """Мир: издержки и рыночная власть выросли (линейное семейство). Исходы: цена up, издержки up, объём down, маржа up.

    Ядро 0.4.0 (совместные исходы): порядок выбора тот же, что ниже посчитан вручную по множествам отдельных
    переменных (ядро 0.3.0); после четырёх измерений совместные исходы оставляют только гипотезы «издержки и
    поведение выросли» — ответ conduct_changed совпадает с истиной. В ядре 0.3.0 здесь был отказ R7.

    Вручную. Всего пар 9 x 18 = 162. Цена бесплатна и идёт первой. После «цена up» остаются U2, U4, U5, U6, U8
    и 14 гипотез «изменилось»: 70 пар. Худший исход по издержкам (up) оставляет 3 x 6 = 18 пар: гарантированно
    разделяются 52, на единицу стоимости 26. Объём: худший исход down оставляет 3 x 12 = 36, гарантия 34, на
    единицу стоимости 6.8. Маржа: худший исход flat оставляет 5 x 8 = 40, гарантия 30, на единицу стоимости 3.75.
    Вторыми идут издержки. После «издержки up» остаются U4, U5, U6 и C7–C12: 18 пар; исход down по объёму и по
    марже не исключает никого, гарантия у обоих ноль. Суммарно по исходам объём разделяет 0 + 10 + 14 = 24 пары
    (4.8 на единицу стоимости), маржа 0 + 6 + 14 = 20 (2.5): третьим идёт объём, затем маржа.
    """
    out = ok(run_case(model_input("fam_linear_conduct", LINEAR, {"cost_up": 0.2, "conduct_up": 0.3}, budget=None)))
    assert executed(out) == [PRICE, COST, VOLUME, MARGIN]
    msrs = records(out, "measurement")
    assert [msrs[m]["outcome"]["labels"] for m in IDS] == [["up"], ["up"], ["down"], ["up"]]
    assert "бесплатное измерение выполняется раньше платных" in msrs[PRICE]["selection_basis"]["reason"]
    assert "наибольшее гарантированное число" in msrs[COST]["selection_basis"]["reason"]
    assert "наибольшее суммарное по исходам" in msrs[VOLUME]["selection_basis"]["reason"]
    for mid, m in msrs.items():
        basis = m["selection_basis"]
        assert basis["rule"] == engine.SELECTION_RULE
        assert basis["alternatives"] == sorted(basis["alternatives"]) and mid not in basis["alternatives"]
    # отвергнутые альтернативы — все измерения, не выполненные к моменту выбора
    assert msrs[PRICE]["selection_basis"]["alternatives"] == sorted([COST, VOLUME, MARGIN])
    assert msrs[MARGIN]["selection_basis"]["alternatives"] == []
    # по множествам отдельных переменных оставались бы U5 и C7, C8, C9, C11 (ответы разные, R7); совместные исходы
    # исключают hyp_cost_up_demand_up и hyp_cost_up_conduct_down_demand_up
    assert summary(out) == ("resolved_within_limits", "protocol_complete", "conduct_changed")
    assert alive(out) == sorted(["hyp_cost_up_conduct_up", "hyp_cost_up_conduct_up_demand_up",
                                 "hyp_cost_up_conduct_up_demand_down"])
    gone = records(out, "hypothesis")
    assert gone["hyp_cost_up_demand_up"]["eliminated_by"]["implication_index"] is None


def test_guaranteed_separation_per_cost_beats_cheaper_measurement():
    """При равных стоимостях (3) первым идёт измерение издержек.

    Вручную: любой исход по издержкам оставляет 3 x 6 = 18 пар из 162, гарантия 144. У цены и объёма худший исход
    оставляет 5 x 14 = 70 (гарантия 92), у маржи — 9 x 10 = 90 (гарантия 72).
    """
    costs = {i: 3.0 for i in IDS}
    out = ok(run_case(model_input("fam_linear_conduct", LINEAR, {"cost_up": 0.2}, budget=None, costs=costs)))
    assert executed(out)[0] == COST


def test_tie_is_broken_by_identifier_not_by_input_order():
    # контракт 0.3.0 запрещает два знаковых измерения одной переменной (E_MSR_STATE), поэтому равенство ключей
    # строится на двух переменных: цена и объём симметричны по гипотезам и стоят одинаково
    from .test_rules_030 import custom
    hyps = [("hyp_x", "x", {"retail_price": ["up"], "sales_volume": ["up"]}, None),
            ("hyp_y", "y", {"retail_price": ["down"], "sales_volume": ["down"]}, None)]
    costs = {i: 1.0 for i in IDS}
    doc = custom(hyps, {"retail_price": 5, "sales_volume": 5}, costs=costs)
    reordered = copy.deepcopy(doc)
    reordered["records"].reverse()
    for d in (doc, reordered):
        out = ok(run_case(d))
        assert executed(out)[0] == PRICE
        assert "меньший идентификатор" in records(out, "measurement")[PRICE]["selection_basis"]["reason"]


# ---------- выполнение только после выбора ----------

def _without_observations(out: dict) -> list:
    return [r for r in out["records"] if r["type"] != "observation"]


def _poison(doc: dict, variables: set) -> dict:
    bad = copy.deepcopy(doc)
    for r in bad["records"]:
        if r["type"] == "observation" and r["variable"] in variables:
            r["value"] = 0.0 if r["id"].endswith("_t0") else -1e9     # нулевая база сделала бы расчёт невозможным
            reseal(r)
    return bad


def test_observations_of_unselected_measurements_do_not_affect_result():
    """Мир без шоков, проверки отключены: после цены, издержек и объёма остаётся одна hyp_none, маржа не выбирается."""
    doc = model_input("fam_ces", CES, {}, budget=None)
    out = ok(run_case(doc, max_checks=0))
    assert executed(out) == [PRICE, COST, VOLUME]
    poisoned = ok(run_case(_poison(doc, {"margin_share"}), max_checks=0))
    assert _without_observations(poisoned) == _without_observations(out)
    with pytest.raises(InputError, match="изменение не вычисляется"):
        run_case(_poison(doc, {"retail_price"}), max_checks=0)       # выбранное измерение значения читает


def test_observations_beyond_budget_are_never_read():
    doc = model_input("fam_linear_conduct", LINEAR, {"cost_up": 0.2}, budget=2.0)
    out = ok(run_case(doc))
    assert executed(out) == [PRICE, COST]
    assert _without_observations(run_case(_poison(doc, {"sales_volume", "margin_share"}))) == _without_observations(out)


def test_missing_observations_of_open_affordable_measurement_is_input_error():
    doc = model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3}, budget=7.0)
    doc["records"] = [r for r in doc["records"] if not (r["type"] == "observation" and r["variable"] == "sales_volume")]
    with pytest.raises(InputError, match="нет наблюдений переменной sales_volume"):
        run_case(doc)
    doc["case"]["budget"]["amount"] = 2.0          # измерение дороже всего бюджета: наблюдения не требуются
    assert summary(ok(run_case(doc)))[:2] == ("insufficient_evidence", "budget_exhausted")


def test_single_period_or_ambiguous_observations_are_input_errors():
    doc = model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3})
    one = copy.deepcopy(doc)
    one["records"] = [r for r in one["records"] if r["id"] != "obs_sales_volume_t1"]
    with pytest.raises(InputError, match="ожидаются два наблюдения"):
        run_case(one)
    two = copy.deepcopy(doc)
    extra = copy.deepcopy(next(r for r in two["records"] if r["id"] == "obs_sales_volume_t1"))
    extra["id"], extra["entity"]["region"] = "obs_sales_volume_t1_b", "region_b"
    two["records"].insert(0, reseal(extra))
    with pytest.raises(InputError, match="выбор неоднозначен"):
        run_case(two)


# ---------- проверочные измерения перед определённым ответом ----------

def _two_given_hypotheses(doc: dict) -> dict:
    """Вход с двумя заданными гипотезами: различает их только цена, остальные три измерения у них совпадают."""
    def hypothesis(hid: str, price: str) -> dict:
        sets = {"retail_price": [price], "upstream_cost": ["flat"], "sales_volume": ["down"], "margin_share": ["up"]}
        return reseal({"type": "hypothesis", "id": hid, "label": hid, "description": "гипотеза для теста проверок",
                       "mechanism": ["x"], "model_family_ids": [declared.FAMILIES[0]],
                       "implications": [{"variable": v, "predicted": p, "derived_by": "expert_declared"} for v, p in sets.items()],
                       "state": "open", "eliminated_by": None})
    doc["records"] += [hypothesis("hyp_price_up", "up"), hypothesis("hyp_price_flat", "flat")]
    doc["case"]["questions"] = [{"id": "q_checks", "text": "вопрос для теста проверок", "answers": [
        {"label": "a_up", "text": "цена выросла", "hypothesis_ids": ["hyp_price_up"]},
        {"label": "a_flat", "text": "цена не менялась", "hypothesis_ids": ["hyp_price_flat"]}]}]
    return doc


def test_check_measurements_run_before_determinate_answer_in_documented_order():
    """Цена up исключает hyp_price_flat: ответ определён. Проверки: у издержек, объёма и маржи по два исхода,
    противоречащих оставшейся гипотезе; на единицу стоимости это 2/2, 2/5 и 2/8 — порядок издержки, объём, маржа."""
    doc = _two_given_hypotheses(pattern_input({PRICE: "up", COST: "flat", VOLUME: "down", MARGIN: "up"}, budget=None))
    out = ok(run_case(doc))
    assert summary(out) == ("resolved_within_limits", "protocol_complete", "a_up")
    assert executed(out) == [PRICE, COST, VOLUME, MARGIN]
    for mid in (COST, VOLUME, MARGIN):
        assert records(out, "measurement")[mid]["selection_basis"]["reason"].startswith("этап проверки перед определённым ответом")
    assert [executed(ok(run_case(doc, max_checks=n))) for n in (0, 1, 2)] == \
           [[PRICE], [PRICE, COST], [PRICE, COST, VOLUME]]
    with pytest.raises(InputError):
        run_case(doc, max_checks=-1)


def test_check_measurement_turns_determinate_answer_into_alarm():
    """Цена, издержки и объём не менялись: остаётся одна hyp_none, её следствие по марже — flat. Маржа выросла:
    проверочное измерение противоречит единственной оставшейся гипотезе — тревога вместо ответа."""
    doc = pattern_input({PRICE: "flat", COST: "flat", VOLUME: "flat", MARGIN: "up"}, budget=None)
    out = ok(run_case(doc))
    assert summary(out) == ("model_rejected", "model_rejected", None)
    assert executed(out) == [PRICE, COST, VOLUME, MARGIN]
    assert "проверочным измерением" in verdict_of(out)["blocking_reason"]
    assert alive(out) == []
    # без проверок то же противоречие не обнаруживается: ответ выдаётся
    assert summary(ok(run_case(doc, max_checks=0))) == ("resolved_within_limits", "protocol_complete", "conduct_unchanged")


def test_checks_stay_within_budget():
    doc = pattern_input({PRICE: "flat", COST: "flat", VOLUME: "flat", MARGIN: "up"}, budget=7.0)
    out = ok(run_case(doc))
    assert executed(out) == [PRICE, COST, VOLUME]      # 0 + 2 + 5 = 7; маржа стоит 8 и как проверка не выполняется
    assert summary(out) == ("resolved_within_limits", "protocol_complete", "conduct_unchanged")


# ---------- рисунки исходов из задания четвёртой итерации ----------

def _matches_reference(out: dict) -> dict:
    """Список вердикта равен M* переборного эталона (mc_core/tests/reference.py); возвращает разбор эталона."""
    from . import reference
    exp = reference.expected(out)
    assert reference.observed(out)["list"] == exp["list"]
    assert (verdict_of(out)["status"], out["stop_condition"]) == (exp["status"], exp["stop"])
    return exp


def test_price_and_cost_up_rest_by_request_becomes_attainable_by_joint_outcomes():
    """Цена up, издержки up; объём и маржа только по запросу.

    Ядро 0.3.0 (множества по отдельным переменным) отказывало по R7: у U5 и C8, C11 объём и маржа допускали любой
    исход по отдельности. По совместным исходам сочетания «маржа up и объём down» и «маржа up и объём flat»
    оставляют только гипотезы «изменилось»: ответ достижим вдвоём, ни одно из двух измерений в одиночку не
    достаточно. R6, список — M* = {объём, маржа}. Это тот самый класс из 185 реальных окон.
    """
    out = ok(run_case(pattern_input({PRICE: "up", COST: "up"})))
    assert executed(out) == [PRICE, COST]
    assert summary(out) == ("non_identifiable", "data_unavailable", None)
    v = verdict_of(out)
    assert v["measurements_that_would_identify"] == [MARGIN, VOLUME] and v["what_would_suffice"] is None
    assert alive(out) == sorted(h for h in declared.HYPOTHESES if h.startswith("hyp_cost_up"))
    exp = _matches_reference(out)
    assert exp["minimal"] == [[MARGIN, VOLUME]]
    assert f"{MARGIN} = up и {VOLUME} = down → conduct_changed" in v["blocking_reason"]
    # то же при открытых, но не укладывающихся в бюджет объёме и марже: R4, список тот же
    world = ok(run_case(model_input("fam_linear_conduct", LINEAR, {"cost_up": 0.2}, budget=2.0)))
    assert summary(world) == ("insufficient_evidence", "budget_exhausted", None)
    _matches_reference(world)


def test_price_up_cost_flat_rest_by_request_may_resolve_only_to_conduct_changed():
    """Цена up, издержки flat; объём и маржа только по запросу. Остаются U2, C1, C2, C3, C5.

    По совместным исходам ответ определяет объём в одиночку (down или flat) или маржа в одиночку (flat); оба
    исхода дают conduct_changed, ответ «не менялось» недостижим. Два минимальных набора, R6, названы оба.
    """
    out = ok(run_case(pattern_input({PRICE: "up", COST: "flat"})))
    assert executed(out) == [PRICE, COST]
    assert summary(out) == ("non_identifiable", "data_unavailable", None)
    assert alive(out) == sorted(["hyp_demand_up", "hyp_conduct_up", "hyp_conduct_up_demand_up",
                                 "hyp_conduct_up_demand_down", "hyp_conduct_down_demand_up"])
    v = verdict_of(out)
    assert v["measurements_that_would_identify"] == [MARGIN, VOLUME]
    assert _matches_reference(out)["minimal"] == [[MARGIN], [VOLUME]]
    for condition in (f"{MARGIN} = flat → conduct_changed", f"{VOLUME} = down → conduct_changed", f"{VOLUME} = flat → conduct_changed"):
        assert condition in v["blocking_reason"]
    assert "→ conduct_unchanged" not in v["blocking_reason"]


def test_price_up_cost_down_is_no_longer_rejected():
    """Цена up, издержки down: в модели 0.2.0 это было противоречие, в 0.3.0 снижение издержек объявлено.

    Остаются U8 и C13, C14, C15, C17. По совместным исходам ответ определяет только объём (down или flat →
    conduct_changed); маржа ни в одиночку, ни вместе с объёмом минимального набора не образует: M* = {объём}.
    Ядро 0.3.0 называло и маржу (правило «подмножество информативных» 0.2.5).
    При открытых объёме и марже: объём down оставляет C13, C14, C15 — ответ conduct_changed; маржа затем
    выполняется как проверка (по совместным исходам её исход способен противоречить всем оставшимся).
    """
    out = ok(run_case(pattern_input({PRICE: "up", COST: "down"})))
    assert summary(out) == ("non_identifiable", "data_unavailable", None)
    assert alive(out) == sorted(["hyp_cost_down_demand_up", "hyp_cost_down_conduct_up", "hyp_cost_down_conduct_up_demand_up",
                                 "hyp_cost_down_conduct_up_demand_down", "hyp_cost_down_conduct_down_demand_up"])
    v = verdict_of(out)
    assert v["measurements_that_would_identify"] == [VOLUME]
    assert _matches_reference(out)["minimal"] == [[VOLUME]]
    for condition in (f"{VOLUME} = down → conduct_changed", f"{VOLUME} = flat → conduct_changed"):
        assert condition in v["blocking_reason"]
    resolved = ok(run_case(pattern_input({PRICE: "up", COST: "down", VOLUME: "down", MARGIN: "up"}, budget=None)))
    assert summary(resolved) == ("resolved_within_limits", "protocol_complete", "conduct_changed")
    assert executed(resolved) == [PRICE, COST, VOLUME, MARGIN]
    assert records(resolved, "measurement")[MARGIN]["selection_basis"]["reason"].startswith("этап проверки")
    assert alive(resolved) == sorted(["hyp_cost_down_conduct_up", "hyp_cost_down_conduct_up_demand_up",
                                      "hyp_cost_down_conduct_up_demand_down"])


def test_price_down_cost_flat_rest_by_request_may_resolve_only_to_conduct_changed():
    """Цена down, издержки flat; объём и маржа только по запросу. Остаются U3 и C3, C4, C5, C6.

    По совместным исходам: объём flat или up → conduct_changed, маржа flat → conduct_changed. Два минимальных
    набора, R6, названы оба.
    """
    out = ok(run_case(pattern_input({PRICE: "down", COST: "flat"})))
    assert executed(out) == [PRICE, COST]
    assert summary(out) == ("non_identifiable", "data_unavailable", None)
    assert alive(out) == sorted(["hyp_demand_down", "hyp_conduct_up_demand_down", "hyp_conduct_down",
                                 "hyp_conduct_down_demand_up", "hyp_conduct_down_demand_down"])
    v = verdict_of(out)
    assert v["measurements_that_would_identify"] == [MARGIN, VOLUME]
    assert _matches_reference(out)["minimal"] == [[MARGIN], [VOLUME]]
    for condition in (f"{MARGIN} = flat → conduct_changed", f"{VOLUME} = flat → conduct_changed", f"{VOLUME} = up → conduct_changed"):
        assert condition in v["blocking_reason"]


# ---------- мир без шоков ----------

NO_SHOCK_WORLDS = [("fam_linear_conduct", LINEAR), ("fam_ces", CES)]


@pytest.mark.parametrize("family,params", NO_SHOCK_WORLDS)
@pytest.mark.parametrize("budget", [None, 15.0])
def test_world_without_shocks_resolves_to_conduct_unchanged(family, params, budget):
    """Все измерения открыты, бюджета хватает на все четыре (0 + 2 + 5 + 8 = 15).

    Вручную. Цена flat оставляет U1, U2, U3, U6, U8 и десять гипотез «изменилось» с любой ценой: 50 пар.
    Издержки: худший исход flat оставляет 3 x 2 = 6 пар, гарантия 44, на единицу стоимости 22; объём: 34 / 5;
    маржа: 20 / 8 — вторыми идут издержки. Издержки flat оставляют U1, U2, U3, C3, C5; объём flat допускает из
    них только U1 (у остальных объём d или u) — ответ conduct_unchanged. Маржа — проверка: flat согласуется с U1.
    """
    out = ok(run_case(model_input(family, params, {}, budget=budget)))
    assert summary(out) == ("resolved_within_limits", "protocol_complete", "conduct_unchanged")
    assert executed(out) == [PRICE, COST, VOLUME, MARGIN]
    assert {m["id"]: m["outcome"]["labels"] for m in records(out, "measurement").values()} == \
           {PRICE: ["flat"], COST: ["flat"], VOLUME: ["flat"], MARGIN: ["flat"]}
    assert records(out, "measurement")[MARGIN]["selection_basis"]["reason"].startswith("этап проверки")
    assert alive(out) == ["hyp_none"]
    none = records(out, "hypothesis")["hyp_none"]
    assert (none["label"], none["mechanism"]) == ("Изменений нет", ["none"])
    assert [i["predicted"] for i in none["implications"]] == [["flat"]] * 4


@pytest.mark.parametrize("family,params", NO_SHOCK_WORLDS)
def test_world_without_shocks_is_resolved_within_budget_seven(family, params):
    """Бюджет 7: цена, издержки и объём стоят 0 + 2 + 5 = 7 и оставляют одну hyp_none; маржа (8) не выполняется."""
    out = ok(run_case(model_input(family, params, {}, budget=7.0)))
    assert summary(out) == ("resolved_within_limits", "protocol_complete", "conduct_unchanged")
    assert executed(out) == [PRICE, COST, VOLUME]
    assert records(out, "measurement")[MARGIN]["status"] == "candidate"
    assert alive(out) == ["hyp_none"]


@pytest.mark.parametrize("family,params", NO_SHOCK_WORLDS)
def test_world_without_shocks_is_refused_not_answered_conduct_changed_when_price_is_closed(family, params):
    """Цена недоступна, бюджет 7, маржа (8) в бюджет не укладывается.

    Вручную: издержки flat оставляют U1, U2, U3 и C1–C6; объём flat — U1, C2, C6 (у остальных объём d или u).
    Ответы разные. Маржа у них flat, up, down, цена — flat, up, down: любой исход маржи или цены оставляет одну
    гипотезу, ответ достижим. Маржа открыта, но дороже остатка — R4. Минимальных наборов два: {маржа} и {цена};
    по правилу 0.3.0 список равен M*, поэтому названа и цена (по запросу). При бюджете 15 маржа flat оставляет hyp_none.
    """
    closed = {PRICE: "requires_request"}
    out = ok(run_case(model_input(family, params, {}, budget=7.0, availability=closed)))
    assert summary(out) == ("insufficient_evidence", "budget_exhausted", None)
    assert executed(out) == [COST, VOLUME]
    assert alive(out) == ["hyp_conduct_down_demand_down", "hyp_conduct_up_demand_up", "hyp_none"]
    wws = verdict_of(out)["what_would_suffice"]
    assert wws["measurement_ids"] == [MARGIN, PRICE]
    _matches_reference(out)
    assert f"{MARGIN} = flat → conduct_unchanged" in wws["description"] and f"{PRICE} = flat → conduct_unchanged" in wws["description"]
    enough = ok(run_case(model_input(family, params, {}, budget=15.0, availability=closed)))
    assert summary(enough) == ("resolved_within_limits", "protocol_complete", "conduct_unchanged")
    assert executed(enough) == [COST, VOLUME, MARGIN] and alive(enough) == ["hyp_none"]


@pytest.mark.parametrize("family,params", NO_SHOCK_WORLDS)
def test_world_without_shocks_is_refused_not_answered_conduct_changed_when_price_is_noisy(family, params):
    """Все измерения открыты, но цена наблюдается с шумом: изменение +0.4 % при полуширине 1 % и пороге 1 %.

    Вручную: отрезок [−0.6, 1.4] даёт исход {flat, up}; он исключает только гипотезы с ценой d. Издержки flat и
    объём flat оставляют U1 и C2 (C6 исключена ценой). Маржа у них flat и up, цена — flat и up: ответ достижим.
    Маржа не по бюджету — R4 (идёт раньше R5). Минимальные наборы {маржа} и {цена} (шумная): названы обе.
    Шум в пределах объявленной полуширины.
    """
    v0 = declared.observables(family, params, {})["retail_price"][0]
    noisy = {"override": {"retail_price": (v0, v0 * 1.004)}, "noise": {PRICE: 1.0}}
    out = ok(run_case(model_input(family, params, {}, budget=7.0, **noisy)))
    assert records(out, "measurement")[PRICE]["outcome"]["labels"] == ["flat", "up"]
    assert summary(out) == ("insufficient_evidence", "budget_exhausted", None)
    assert executed(out) == [PRICE, COST, VOLUME]
    assert alive(out) == ["hyp_conduct_up_demand_up", "hyp_none"]
    assert verdict_of(out)["what_would_suffice"]["measurement_ids"] == [MARGIN, PRICE]
    _matches_reference(out)
    enough = ok(run_case(model_input(family, params, {}, budget=None, **noisy)))
    assert summary(enough) == ("resolved_within_limits", "protocol_complete", "conduct_unchanged")
    assert alive(enough) == ["hyp_none"]


# ---------- R1–R7 ----------

def test_r1_contradiction_on_discrimination_stage():
    """Эталонный вход contradiction: снижение издержек противоречит всем четырём заданным гипотезам.

    В объявленной модели 0.3.0 противоречие на этапе различения по таблице не возникает: у каждого измерения
    любой исход допускает хотя бы одна гипотеза каждого ответа, пока ответы разные. Поэтому здесь — заданные гипотезы.
    """
    out = ok(run_case(vector("contradiction")))
    assert summary(out) == ("model_rejected", "model_rejected", None)
    assert "на этапе различения" in verdict_of(out)["blocking_reason"]
    assert alive(out) == []


def test_r4_names_unaffordable_measurements_that_may_resolve():
    """Рыночная власть выросла, бюджет 2: цена up, издержки flat, как в тесте с запросом, но объём и маржа открыты
    и не укладываются в остаток бюджета. Ответ достижим (объём down или flat, маржа down) — R4, названы оба."""
    out = ok(run_case(model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3}, budget=2.0)))
    assert summary(out) == ("insufficient_evidence", "budget_exhausted", None)
    assert executed(out) == [PRICE, COST]
    wws = verdict_of(out)["what_would_suffice"]
    assert wws["measurement_ids"] == [MARGIN, VOLUME]
    assert f"{VOLUME} = down → conduct_changed" in wws["description"] and "стоят больше остатка бюджета" in wws["description"]
    spent = sum(m["cost"]["amount"] for m in records(out, "measurement").values() if m["status"] == "executed")
    assert spent <= 2.0


def test_r5_names_noisy_measurement_without_which_answer_is_unattainable():
    """Цена up; издержки с шумом дают {flat, up}; объём и маржа недоступны.

    Цена up исключает восемь гипотез без up в цене (U1, U3, U7, U9, C4, C6, C16, C18); исход {flat, up} по
    издержкам — пять гипотез с издержками d (U8, C13, C14, C15, C17). Остаются 14. По совместным исходам
    минимальных наборов три: {издержки, объём}, {издержки, маржа}, {объём, маржа} (ядро 0.3.0 называло одни
    издержки как обязательные). Шумное измерение в M* есть, открытых дороже бюджета нет — R5; список = M*.
    """
    doc = model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3}, noise={COST: 1.5},
                      override={"upstream_cost": (30.0, 30.3)},
                      availability={VOLUME: "unavailable", MARGIN: "unavailable"})
    out = ok(run_case(doc))
    assert summary(out) == ("insufficient_evidence", "noise_limited", None)
    assert records(out, "measurement")[COST]["outcome"]["labels"] == ["flat", "up"]
    wws = verdict_of(out)["what_would_suffice"]
    assert wws["measurement_ids"] == [MARGIN, VOLUME, COST]
    assert _matches_reference(out)["minimal"] == [[MARGIN, VOLUME], [MARGIN, COST], [VOLUME, COST]]
    assert "выполнены, но исход неоднозначен из-за шума" in wws["description"]
    hyps = records(out, "hypothesis")
    by_price = sorted(h["id"] for h in hyps.values() if h["eliminated_by"] and "retail_price" in h["eliminated_by"]["observation_ids"][0])
    by_cost = sorted(h["id"] for h in hyps.values() if h["eliminated_by"] and "upstream_cost" in h["eliminated_by"]["observation_ids"][0])
    assert by_price == sorted(["hyp_none", "hyp_demand_down", "hyp_cost_down", "hyp_cost_down_demand_down", "hyp_conduct_down",
                               "hyp_conduct_down_demand_down", "hyp_cost_down_conduct_down", "hyp_cost_down_conduct_down_demand_down"])
    assert by_cost == sorted(["hyp_cost_down_demand_up", "hyp_cost_down_conduct_up", "hyp_cost_down_conduct_up_demand_up",
                              "hyp_cost_down_conduct_up_demand_down", "hyp_cost_down_conduct_down_demand_up"])
    assert len(alive(out)) == 14


def test_r6_names_gated_measurements():
    """Тот же рисунок «цена up, издержки flat», но объём по запросу, а маржа по аудиту: R6 называет оба."""
    doc = model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3}, budget=None,
                      availability={VOLUME: "requires_request", MARGIN: "requires_audit"})
    out = ok(run_case(doc))
    assert summary(out) == ("non_identifiable", "data_unavailable", None)
    assert verdict_of(out)["measurements_that_would_identify"] == [MARGIN, VOLUME]


def test_r7_when_remaining_hypotheses_cannot_be_separated():
    """Издержки и спрос выросли (линейное семейство): цена up, издержки up, объём up.

    После цены, издержек и объёма по совместным исходам остаются U5, C8, C11 (ответы разные). Маржа при любом
    исходе оставляет обе стороны и ни в один достаточный набор не входит: она не информативна и не в M*, поэтому
    не выполняется (ядро 0.3.0 выполняло её по множествам отдельных переменных). M* пуст — R7, список пуст.
    """
    out = ok(run_case(model_input("fam_linear_conduct", LINEAR, {"cost_up": 0.2, "demand_up": 0.2}, budget=None)))
    assert executed(out) == [PRICE, COST, VOLUME]
    assert [records(out, "measurement")[m]["outcome"]["labels"] for m in (PRICE, COST, VOLUME)] == [["up"], ["up"], ["up"]]
    assert summary(out) == ("non_identifiable", "non_identifiable", None)
    v = verdict_of(out)
    assert v["measurements_that_would_identify"] == [] and "ни при каком сочетании исходов открытых измерений" in v["blocking_reason"]
    assert alive(out) == sorted(["hyp_cost_up_demand_up", "hyp_cost_up_conduct_up_demand_up", "hyp_cost_up_conduct_down_demand_up"])
    exp = _matches_reference(out)
    assert exp["m_star"] == [] and exp["informative"] == []


def test_nothing_executed_when_nothing_is_open():
    """Все измерения недоступны. Ответ достижим (например, цена, издержки и объём flat оставляют одну hyp_none) — R6.

    Вручную: обязательного измерения нет. Без цены: издержки, объём и маржа flat — только U1. Без издержек: цена
    flat, объём flat, маржа down — только «изменилось» (U1 требует маржу flat, остальные U — объём d или u).
    Без объёма: цена up, издержки flat, маржа down — только C3 и C5. Без маржи: цена, издержки, объём flat — U1.
    Каждое измерение входит хотя бы в одно такое сочетание, поэтому названы все четыре.
    """
    doc = model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3}, availability={i: "unavailable" for i in IDS})
    out = ok(run_case(doc))
    assert summary(out) == ("non_identifiable", "data_unavailable", None)
    v = verdict_of(out)
    assert v["data_basis"] == "none" and v["calculation_ids"] == [] and executed(out) == []
    assert v["measurements_that_would_identify"] == sorted(IDS)
    assert {h["state"] for h in records(out, "hypothesis").values()} == {"open"}


def test_random_hypothesis_tables_always_give_output_that_passes_validator():
    """400 случайных таблиц следствий: статус ядра каждый раз совпадает с тем, что валидатор выводит из записей."""
    rng = random.Random(DEFAULT_SEED + 5)
    stops = collections.Counter()
    for i in range(400):
        doc = random_table_input(rng, f"g{i:03d}")
        out = run_case(doc, max_checks=rng.choice((None, None, 0, 1)), self_check=False)
        assert [str(issue) for issue in validate(out)] == [], i
        stops[out["stop_condition"]] += 1
        budget = doc["case"]["budget"]
        spent = sum(m["cost"]["amount"] for m in records(out, "measurement").values() if m["status"] == "executed")
        assert budget is None or spent <= budget["amount"]
    assert set(stops) == {"protocol_complete", "budget_exhausted", "noise_limited", "data_unavailable",
                          "non_identifiable", "model_rejected"}          # пройдены все условия остановки


# ---------- гипотезы и записи ----------

def test_declared_hypotheses_are_created_only_when_input_has_none():
    out = run_case(model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3}))
    hyps = records(out, "hypothesis")
    assert sorted(hyps) == sorted(declared.HYPOTHESES) and len(hyps) == 27
    assert hyps["hyp_cost_up_demand_down"]["mechanism"] == ["cost_up", "demand_down"]
    assert hyps["hyp_cost_up_demand_down"]["label"] == "Издержки выросли, спрос снизился"
    for hid, h in hyps.items():
        # контракт требует непустой mechanism: у нулевой гипотезы он назван словом "none"
        assert h["mechanism"] == (list(declared.HYPOTHESES[hid]) or ["none"])
        assert h["model_family_ids"] == list(declared.FAMILIES)
        assert [i["variable"] for i in h["implications"]] == [m["variable"] for m in declared.MEASUREMENTS]
        assert {i["derived_by"] for i in h["implications"]} == {"model_enumeration"}
    given = run_case(vector("base"))
    assert sorted(records(given, "hypothesis")) == ["hyp_conduct", "hyp_cost", "hyp_cost_and_conduct", "hyp_demand"]
    before = {r["id"]: r["implications"] for r in vector("base")["records"] if r["type"] == "hypothesis"}
    assert {hid: h["implications"] for hid, h in records(given, "hypothesis").items()} == before


def test_pair_separability_is_declared_only_on_request():
    """По умолчанию поле discriminates у сценария модели остаётся как во входе (пустым): при 27 гипотезах это больше
    ста записей на измерение. По запросу оно заполняется и сверяется валидатором со следствиями гипотез."""
    doc = model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3})
    plain = ok(run_case(doc))
    assert all(m["discriminates"] == [] for m in records(plain, "measurement").values())
    full = ok(run_case(doc, declare_separability=True))
    declared_pairs = {mid: m["discriminates"] for mid, m in records(full, "measurement").items()}
    assert all(len(pairs) > 100 for pairs in declared_pairs.values())
    assert {"pair": ["hyp_conduct_up", "hyp_none"], "separable": "yes"} in declared_pairs[PRICE]      # up против flat
    assert summary(full) == summary(plain) and executed(full) == executed(plain)


def test_timestamps_are_derived_from_case_created_at_and_observation_availability():
    doc = model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3})
    out = run_case(doc)
    times = [c["as_of"] for c in records(out, "calculation").values()] + [verdict_of(out)["issued_at"]]
    assert times == sorted(times) and len(set(times)) == len(times)
    assert times[0] == "2026-11-12T09:00:00Z"       # наблюдения доступны позже created_at: расчёт не раньше available_at
    late = copy.deepcopy(doc)
    late["case"]["created_at"] = "2026-12-01T00:00:00Z"
    out = run_case(late)
    assert min(c["as_of"] for c in records(out, "calculation").values()) == "2026-12-01T00:01:00Z"
    assert verdict_of(out)["issued_at"] == "2026-12-01T00:07:00Z"


def test_untouched_input_records_are_passed_through_unchanged():
    doc = vector("base")
    out = run_case(doc)
    before = {r["id"]: r for r in doc["records"]}
    for r in out["records"]:
        if r["type"] == "observation" or r["id"] in ("msr_sales_volume", "msr_firm_margin"):
            assert r == before[r["id"]]
    assert out["case"] == doc["case"]


def test_records_of_other_types_pass_through_and_created_ids_do_not_clash():
    ref = {r["id"]: r for r in load(STREAMS / "w3.out.base.json")["records"]}
    doc = vector("base")
    doc["records"] = [ref["calc_price_change_a"], ref["ev_prices_a"]] + doc["records"]
    out = ok(run_case(doc))
    assert [r["id"] for r in out["records"] if r["type"] in ("calculation", "evidence")] == \
           ["calc_price_change_a", "calc_wholesale_cost_change", "calc_wholesale_cost_outcome", "ev_prices_a", "ev_wholesale_cost"]
    assert verdict_of(out)["calculation_ids"] == ["calc_wholesale_cost_change", "calc_wholesale_cost_outcome"]
    clash = copy.deepcopy(ref["calc_price_change_a"])
    clash["id"] = "calc_wholesale_cost_change"
    doc["records"].append(reseal(clash))
    with pytest.raises(InputError, match="уже занят"):
        run_case(doc)


def test_long_measurement_identifier_gives_valid_created_identifiers():
    doc = vector("base")
    for r in doc["records"]:
        if r["id"] == "msr_wholesale_cost":
            r["id"] = "msr_" + "w" * 60
            reseal(r)
    out = ok(run_case(doc))
    assert summary(out)[:2] == ("non_identifiable", "data_unavailable")
    assert all(len(rid) <= len("calc_") + 60 for rid in records(out, "calculation"))


def test_stale_signature_table_stops_model_scenarios(monkeypatch):
    """Если объявленная модель изменилась после фиксации таблицы, сценарий модели не обрабатывается."""
    from mc_core import joint, signatures
    signatures.clear_cache()
    joint.clear_cache()
    monkeypatch.setitem(declared.SHOCK_RANGES, "demand_up", (0.01, 0.40))
    try:
        with pytest.raises(engine.TableError):
            run_case(model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3}))
        assert summary(run_case(vector("base")))[1] == "data_unavailable"      # заданные гипотезы от таблицы не зависят
    finally:
        monkeypatch.undo()
        signatures.clear_cache()
        joint.clear_cache()


# ---------- явные ошибки входа ----------

def _mutations():
    def two_questions(d):
        d["case"]["questions"].append(dict(d["case"]["questions"][0], id="q_second"))

    def cost_unit(d):
        m = next(r for r in d["records"] if r["id"] == COST)
        m["cost"]["unit"] = "часов"
        reseal(m)

    def already_selected(d):
        m = next(r for r in d["records"] if r["id"] == COST)
        m["status"], m["selection_basis"] = "selected", {"rule": "x", "reason": "y", "alternatives": []}
        reseal(m)

    def dead_zone(d):
        m = next(r for r in d["records"] if r["id"] == VOLUME)
        m["resolution"]["dead_zone"] = 2.0
        reseal(m)

    def foreign_family(d):
        d["case"]["declared_families"].append({"id": "fam_other", "name": "другое", "description": "вне модели"})

    def foreign_hypothesis(d):
        d["case"]["questions"][0]["answers"][0]["hypothesis_ids"].append("hyp_unknown")

    def renamed_measurement(d):
        m = next(r for r in d["records"] if r["id"] == VOLUME)
        m["id"] = "msr_volume_other"
        reseal(m)

    def direction(d):
        d["direction"] = "out"

    def broken_hash(d):
        d["records"][0]["value"] = 1.0

    return {"two_questions": two_questions, "cost_unit": cost_unit, "already_selected": already_selected,
            "dead_zone": dead_zone, "foreign_family": foreign_family, "foreign_hypothesis": foreign_hypothesis,
            "renamed_measurement": renamed_measurement, "direction": direction, "broken_hash": broken_hash}


@pytest.mark.parametrize("name", sorted(_mutations()))
def test_unsupported_or_broken_input_is_explicit_error(name):
    doc = model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3})
    _mutations()[name](doc)
    with pytest.raises(InputError):
        run_case(doc)


def test_given_hypotheses_must_cover_question_and_be_open():
    """Ответ вопроса ссылается на гипотезу без записи, остальные гипотезы заданы: ядро не решает за вход, чьи это следствия.

    Валидатор 0.2.1 требует самодостаточной передачи: ссылка измерения (discriminates) на отсутствующую
    гипотезу отклоняется ещё на проверке входа кодом E_REF. Ссылки из ответов вопроса он допускает,
    поэтому собственная проверка ядра нужна именно для них.
    """
    dangling = vector("base")
    dangling["records"] = [r for r in dangling["records"] if r["id"] != "hyp_demand"]
    with pytest.raises(InputError, match="E_REF"):          # на гипотезу ещё ссылаются измерения
        run_case(dangling)
    with pytest.raises(InputError, match="без записей"):    # без проверки входа срабатывает проверка ядра
        run_case(dangling, check_input=False)
    doc = vector("base")
    doc["records"] = [r for r in doc["records"] if r["id"] != "hyp_demand"]
    for r in doc["records"]:
        if r["type"] == "measurement":
            r["discriminates"] = [d for d in r["discriminates"] if "hyp_demand" not in d["pair"]]
            reseal(r)
    assert validate(doc) == []                              # ссылка осталась только в ответе вопроса: вход допустим
    with pytest.raises(InputError, match="без записей"):
        run_case(doc)
    doc = vector("base")
    h = next(r for r in doc["records"] if r["id"] == "hyp_demand")
    h["state"] = "eliminated"
    h["eliminated_by"] = {"observation_ids": ["obs_cost_a_sep"], "implication_index": 0, "reason": "чужой цикл"}
    reseal(h)
    with pytest.raises(InputError):
        run_case(doc, check_input=False)


def test_two_implications_for_one_variable_are_input_error():
    """Валидатор 0.2.1: у гипотезы не больше одного следствия на переменную. Ядро отвергает такой вход и без проверки входа."""
    doc = vector("base")
    h = next(r for r in doc["records"] if r["id"] == "hyp_conduct")
    h["implications"].append({"variable": "wholesale_cost", "predicted": ["up"], "derived_by": "analytic"})
    reseal(h)
    with pytest.raises(InputError, match="E_HYP_STATE"):
        run_case(doc)
    with pytest.raises(InputError, match="несколько следствий для одной переменной"):
        run_case(doc, check_input=False)


def test_non_finite_numbers_are_input_error():
    """Валидатор 0.2.3 отклоняет NaN и бесконечность кодом E_SCHEMA; ядро возвращает это как ошибку входа."""
    for bad in (float("nan"), float("inf")):
        doc = vector("base")
        next(r for r in doc["records"] if r["id"] == "obs_cost_a_oct")["value"] = bad
        with pytest.raises(InputError, match="E_SCHEMA"):
            run_case(doc)


def test_determinate_answer_on_non_synthetic_data_is_reported_as_not_expressible():
    """Ось source_authenticity ядро не оценивает; контракт запрещает определённый вердикт с непроверенной осью."""
    def real(doc):
        for r in doc["records"]:
            if r["type"] == "observation":
                r["synthetic"] = False
                reseal(r)
        return doc

    with pytest.raises(NotExpressibleError):
        run_case(real(model_input("fam_linear_conduct", LINEAR, {"conduct_up": 0.3})))
    out = ok(run_case(real(model_input("fam_linear_conduct", LINEAR, {"cost_up": 0.2}))))      # отказ выразим
    v = verdict_of(out)
    assert v["data_basis"] == "real" and v["axes"]["source_authenticity"]["result"] == "not_assessed"
