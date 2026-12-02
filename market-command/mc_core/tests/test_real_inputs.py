"""Что вердикт говорит об измерениях и пределах вывода; два реальных входа «хлеб — мука первого сорта».

Реальные входы лежат в evidence/w3/inputs (их собрал владелец модели сборщиком mc_model/real_case.py из
наблюдений потока W1). Ядро их не готовит и не меняет. Ожидаемые исходы ниже выведены вручную из значений
наблюдений во входе и из таблицы следствий модели 0.3.0 (таблица — в комментарии test_engine.py), а не из
выхода ядра.
"""
from __future__ import annotations

import pytest

from mc_contracts.validate import validate
from mc_core import CORE_VERSION
from mc_core.engine import CONTRADICTION_LIMIT, DECLARED_MODEL_LIMIT, PROXY_LIMIT, SYNTHETIC_LIMIT, run_case, verdict_of
from mc_model.scenario import example

from .helpers import IDS, ROOT, VECTORS, alive, executed, load, pattern_input, records, reseal, summary, vector

PRICE, COST, VOLUME, MARGIN = IDS
REAL_INPUTS = ROOT / "evidence" / "w3" / "inputs"

# ---------------------------------------------------------------------------------------------------------
# Вывод вручную. Изменение — (t1 − t0) / t0 · 100 %. Порог dead_zone 1.0 п.п., объявленная полуширина шума
# 1.0 п.п. (в описании измерения названа допущением): исход up однозначен, если изменение − 1.0 > 1.0.
#
# real_bread_flour1_202110_202210 (октябрь 2022 к октябрю 2021), сум/кг:
#   цена хлеба        3205.9 → 5142.5:  1936.6 / 3205.9 = 0.60407…  → +60.41 %; интервал [59.41, 61.41] → {up}
#   цена муки (зам.)  4405.5 → 6844.6:  2439.1 / 4405.5 = 0.55365…  → +55.36 %; интервал [54.36, 56.36] → {up}
# real_bread_flour1_202210_202310 (октябрь 2023 к октябрю 2022), сум/кг:
#   цена хлеба        5142.5 → 6072.2:   929.7 / 5142.5 = 0.18079…  → +18.08 %; интервал [17.08, 19.08] → {up}
#   цена муки (зам.)  6844.6 → 7122.1:   277.5 / 6844.6 = 0.04054…  →  +4.05 %; интервал [ 3.05,  5.05] → {up}
#
# В обоих входах цена и издержки открыты (стоимость 0 и 2, бюджет 7), объём и маржа — только по запросу.
# Порядок: цена бесплатна и идёт первой, затем издержки — единственное оставшееся открытое измерение.
#   цена up     исключает восемь гипотез, у которых цена не допускает up: hyp_none (f), hyp_demand_down (df),
#               hyp_cost_down (d), hyp_cost_down_demand_down (d), hyp_conduct_down (d),
#               hyp_conduct_down_demand_down (d), hyp_cost_down_conduct_down (d),
#               hyp_cost_down_conduct_down_demand_down (d); остаётся 19;
#   издержки up оставляют только гипотезы с издержками up — девять hyp_cost_up*: три «не менялось»
#               (hyp_cost_up, hyp_cost_up_demand_up, hyp_cost_up_demand_down) и шесть «изменилось»
#               (hyp_cost_up_conduct_up*, hyp_cost_up_conduct_down*).
# Остаются объём и маржа. У hyp_cost_up_demand_up («не менялось») и у hyp_cost_up_conduct_up_demand_up,
# hyp_cost_up_conduct_down_demand_up («изменилось») объём и маржа допускают любой исход (dfu | dfu): при любом
# сочетании исходов объёма и маржи остаются гипотезы с обоими ответами. Ответ недостижим — правило R7:
# non_identifiable / non_identifiable, список измерений пуст. Первая по идентификаторам разноответная пара с
# одинаковыми следствиями — hyp_cost_up_conduct_down_demand_up и hyp_cost_up_demand_up.
#
# Ядро 0.4.0, контракты 0.3.0 (заменяет вывод выше начиная со строки «издержки up оставляют»). Измерение издержек
# помечено indicator = proxy (mc_model/real_pairs.json 0.2.0): по правилу P1 его исход up записывается как сигнал
# и гипотез не исключает. Остаются 19 гипотез (27 минус восемь, исключённых ценой). Открытые измерения: заместитель
# издержек, объём и маржа (по запросу). По совместным исходам минимальных достаточных наборов три: {объём, маржа},
# {издержки, объём}, {издержки, маржа}; M* = {издержки, объём, маржа}. Кандидатов продолжения нет (объём и маржа
# не открыты), в M* нет открытых дороже бюджета и нет шумных, есть заместитель — правило RP:
# insufficient_evidence / proxy_limited, список = M*. Ответ ядро 0.3.0 называло недостижимым (R7) — это одно из
# 185 окон, где причина отказа была названа неверно.
# Наблюдения не синтетические: data_basis = real, ось source_authenticity — not_assessed.
# Часы: created_at 19:10, четыре расчёта 19:11–19:14, вердикт 19:15.
# ---------------------------------------------------------------------------------------------------------
REAL = {
    "real_bread_flour1_202110_202210": {
        "price": (3205.9, 5142.5, 60.41), "cost": (4405.5, 6844.6, 55.36), "months": "2022-10 к 2021-10"},
    "real_bread_flour1_202210_202310": {
        "price": (5142.5, 6072.2, 18.08), "cost": (6844.6, 7122.1, 4.05), "months": "2023-10 к 2022-10"},
}
COST_UP_HYPOTHESES = [
    "hyp_cost_up", "hyp_cost_up_conduct_down", "hyp_cost_up_conduct_down_demand_down",
    "hyp_cost_up_conduct_down_demand_up", "hyp_cost_up_conduct_up", "hyp_cost_up_conduct_up_demand_down",
    "hyp_cost_up_conduct_up_demand_up", "hyp_cost_up_demand_down", "hyp_cost_up_demand_up",
]


