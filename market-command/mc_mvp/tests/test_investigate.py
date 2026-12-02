"""F4 «Расследование»: регрессия на записанных реальных окнах, другие окна и наборы данных, отказы на неверном вводе.

Ожидаемые значения — из записанных файлов (handoffs/w3/real_*.json, evidence/integration/real_windows.json) и из
вывода вручную в комментариях; не из выхода проверяемой функции.
"""
from __future__ import annotations

import copy
import hashlib
import itertools
import json

import pytest

from mc_contracts.validate import validate
from mc_core.files import dump
from mc_model import real_case
from mc_mvp import CORE_TAG, VERSION
from mc_mvp import investigate as inv
from mc_mvp.provenance import ROOT

RECORDED = {   # записанные выходы ядра W3 для двух реальных окон «хлеб — мука первого сорта»
    ("2021-10", "2022-10"): "handoffs/w3/real_bread_flour1_202110_202210.json",
    ("2022-10", "2023-10"): "handoffs/w3/real_bread_flour1_202210_202310.json",
}
SUMMARY = "evidence/integration/real_windows.json"   # прогон W0 по всем 334 годовым окнам семи пар (created_at 19:00)


def ok(r: dict) -> dict:
    assert r["status"] == "ok", r["refusal_reason"]
    json.dumps(r, ensure_ascii=False, allow_nan=False)        # результат — чистый JSON
    assert [str(i) for i in validate(r["output"])] == []
    return r


