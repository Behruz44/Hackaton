"""Общие функции тестов W6. Тесты читают фикстуры и пишут только во временные каталоги."""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from mc_contracts.hashing import content_hash

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "fixtures"
STREAMS = FIX / "streams"
VALID = sorted(p.stem for p in (FIX / "valid").glob("*.json"))
STOPS = ("protocol_complete", "budget_exhausted", "noise_limited", "data_unavailable", "non_identifiable",
         "model_rejected")
SPLIT = ("w3.out.base.json", "w4.out.json", "w5.out.insufficient.json")


def load(rel: str) -> dict:
    return json.loads((FIX / rel).read_text(encoding="utf-8"))


def valid(name: str) -> dict:
    return load(f"valid/{name}.json")


def stop_of(bundle: dict) -> str | None:
    return next((j["stop_condition"] for j in bundle["journal"] if j["action"] == "stopped"), None)


def reseal(record: dict) -> dict:
    record["content_hash"] = content_hash(record)
    return record


def record(doc: dict, rid: str) -> dict:
    return next(r for r in doc["records"] if r["id"] == rid)


def as_handoff(bundle: dict, stop: str | None = None) -> dict:
    """Записи и case пакета в виде передачи потока: журнал отброшен, его строит сборщик."""
    doc = {"schema_version": bundle["schema_version"], "stream": "w6", "direction": "in",
           "case": deepcopy(bundle["case"]), "records": deepcopy(bundle["records"])}
    if stop is not None:
        doc["stop_condition"] = stop
    return doc


def non_identifiable_handoff() -> dict:
    """Правило R7: ни одно объявленное измерение не различает оставшиеся объяснения."""
    doc = as_handoff(valid("bundle_valid"))
    h = record(doc, "hyp_cost_and_conduct")
    next(i for i in h["implications"] if i["variable"] == "firm_unit_margin_share")["predicted"] = ["flat", "down"]
    reseal(h)
    m = record(doc, "msr_firm_margin")
    m["discriminates"][0]["separable"] = "no"
    reseal(m)
    v = record(doc, "vrd_cost_only")
    v["measurements_that_would_identify"] = []
    reseal(v)
    return doc


def real_data_handoff() -> dict:
    """Тот же пример без пометки синтетики: проверяет, что пометка зависит от пакета, а не от шаблона."""
    doc = as_handoff(valid("bundle_valid"))
    doc["case"]["synthetic"] = False
    for r in doc["records"]:
        if r["type"] == "observation":
            r["synthetic"] = False
        elif r["type"] == "verdict":
            r["data_basis"] = "real"
        reseal(r)
    return doc


def selected_not_executed_handoff() -> dict:
    """Исследование в ходу: измерение выбрано, результатов ещё нет, вердикта по вопросу нет."""
    doc = load("streams/w3.in.base.json")
    m = record(doc, "msr_wholesale_cost")
    m["status"] = "selected"
    m["selection_basis"] = {"rule": "max_worst_case_pairs_per_cost", "reason": "разделяет пары при любом исходе",
                            "alternatives": ["msr_firm_margin"]}
    reseal(m)
    doc["records"] = [r for r in doc["records"] if r["id"] not in ("obs_cost_a_sep", "obs_cost_a_oct")]
    return doc


def depends_on_reading_handoff() -> dict:
    doc = load("streams/w6.in.json")
    claim = record(doc, "clm_price_rise")
    claim["readings"] = [{"id": "mom", "text": "к предыдущему месяцу"},
                         {"id": "yoy", "text": "к тому же месяцу прошлого года"}]
    reseal(claim)
    verdict = record(doc, "vrd_price_rise")
    verdict["status"] = "depends_on_reading"
    reseal(verdict)
    return doc


def refuted_handoff() -> dict:
    """Утверждение о росте на 30% при расчёте 25%: PROOF ENGINE опровергает."""
    doc = load("streams/w6.in.json")
    claim = record(doc, "clm_price_rise")
    claim["text"] = "Розничная цена товара X в регионе A в октябре выросла на 30% к сентябрю."
    claim["formal"]["value"] = 30.0
    reseal(claim)
    verdict = record(doc, "vrd_price_rise")
    verdict["status"] = "refuted"
    verdict["axes"]["formula_correctness"] = {"result": "fail", "note": "пересчёт даёт 25, заявлено 30"}
    reseal(verdict)
    return doc


def unusual_records_handoff() -> dict:
    """Корректные, но неудобные записи: два вопроса, категориальное наблюдение, отрицательное значение,
    знаки разметки и числа в текстах, параметр с именем, непригодным для тега."""
    doc = load("streams/w6.in.json")
    case = doc["case"]
    second = deepcopy(case["questions"][0])
    second["id"] = "q_second"
    second["text"] = "Второй вопрос: тот же набор объяснений | с *разметкой* и `кодом` [в скобках] <b>тег</b> #1"
    case["questions"].append(second)
    v2 = deepcopy(record(doc, "vrd_cost_only"))
    v2["id"] = "vrd_second"
    v2["subject"] = {"type": "question", "id": "q_second"}
    v2["limits"] = v2["limits"] + ["пороги: 2,0 и -5; диапазон 15000-19000; см. calc_cost_outcome, obs_missing_7 и 2031-01-01"]
    doc["records"].append(reseal(v2))
    base = record(doc, "obs_price_a_oct")
    cat = deepcopy(base)
    cat.update(id="obs_quality_a", variable="data_quality_grade", value=None, category="высокая (3 из 5)", unit="оценка")
    cat["uncertainty"] = None
    doc["records"].append(reseal(cat))
    neg = deepcopy(base)
    neg.update(id="obs_delta_a", variable="price_delta", value=-1250.5, unit="UZS/кг",
               uncertainty={"kind": "interval", "low": -1300.0, "high": -1200.0})
    doc["records"].append(reseal(neg))
    calc = deepcopy(record(doc, "calc_index_jevons"))
    calc["id"] = "calc_index_copy"
    calc["params"] = {"base": 100, "Примечание №2": "текст с числом 7", "flag": True}
    doc["records"].append(reseal(calc))
    h = record(doc, "hyp_cost")
    h["label"] = "Только рост издержек | вариант *A* (версия 2)"
    reseal(h)
    return doc