def ok(out: dict) -> dict:
    assert [str(i) for i in validate(out)] == []
    return out


def real_input(name: str) -> dict:
    path = REAL_INPUTS / f"{name}.json"
    if not path.exists():
        pytest.skip("реальные входы evidence/w3/inputs не входят в поставку ядра")
    return load(path)


def measurement_lines(v: dict) -> list[str]:
    return [a for a in v["assumptions"] if a.startswith("измерение ")]


@pytest.mark.parametrize("name", sorted(REAL))
def test_real_input_values_are_the_ones_used_in_hand_derivation(name):
    """Комментарий с выводом относится к этим файлам: значения наблюдений, пороги, доступность и бюджет те же."""
    doc, want = real_input(name), REAL[name]
    assert [str(i) for i in validate(doc)] == []
    obs = records(doc, "observation")
    for var, key in (("retail_price", "price"), ("upstream_cost", "cost")):
        t0, t1, pct = want[key]
        assert (obs[f"obs_{var}_t0"]["value"], obs[f"obs_{var}_t1"]["value"]) == (t0, t1)
        assert (t1 - t0) / t0 * 100 == pytest.approx(pct, abs=0.005)          # проценты в комментарии посчитаны верно
        assert (t1 - t0) / t0 * 100 - 1.0 > 1.0                               # интервал шума целиком выше порога
    msrs = records(doc, "measurement")
    assert {m: msrs[m]["availability"] for m in IDS} == {PRICE: "available_public", COST: "available_public",
                                                         VOLUME: "requires_request", MARGIN: "requires_request"}
    assert {m: msrs[m]["cost"]["amount"] for m in IDS} == {PRICE: 0, COST: 2, VOLUME: 5, MARGIN: 8}
    assert all(msrs[m]["resolution"]["dead_zone"] == 1.0 and msrs[m]["resolution"]["noise_halfwidth"] == 1.0
               for m in (PRICE, COST))
    assert doc["case"]["budget"]["amount"] == 7.0 and doc["case"]["synthetic"] is False
    assert all(o["synthetic"] is False for o in obs.values())