@pytest.mark.parametrize("window", sorted(RECORDED))
def test_recorded_real_windows_are_reproduced_byte_for_byte(window):
    path = ROOT / RECORDED[window]
    r = ok(inv.run("bread_flour1", *window, []))
    assert dump(r["output"]) == path.read_text(encoding="utf-8")
    recorded = json.loads(path.read_text(encoding="utf-8"))
    vd = next(x for x in recorded["records"] if x["type"] == "verdict")
    assert r["verdict"] == vd
    assert (r["summary"]["status"], r["summary"]["stop_condition"], r["summary"]["answer"]) == \
        ("insufficient_evidence", "proxy_limited", None)
    assert r["summary"]["measurement_ids"] == ["msr_margin_share", "msr_sales_volume", "msr_upstream_cost"]
    assert r["core_output_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_all_334_declared_windows_match_the_recorded_run():
    """Каждое годовое окно каждой объявленной пары: sha256 выхода совпадает с записанным в прогоне W0."""
    doc = json.loads((ROOT / SUMMARY).read_text(encoding="utf-8"))
    assert doc["windows"] == len(doc["rows"]) == 334
    for row in doc["rows"]:
        r = inv.run(row["pair"], real_case._shift(row["t1"], 12), row["t1"], [], created_at=doc["created_at"])
        assert r["status"] == "ok", (row["case"], r["refusal_reason"])
        assert r["core_output_sha256"] == row["output_sha256"], row["case"]
        assert (r["summary"]["status"], r["summary"]["stop_condition"]) == (row["status"], row["stop_condition"])


def test_plan_for_recorded_window_hand_derived():
    """Окно 2021-10 → 2022-10. Бюджет 7 (real_pairs.json), выполнены цена (стоимость 0) и заместитель издержек (2):
    остаток 5. Минимальные достаточные наборы ядра: {объём, издержки}, {маржа, издержки}, {маржа, объём}.
    Стоимость недостающего: 5 + 2 = 7, 8 + 2 = 10, 8 + 5 = 13 — каждый дороже остатка 5."""
    plan = ok(inv.run("bread_flour1", "2021-10", "2022-10", []))["plan"]
    assert (plan["budget"], plan["spent"], plan["remaining"]) == (7.0, 2, 5.0)
    assert [(s["measurements"], s["cost_to_obtain"], s["within_remaining_budget"]) for s in plan["sets"]] == [
        (["msr_sales_volume", "msr_upstream_cost"], 7, False),
        (["msr_margin_share", "msr_upstream_cost"], 10, False),
        (["msr_margin_share", "msr_sales_volume"], 13, False)]
    assert plan["determinate_possible_on_this_data"] is False and plan["real_data_note"] == inv.REAL_NOTE
    proxy = [i for s in plan["sets"] for i in s["items"] if i["measurement"] == "msr_upstream_cost"]
    assert proxy and all(i["kind"] == "proxy" and i["obstacle"] == "proxy" for i in proxy)
    for s in plan["sets"]:   # условия наборов — сочетания исходов только измерений этого набора
        assert s["conditions"] and all(sorted(c["when"]) == s["measurements"] for c in s["conditions"])
        assert all(c["answer"] in ("conduct_changed", "conduct_unchanged") for c in s["conditions"])


@pytest.mark.parametrize("marked", [list(c) for n in range(4) for c in itertools.combinations(("cost", "margin", "volume"), n)])
def test_marking_data_without_numbers_changes_plan_not_verdict(marked):
    base = ok(inv.run("bread_flour1", "2021-10", "2022-10", []))
    r = ok(inv.run("bread_flour1", "2021-10", "2022-10", marked))
    assert r["output"] == base["output"] and r["available"] == sorted(marked) and r["entered"] == []
    for s in r["plan"]["sets"]:
        have = {i["data"] for i in s["items"] if i["marked_available"]}
        assert have == {i["data"] for i in s["items"]} & set(marked)
        assert s["cost_to_obtain"] == sum(i["declared_cost"] for i in s["items"] if not i["marked_available"])
        assert s["all_marked_available"] == ({i["data"] for i in s["items"]} <= set(marked))
    first = r["plan"]["sets"][0]
    if {"margin", "volume"} <= set(marked) or {"cost", "volume"} <= set(marked) or {"cost", "margin"} <= set(marked):
        assert first["all_marked_available"] and first["cost_to_obtain"] == 0   # набор целиком в силах — первым


def test_entered_volume_is_executed_by_the_core_as_manual_entry():
    """Объём 1200 → 1100 т: −8.33 %, интервал шума [−9.33, −7.33] целиком ниже −1 → исход down."""
    r = ok(inv.run("bread_flour1", "2021-10", "2022-10", ["volume"], values={"volume": [1200, 1100]}))
    s = r["summary"]
    assert s["executed"] == ["msr_retail_price", "msr_upstream_cost", "msr_sales_volume"] or \
        set(s["executed"]) == {"msr_retail_price", "msr_upstream_cost", "msr_sales_volume"}
    assert s["changes"]["msr_sales_volume"]["labels"] == ["down"]
    assert s["changes"]["msr_sales_volume"]["value"] == pytest.approx(-100 / 12, abs=1e-9)
    obs = [x for x in r["output"]["records"] if x["type"] == "observation" and x["variable"] == "sales_volume"]
    assert len(obs) == 2 and all(o["method"] == "manual_entry" and o["epistemic_status"] == "unverified"
                                 and o["synthetic"] is False for o in obs)
    m = next(x for x in r["output"]["records"] if x["id"] == "msr_sales_volume")
    assert m["cost"]["amount"] == 0 and m["availability"] == "available_public"
    assert r["entered"] == ["volume"] and s["status"] == "insufficient_evidence"


def test_direct_cost_replaces_the_proxy():
    r = ok(inv.run("bread_flour1", "2021-10", "2022-10", ["cost"], values={"cost": [100, 150]}))
    m = next(x for x in r["output"]["records"] if x["id"] == "msr_upstream_cost")
    assert "indicator" not in m and m["status"] == "executed"
    assert r["summary"]["signals"] == {} and r["summary"]["changes"]["msr_upstream_cost"]["proxy"] is False
    obs = [x for x in r["output"]["records"] if x["type"] == "observation" and x["variable"] == "upstream_cost"]
    assert sorted(o["value"] for o in obs) == [100.0, 150.0] and all(o["method"] == "manual_entry" for o in obs)


def test_determinate_answer_on_real_data_is_refused_with_reason():
    """Объём и маржа введены: ответ определился бы, но по несинтетическим данным контракт определённого вердикта не
    допускает — это отказ ядра с причиной, а не исключение и не вывод о поведении продавцов."""
    r = inv.run("bread_flour1", "2021-10", "2022-10", ["margin", "volume"],
                values={"volume": [1200, 1100], "margin": [0.2, 0.3]})
    assert r["status"] == "refused" and r["refusal_kind"] == "not_expressible"
    assert "ось подлинности источника" in r["refusal_reason"] and r["verdict"] is None


def synthetic_handoff(pair: dict, months: dict[str, tuple[float, float]]) -> dict:
    """Передача формата W1 с синтетическими ценами товара и входа (так испытания W2 подают известную истину)."""
    src = json.loads((ROOT / inv.OBSERVATIONS).read_text(encoding="utf-8"))
    recs = []
    for r in src["records"]:
        name, month = r["entity"]["product"], r["observed_period"]["start"][:7]
        if name in (pair["product"], pair["input"]) and month in months:
            r = copy.deepcopy(r)
            r["value"] = months[month][0 if name == pair["product"] else 1]
            r["synthetic"] = True
            r["method"] = "synthetic_generator"
            recs.append(r)
    return dict(src, records=recs)


def test_synthetic_observations_in_real_format_give_a_determinate_answer():
    pair = inv.pair_registry()["bread_flour1"]
    doc = synthetic_handoff(pair, {"2021-10": (100.0, 50.0), "2022-10": (120.0, 50.0)})
    r = ok(inv.run("bread_flour1", "2021-10", "2022-10", ["margin", "volume"], observations=doc,
                   values={"volume": [1000, 1000], "margin": [0.2, 0.3]}))
    assert r["output"]["case"]["synthetic"] is True and r["summary"]["data_basis"] == "synthetic"
    assert r["summary"]["status"] == "resolved_within_limits" and r["summary"]["answer"] in ("conduct_changed",
                                                                                               "conduct_unchanged")
    assert r["provenance"]["inputs"]["observations"]["path"] == "передано вызовом (словарь)"


@pytest.mark.parametrize("months", [3, 6, 24])
def test_other_window_lengths_work_and_are_marked_as_not_declared(months):
    end = inv.windows("beef_feed", months)[-1]          # последнее полное окно этой длины
    r = ok(inv.run("beef_feed", real_case._shift(end, months), end, []))
    assert r["window"]["months"] == months and r["window"]["declared_rule"] is False
    assert r["output"]["case"]["period"]["start"] == real_case._shift(end, months) + "-01"


def test_catalog_pairs_outside_real_pairs_are_marked():
    reg = inv.pair_registry()
    assert all(reg[p["id"]]["declared"] for p in inv._config()["pairs"])
    assert all(p["declared"] is (p["origin"] == inv.PAIRS) for p in reg.values())


BAD = [
    (("nope", "2021-10", "2022-10", []), "input"),
    ((None, "2021-10", "2022-10", []), "input"),
    (("bread_flour1", "2021-13", "2022-10", []), "input"),
    (("bread_flour1", "2021-1", "2022-10", []), "input"),
    (("bread_flour1", 202110, "2022-10", []), "input"),
    (("bread_flour1", "2022-10", "2022-10", []), "input"),
    (("bread_flour1", "2023-10", "2022-10", []), "input"),
    (("bread_flour1", "2010-10", "2022-10", []), "input"),
    (("bread_flour1", "2019-10", "2022-10", []), "window_incomplete"),
    (("bread_flour1", "2021-10", "2022-10", ["price"]), "input"),
    (("bread_flour1", "2021-10", "2022-10", ["cost", "cost"]), "input"),
    (("bread_flour1", "2021-10", "2022-10", "cost"), "input"),
    (("bread_flour1", "2021-10", "2022-10", [1]), "input"),
]


@pytest.mark.parametrize("args,kind", BAD)
def test_wrong_input_is_a_refusal_with_reason(args, kind):
    r = inv.run(*args)
    assert r["status"] == "refused" and r["refusal_kind"] == kind and r["refusal_reason"]
    assert r["verdict"] is None and r["provenance"]["mvp_version"] == VERSION
    json.dumps(r, ensure_ascii=False, allow_nan=False)


@pytest.mark.parametrize("values", [
    {"volume": [1, 2]},                         # не отмечено как имеющееся
    {"margin": [0.2, 1.0]}, {"margin": [-0.1, 0.2]}, {"cost": [0, 5]}, {"volume": [1, float("nan")]},
    {"volume": [1, float("inf")]}, {"volume": [True, 2]}, {"volume": ["1", 2]}, {"volume": [1]},
    {"price": [1, 2]}, [1, 2],
])
def test_wrong_values_are_refused(values):
    r = inv.run("bread_flour1", "2021-10", "2022-10", ["cost", "margin"] if "volume" in str(values) else
                ["cost", "margin", "volume"], values=values)
    assert r["status"] == "refused" and r["refusal_kind"] == "input"


def test_provenance_names_inputs_with_hashes():
    r = ok(inv.run("bread_flour1", "2021-10", "2022-10", []))
    p = r["provenance"]
    assert p["core_tag"] == CORE_TAG and p["inputs"]["pairs"]["path"] == "mc_model/real_pairs.json"
    assert p["inputs"]["observations"]["sha256"] == hashlib.sha256((ROOT / inv.OBSERVATIONS).read_bytes()).hexdigest()
    assert p["params"]["pair_id"] == "bread_flour1" and len(r["core_input_sha256"]) == 64


def test_windows_whitelist():
    w = inv.windows("bread_flour1")
    assert "2022-10" in w and "2023-10" in w and w == sorted(w)
    assert inv.windows("nope") == [] and inv.windows("bread_flour1", 0) == [] and inv.windows("bread_flour1", True) == []
