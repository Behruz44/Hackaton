"""Тесты аудита данных на синтетическом файле. Ожидаемые числа выведены вручную из таблицы GOODS.

ВНИМАНИЕ. Входы синтетические (mc_data/tests/synthetic_siat.py); это проверка конвейера, а не данные о ценах.

Вывод ожидаемых значений при пороге скачка 1.25 (грубый — 3, повтор — 3 периода):
  А 25, 64, 100, 200, 400, 300      пять скачков: 2.56, 1.5625, 2, 2 вверх и 0.75 вниз; грубых нет;
                                    вверх (200→400) и сразу вниз (400→300) — по объявленному правилу это возврат
  Б  –,  –,  50,  50, 12.5, 150     два скачка, оба грубые: 0.25 вниз и 12 вверх; вниз и сразу вверх — возврат
  В 10, 10,  10,  40,  10,  30      три скачка: 4 вверх (грубый), 0.25 вниз (грубый), 3 вверх (ровно 3 — не грубый);
                                    два возврата; значение 10 три месяца подряд — повтор
  Г  –,  –,   8,   8,   –,   8      скачков нет; 8 и 8 — только два месяца подряд
  Д 30,  –,  30,  60,  30,  30      два скачка: 2 вверх и 0.5 вниз — возврат; пара через пропуск без скачка
  Е  –,  –,   5,   –,   5,   5      скачков нет
"""
from __future__ import annotations

import copy
import json

import pytest

from mc_data import audit
from mc_data.tests import synthetic_siat as syn


def run_audit(tmp_path, paths, *extra, name="audit"):
    out, md = tmp_path / f"{name}.json", tmp_path / f"{name}.md"
    code = syn.cli(audit.main, paths["tidy"], "--journal", paths["journal"], "--declared", paths["declared"],
                   "-o", out, "--md", md, *extra)
    return code, out, md


@pytest.fixture
def paths(tmp_path):
    return syn.pipeline(tmp_path)


def test_audit_counts_match_hand_count(tmp_path, paths):
    before = paths["tidy"].read_bytes()
    code, out, md = run_audit(tmp_path, paths)
    assert code == 0 and paths["tidy"].read_bytes() == before
    a = json.loads(out.read_text(encoding="utf-8"))
    assert a["thresholds"]["jump_ratio"] == "1.25" and a["thresholds"]["gross_jump_ratio"] == "3"
    assert a["thresholds"]["repeat_run"] == 3 and a["input_modified"] is False
    assert a["grid"] == {"periods": 6, "first": "2021-11", "last": "2022-04", "months_missing_in_every_series": []}
    assert a["counts"] == {
        "series": 6, "points": 27, "grid_cells": 36, "absent_cells": 9, "absent_leading": 6, "absent_internal": 3,
        "absent_trailing": 0, "series_complete": 2, "series_with_absent": 4, "duplicates": 0, "unit_changes": 0,
        "jumps": 12, "gross_jumps": 4, "jump_pairs_across_gaps": 0, "spike_and_return": 5, "repeats": 1}
    assert a["journal_consistency"] == {"journal_missing": 9, "absent_cells": 9, "journal_rows": 27,
                                        "flat_file_rows": 27, "match": True}
    assert a["first_observation"] == [{"first": "2021-11", "series": 3, "codes": ["001", "003", "005"]},
                                      {"first": "2022-01", "series": 3, "codes": ["0002", "0004", "006"]}]
    assert a["absent_by_period"] == [
        {"period": "2021-11", "series_absent": 3, "codes": ["0002", "0004", "006"]},
        {"period": "2021-12", "series_absent": 4, "codes": ["0002", "0004", "005", "006"]},
        {"period": "2022-02", "series_absent": 1, "codes": ["006"]},
        {"period": "2022-03", "series_absent": 1, "codes": ["0004"]}]
    d = next(s for s in a["series"] if s["code"] == "0004")
    assert (d["points"], d["first"], d["last"], d["absent"], d["leading_absent"], d["trailing_absent"]) == (3, "2022-01", "2022-04", 3, 2, 0)
    assert d["internal_gaps"] == [{"from": "2022-03", "to": "2022-03", "periods": 1}]
    assert d["absent_periods"] == [{"from": "2021-11", "to": "2021-12", "periods": 2}, {"from": "2022-03", "to": "2022-03", "periods": 1}]
    assert [(s["code"], s["seasonal"]) for s in a["series"]] == [("001", False), ("0002", False), ("003", False),
                                                                 ("0004", False), ("005", True), ("006", True)]
    assert a["units"]["by_unit"] == [{"unit": "сум/10 шт", "series": 1, "codes": ["0004"]},
                                     {"unit": "сум/кг", "series": 4, "codes": ["001", "0002", "005", "006"]},
                                     {"unit": "сум/л", "series": 1, "codes": ["003"]}]
    assert [f["code"] for f in a["units"]["unit_in_name_differs_from_metadata"]] == ["003", "0004"]
    assert a["alphabets"]["cyrillic_letter_in_period_keys"] == {"keys": [f"2021-{syn.CYR}11", f"2021-{syn.CYR}12"],
                                                                "count": 2, "places": 12}
    assert len(a["alphabets"]["mixed_script_words"]) == 4

    j = a["jumps"]
    assert j["by_class"] == {"nonseasonal": 10, "seasonal": 2, "unclassified": 0}
    assert [(e["code"], e["jumps"], e["gross"]) for e in j["by_series"]] == [
        ("001", 5, 0), ("003", 3, 2), ("0002", 2, 2), ("005", 2, 0)]
    first = j["findings"][0]
    assert (first["code"], first["previous_period"], first["period"], first["previous_value"], first["value"],
            first["direction"], first["pct_change"], first["gross"]) == ("001", "2021-11", "2021-12", 25, 64, "rise", 156.0, False)
    fall = next(f for f in j["findings"] if f["code"] == "0002" and f["period"] == "2022-03")
    assert (fall["direction"], fall["pct_change"], fall["gross"]) == ("fall", -75.0, True)
    exactly_three = next(f for f in j["findings"] if f["code"] == "003" and f["period"] == "2022-04")
    assert (exactly_three["pct_change"], exactly_three["gross"]) == (200.0, False)        # ровно в 3 раза — не больше порога
    s = a["suspicious"]
    assert [(x["code"], x["period"], x["direction"]) for x in s["spike_and_return"]] == [
        ("001", "2022-03", "rise"), ("0002", "2022-03", "fall"), ("003", "2022-02", "rise"), ("003", "2022-03", "fall"),
        ("005", "2022-02", "rise")]
    assert (s["spike_and_return"][0]["previous_value"], s["spike_and_return"][0]["value"],
            s["spike_and_return"][0]["next_value"]) == (200, 400, 300)
    assert s["repeats"] == [{"code": "003", "product": "Товар В (1 литр)", "region": syn.REGION,
                             "variable": "retail_price_stores", "value": 10, "periods": 3, "from": "2021-11", "to": "2022-01"}]
    assert len(s["gross_jumps"]) == 4

    text = md.read_text(encoding="utf-8")
    assert "Рядов: 6. Точек (значений): 27." in text and "Скачков: 12 — несезонные ряды 10, сезонные 2." in text
    assert "изменение более чем в 1.25 раза" in text and "| 0004 | Товар Г (10 штук) | 3 | 3 | 2021-11…2021-12; 2022-03 |" in text