@pytest.mark.parametrize("name", sorted(REAL))
def test_real_input_is_refused_as_proxy_limited(name):
    """Цена up; издержки — заместитель (сигнал up, гипотез не исключает); остаются 19 гипотез: RP, список = M*."""
    doc, want = real_input(name), REAL[name]
    assert records(doc, "measurement")[COST].get("indicator") == "proxy"
    out = ok(run_case(doc))
    assert executed(out) == [PRICE, COST]
    calcs, msrs = records(out, "calculation"), records(out, "measurement")
    assert calcs["calc_retail_price_change"]["output"]["value"] == pytest.approx(want["price"][2], abs=0.005)
    assert calcs["calc_upstream_cost_change"]["output"]["value"] == pytest.approx(want["cost"][2], abs=0.005)
    assert msrs[PRICE]["outcome"]["labels"] == ["up"] and msrs[COST]["outcome"]["labels"] == ["up"]
    assert msrs[VOLUME]["status"] == "candidate" and msrs[MARGIN]["status"] == "candidate"
    assert len(alive(out)) == 19 and set(COST_UP_HYPOTHESES) < set(alive(out))
    hyps = records(out, "hypothesis")
    assert all(not h["eliminated_by"] or h["eliminated_by"]["observation_ids"][0].startswith("obs_retail_price")
               for h in hyps.values())                                     # заместитель основанием исключения не служит
    assert summary(out) == ("insufficient_evidence", "proxy_limited", None)
    v = verdict_of(out)
    assert v["id"] == "vrd_conduct" and v["issued_at"] == "2026-11-25T19:15:00Z"
    assert v["what_would_suffice"]["measurement_ids"] == [MARGIN, VOLUME, COST]
    assert v["measurements_that_would_identify"] == []
    from . import reference
    exp = reference.expected(out)
    assert exp["rule"] == "RP" and exp["minimal"] == [[MARGIN, VOLUME], [MARGIN, COST], [VOLUME, COST]]
    assert v["data_basis"] == "real" and v["axes"]["source_authenticity"]["result"] == "not_assessed"
    assert v["axes"]["causal_interpretation"]["result"] == "not_assessed"
    text = v["what_would_suffice"]["description"]
    assert "Определённый ответ не выдаётся" in text and "Сигнал показателя-заместителя" in text
    assert "определённого вывода о поведении продавцов вердикт не содержит" in text
    assert v["computed_by"] == {"engine": "discrimination", "version": CORE_VERSION}


@pytest.mark.parametrize("name", sorted(REAL))
def test_real_verdict_carries_declared_measurement_descriptions_verbatim(name):
    """Описания выполненных измерений из входа стоят в assumptions дословно: заместитель и допущение о шуме видны."""
    doc = real_input(name)
    declared_text = {m["id"]: m["description"] for m in records(doc, "measurement").values()}
    v = verdict_of(run_case(doc))
    assert measurement_lines(v) == [f"измерение {PRICE}: {declared_text[PRICE]}", f"измерение {COST}: {declared_text[COST]}"]
    # что именно объявил вход (текст принадлежит входу; ядро его не разбирает — см. тест с произвольным текстом ниже)
    months = REAL[name]["months"]
    assert declared_text[PRICE] == ("Изменение средней цены «Хлеб пшеничный из муки 1-го сорта» в магазинах, "
                                    f"{months}, в процентах. Объявленная полуширина шума 1.0 п.п. — допущение.")
    assert declared_text[COST] == (
        f"Изменение розничной цены «Мука пшеничная первого сорта», {months}, в процентах — показатель-заместитель "
        "издержек производства «Хлеб пшеничный из муки 1-го сорта». Закупочная цена производителя и прочие издержки "
        "не наблюдаются. Объявленная полуширина шума 1.0 п.п. — допущение.")
    # невыполненные измерения в допущения не попадают
    assert not any(VOLUME in line or MARGIN in line for line in measurement_lines(v))


@pytest.mark.parametrize("name", sorted(REAL))
def test_real_verdict_has_declared_model_limit_and_no_synthetic_note(name):
    v = verdict_of(run_case(real_input(name)))
    assert v["limits"] == [DECLARED_MODEL_LIMIT, PROXY_LIMIT, CONTRADICTION_LIMIT]
    assert DECLARED_MODEL_LIMIT == ("вывод сделан в рамках объявленной модели и описанных допущений об измерениях; "
                                    "причин изменения цен и поведения конкретных продавцов не устанавливает")
    assert SYNTHETIC_LIMIT not in v["limits"]
    assert not any("синтетическ" in text for text in v["limits"] + v["assumptions"])
    assert "синтетическ" not in v["axes"]["source_authenticity"]["note"]


# ---------- общее правило, без реальных файлов ----------

AWKWARD = {
    PRICE: "Цена {id} с фигурными скобками {description} и %s, «кавычками» и \"кавычками\"",
    COST: "  пробелы по краям и перевод\nстроки внутри  ",
    VOLUME: "объём: не должен попасть в вердикт, если измерение не выполнено",
    MARGIN: "маржа: не должна попасть в вердикт, если измерение не выполнено",
}


def described(doc: dict, texts: dict) -> dict:
    for r in doc["records"]:
        if r["type"] == "measurement":
            r["description"] = texts[r["id"]]
            reseal(r)
    return doc


