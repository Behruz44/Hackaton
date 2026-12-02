"""Тесты пересчёта индекса и сверки с сохранённой передачей на синтетическом файле.

ВНИМАНИЕ. Входы синтетические (mc_data/tests/synthetic_siat.py): это проверка конвейера, а не данные о ценах.
Ожидаемые числа товаров и значений — те же, выведенные вручную, что в тестах индекса (EXPECTED_N, EXPECTED_INDEX).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from mc_data import index, index_recalc
from mc_data.tests import synthetic_siat as syn


@pytest.fixture
def paths(tmp_path):
    p = syn.pipeline(tmp_path)
    p["index"] = tmp_path / "index.json"
    assert syn.cli(index.main, p["observations"], "--declared", p["declared"], "--products", p["journal"],
                   "-o", p["index"]) == 0
    return p


def run_recalc(tmp_path, paths, name="recalc"):
    out = tmp_path / f"{name}.json"
    code = syn.cli(index_recalc.main, "--observations", paths["observations"], "--index", paths["index"],
                   "--declared", paths["declared"], "--products", paths["journal"], "-o", out)
    return code, (json.loads(out.read_text(encoding="utf-8")) if out.exists() else None)


def test_recalculation_matches_every_stored_value(tmp_path, paths):
    code, r = run_recalc(tmp_path, paths)
    assert code == 0 and r["all_matched"] is True
    assert (r["values_expected"], r["values_in_handoff"], r["values_matched"], r["values_mismatched"]) == (12, 12, 12, 0)
    assert {b["id"]: b["n_products"] for b in r["baskets"]} == syn.EXPECTED_N
    assert {b["id"]: b["values_expected"] for b in r["baskets"]} == {"core": 4, "pair": 4, "seasonal": 4, "empty": 0}
    assert float(r["max_rel_diff"]) < 1e-12 and r["tolerance"] == "1e-9"
    assert (r["observations_in_handoff"], r["observations_differ_from_source"]) == (16, 0)
    assert r["label"]["in_note"] is True and "3 товара в базовой корзине" in r["label"]["expected"]
    assert r["mismatches"] == [] and r["calculations_not_expected"] == 0


def test_recalculation_does_not_call_the_index_module_or_the_registry_function():
    """Вторая реализация должна быть отдельной: из модуля индекса берётся только текст подписи."""
    text = Path(index_recalc.__file__).read_text(encoding="utf-8")
    assert "from .index import index_label, index_unit\n" in text
    code = text.split('"""', 2)[2]                                   # без описания модуля
    assert "calc.compute" not in code and "mc_contracts" not in code and "index.build" not in code


def tampered(tmp_path, paths, change) -> dict:
    doc = json.loads(paths["index"].read_text(encoding="utf-8"))
    change(doc)
    target = tmp_path / "tampered.index.json"
    target.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return {**paths, "index": target}


def calc_of(doc, basket, month):
    return next(r for r in doc["records"] if r["type"] == "calculation"
                and r["id"].startswith(f"calc_jevons_{basket}_{month.replace('-', '')}_"))


def _value(doc):
    calc_of(doc, "core", "2022-02")["output"]["value"] *= 1.000001          # расхождение 1e-6 при допуске 1e-9


def _inputs(doc):
    c = calc_of(doc, "pair", "2022-03")
    c["inputs"] = c["inputs"][2:] + c["inputs"][:2]


def _unit(doc):
    calc_of(doc, "seasonal", "2022-04")["output"]["unit"] = "индекс (2022-01 = 100)"


def _params(doc):
    calc_of(doc, "core", "2022-04")["params"] = {"base": 1000}


def _missing(doc):
    doc["records"].remove(calc_of(doc, "core", "2022-03"))


def _extra(doc):
    extra = copy.deepcopy(calc_of(doc, "core", "2022-03"))
    extra["id"] = "calc_jevons_other_202203_b202201_00000000"
    doc["records"].append(extra)


def _observation(doc):
    next(r for r in doc["records"] if r["type"] == "observation")["value"] += 1


def _note(doc):
    doc["note"] = doc["note"].replace("Не является официальным индексом потребительских цен (ИПЦ)", "Индекс цен")


TAMPERED = [
    ("значение изменено на миллионную долю", _value, {"values_matched": 11, "values_mismatched": 1}, "значение расходится"),
    ("входы расчёта переставлены", _inputs, {"values_matched": 11, "values_mismatched": 1}, "входы расчёта"),
    ("единица без пометки", _unit, {"values_matched": 11, "values_mismatched": 1}, "единица расчёта"),
    ("другой параметр базы", _params, {"values_matched": 11, "values_mismatched": 1}, "параметры расчёта"),
    ("расчёт удалён", _missing, {"values_in_handoff": 11, "values_mismatched": 1}, "нет расчёта в передаче"),
    ("лишний расчёт", _extra, {"values_in_handoff": 13, "calculations_not_expected": 1}, None),
    ("наблюдение в передаче индекса изменено", _observation, {"observations_differ_from_source": 1}, None),
    ("подпись убрана из примечания", _note, {"values_matched": 12}, None),
]


@pytest.mark.parametrize("what,change,counts,kind", TAMPERED, ids=[t[0] for t in TAMPERED])
def test_tampered_stored_handoff_is_reported(tmp_path, paths, what, change, counts, kind):
    code, r = run_recalc(tmp_path, tampered(tmp_path, paths, change))
    assert code == 1 and r["all_matched"] is False
    assert {k: r[k] for k in counts} == counts
    if kind is not None:
        assert len(r["mismatches"]) == 1 and kind in r["mismatches"][0]["kind"]
    if what.startswith("подпись"):
        assert r["label"]["in_note"] is False


def test_changed_observation_in_source_changes_the_expected_value(tmp_path, paths):
    """Пересчёт идёт от наблюдений: если наблюдение другое, сохранённое значение перестаёт совпадать."""
    doc = json.loads(paths["observations"].read_text(encoding="utf-8"))
    target = next(r for r in doc["records"] if r["entity"]["product"] == "Товар А"
                  and r["observed_period"]["start"].startswith("2022-02"))
    target["value"] = 250.0                                  # было 200
    other = tmp_path / "other.observations.json"
    other.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    code, r = run_recalc(tmp_path, {**paths, "observations": other})
    assert code == 1
    # затронуты core и pair за 2022-02; запись наблюдения в передаче индекса расходится с источником
    assert sorted((m["basket"], m["month"]) for m in r["mismatches"]) == [("core", "2022-02"), ("pair", "2022-02")]
    assert r["observations_differ_from_source"] == 1
    # Наибольшее расхождение — у пары: новое значение (2.5 · 1)^(1/2) = √2.5, сохранённое √2;
    # |√2 − √2.5| / √2.5 = 1 − √0.8 ≈ 0.10557. У core: 10^(1/3) против 2 — около 0.0717, меньше.
    assert float(r["max_rel_diff"]) == pytest.approx(1 - 0.8 ** 0.5, rel=1e-3)
    assert r["max_rel_diff_at"] == {"basket": "pair", "month": "2022-02"}


def test_unreadable_inputs_are_refused(tmp_path, paths, capsys):
    paths["index"].write_text("не JSON", encoding="utf-8")
    code, r = run_recalc(tmp_path, paths)
    assert code == 2 and r is None and "D_RECALC" in capsys.readouterr().err