def test_pair_across_a_gap_is_listed_separately_and_not_counted(tmp_path):
    doc = copy.deepcopy(syn.document())
    doc[0]["data"][5]["2022-M03"] = 50.0          # Е: 5, пропуск, 50, 5 — рост через пропуск и падение в 10 раз
    paths = syn.pipeline(tmp_path, doc)
    code, out, _ = run_audit(tmp_path, paths)
    assert code == 0
    a = json.loads(out.read_text(encoding="utf-8"))
    assert a["counts"]["jump_pairs_across_gaps"] == 1 and a["counts"]["jumps"] == 13 and a["counts"]["gross_jumps"] == 5
    (pair,) = a["jumps"]["pairs_across_gaps"]
    assert (pair["code"], pair["previous_period"], pair["period"], pair["pct_change"]) == ("006", "2022-01", "2022-03", 900.0)
    assert a["counts"]["spike_and_return"] == 5       # те же пять: через пропуск возврат не считается


def test_thresholds_must_be_declared(tmp_path, paths, capsys):
    out = tmp_path / "no_threshold.json"
    assert syn.cli(audit.main, paths["tidy"], "-o", out) == 2
    assert syn.cli(audit.main, paths["tidy"], "--jump-ratio", "1", "--gross-jump-ratio", "3", "--repeat-run", "3", "-o", out) == 2
    assert syn.cli(audit.main, paths["tidy"], "--jump-ratio", "2", "--gross-jump-ratio", "2", "--repeat-run", "3", "-o", out) == 2
    assert syn.cli(audit.main, paths["tidy"], "--jump-ratio", "2", "--gross-jump-ratio", "3", "--repeat-run", "1", "-o", out) == 2
    assert capsys.readouterr().err.count("D_USAGE") == 4 and not out.exists()
    # пороги параметрами, без журнала и объявления: коды и классы неизвестны, и это видно в отчёте
    assert syn.cli(audit.main, paths["tidy"], "--jump-ratio", "2.5", "--gross-jump-ratio", "3", "--repeat-run", "2", "-o", out) == 0
    a = json.loads(out.read_text(encoding="utf-8"))
    assert a["journal_consistency"] is None and a["alphabets"] is None
    assert a["jumps"]["by_class"] == {"nonseasonal": 0, "seasonal": 0, "unclassified": a["counts"]["jumps"]}
    # порог 2.5: А 25→64 (2.56); Б 50→12.5 и 12.5→150; В 10→40, 40→10, 10→30 — шесть скачков
    assert a["counts"]["jumps"] == 6


def test_journal_that_disagrees_with_flat_file_is_refused(tmp_path, paths, capsys):
    journal = json.loads(paths["journal"].read_text(encoding="utf-8"))
    journal["missing"].pop()
    paths["journal"].write_text(json.dumps(journal, ensure_ascii=False), encoding="utf-8")
    code, out, md = run_audit(tmp_path, paths)
    err = capsys.readouterr().err
    assert code == 2 and "D_AUDIT" in err and "пропуск только в плоском файле: 006 2022-02" in err
    assert not out.exists() and not md.exists()