def non_synthetic(doc: dict, *, observations: bool = True) -> dict:
    doc["case"]["synthetic"] = False
    for r in doc["records"]:
        if r["type"] == "observation" and observations:
            r["synthetic"] = False
            reseal(r)
    return doc


def test_descriptions_of_executed_measurements_are_copied_without_interpretation():
    """Любой текст описания переносится как есть, в порядке выполнения; ключевые слова не ищутся и не нужны."""
    out = ok(run_case(described(pattern_input({PRICE: "up", COST: "up"}), AWKWARD)))
    assert executed(out) == [PRICE, COST]
    assert measurement_lines(verdict_of(out)) == [f"измерение {PRICE}: {AWKWARD[PRICE]}", f"измерение {COST}: {AWKWARD[COST]}"]
    # три выполненных измерения: порядок строк — порядок выполнения, а не порядок идентификаторов
    out = ok(run_case(described(example(), AWKWARD)))
    assert executed(out) == [PRICE, COST, VOLUME] and sorted(executed(out)) != executed(out)
    assert measurement_lines(verdict_of(out)) == [f"измерение {m}: {AWKWARD[m]}" for m in (PRICE, COST, VOLUME)]


def test_no_measurement_lines_when_nothing_is_executed():
    out = ok(run_case(described(pattern_input({}), AWKWARD)))
    assert executed(out) == [] and measurement_lines(verdict_of(out)) == []


def test_measurement_descriptions_are_listed_for_given_hypotheses_too():
    """Правило не зависит от того, заданы гипотезы во входе или созданы ядром: эталонные векторы — с заданными."""
    for name in VECTORS:
        doc = vector(name)
        declared_text = {m["id"]: m["description"] for m in records(doc, "measurement").values()}
        out = run_case(doc)
        assert measurement_lines(verdict_of(out)) == [f"измерение {m}: {declared_text[m]}" for m in executed(out)]


def test_synthetic_case_keeps_synthetic_note_and_gets_no_declared_model_limit():
    for doc in [vector(name) for name in VECTORS] + [example(), pattern_input({PRICE: "up", COST: "up"}), pattern_input({})]:
        assert doc["case"]["synthetic"] is True
        out = run_case(doc)
        v = verdict_of(out)
        proxy = [PROXY_LIMIT] if any(m.get("indicator") == "proxy" and m["status"] == "executed"
                                     for m in records(out, "measurement").values()) else []
        assert v["limits"] == [SYNTHETIC_LIMIT] + proxy + [CONTRADICTION_LIMIT]
    assert SYNTHETIC_LIMIT == "синтетические данные: вердикт относится к сценарию, а не к реальному рынку"


def test_declared_model_limit_follows_case_flag_and_synthetic_note_follows_data():
    """Предел несинтетического кейса зависит только от case.synthetic; пометка о синтетике — от кейса и наблюдений."""
    # кейс и наблюдения не синтетические
    v = verdict_of(ok(run_case(non_synthetic(pattern_input({PRICE: "up", COST: "up"})))))
    assert v["data_basis"] == "real" and v["limits"] == [DECLARED_MODEL_LIMIT, CONTRADICTION_LIMIT]
    # кейс не синтетический, измерения не выполнялись: предел есть, пометки о синтетике нет
    v = verdict_of(ok(run_case(non_synthetic(pattern_input({})))))
    assert v["data_basis"] == "none" and v["limits"] == [DECLARED_MODEL_LIMIT, CONTRADICTION_LIMIT]
    # кейс объявлен несинтетическим, а использованные наблюдения синтетические: стоят обе строки
    v = verdict_of(ok(run_case(non_synthetic(pattern_input({PRICE: "up", COST: "up"}), observations=False))))
    assert v["data_basis"] == "synthetic" and v["limits"] == [SYNTHETIC_LIMIT, DECLARED_MODEL_LIMIT, CONTRADICTION_LIMIT]
    # кейс синтетический, наблюдения помечены несинтетическими: пометка о синтетике по объявлению кейса
    doc = pattern_input({PRICE: "up", COST: "up"})
    for r in doc["records"]:
        if r["type"] == "observation":
            r["synthetic"] = False
            reseal(r)
    v = verdict_of(ok(run_case(doc)))
    assert v["data_basis"] == "real" and v["limits"] == [SYNTHETIC_LIMIT, CONTRADICTION_LIMIT]


def test_core_version_is_written_to_verdict_and_note():
    assert CORE_VERSION == "0.4.0"
    out = run_case(vector("base"))
    assert verdict_of(out)["computed_by"]["version"] == CORE_VERSION and f"mc_core {CORE_VERSION}:" in out["note"]
