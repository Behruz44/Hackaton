"""Тесты заготовки адаптера и команды проверки выхода адаптера.

ВНИМАНИЕ. Входы синтетические и создаются внутри тестов: это проверка конвейера, а не образец формата
какого-либо источника и не данные о ценах.
"""
from __future__ import annotations

import json

import pytest

from mc_contracts.validate import validate
from mc_data import convert, snapshot
from mc_data.adapters import _template as template
from mc_data.adapters import check
from mc_data.tests import synthetic_siat as syn

LONG_CSV = (
    "code,product,period,value\n"
    "A1,Синтетический товар один,2022-01,100.5\n"
    "A1,Синтетический товар один,2022-02,0\n"          # ноль: до решения — отказ, после — пропуск
    "A1,Синтетический товар один,2022-03,120\n"
    "B2,Синтетический товар два,2022-01,\n"            # пусто — нет наблюдения
    "B2,Синтетический товар два,2022-02,7.25\n"
    "B2,Синтетический товар два,2022-03,7.50\n"
)


def run_template(tmp_path, text: str, name: str = "long"):
    directory = tmp_path / name
    directory.mkdir()
    raw = directory / "long.csv"
    raw.write_bytes(text.encode("utf-8"))
    tidy, journal = tmp_path / f"{name}.tidy.csv", tmp_path / f"{name}.journal.json"
    code = syn.cli(template.main, raw, "--region", syn.REGION, "-o", tidy, "--journal", journal)
    return code, raw, tidy, journal


@pytest.fixture
def decided(monkeypatch):
    """Решения по источнику, без которых заготовка не работает: единица и смысл нуля."""
    monkeypatch.setattr(template, "UNIT", "сум/кг")
    monkeypatch.setattr(template, "ZERO_MEANS", "missing")


def test_template_refuses_until_decisions_are_written(tmp_path, monkeypatch, capsys):
    code, _, tidy, journal = run_template(tmp_path, LONG_CSV, "no_unit")
    assert code == 2 and "единица измерения не задана" in capsys.readouterr().err
    monkeypatch.setattr(template, "UNIT", "сум/кг")
    code, _, tidy, journal = run_template(tmp_path, LONG_CSV, "no_zero_rule")
    assert code == 2 and "ZERO_MEANS" in capsys.readouterr().err and not tidy.exists() and not journal.exists()


def test_template_output_passes_check_and_the_contract_validator(tmp_path, decided, capsys):
    code, raw, tidy, journal_path = run_template(tmp_path, LONG_CSV)
    assert code == 0
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    assert journal["counts"] == {"products": 2, "cells": 6, "rows": 4, "missing": 2, "findings": 2}
    assert [(m["code"], m["period"], m["raw_value"], m["locator"]) for m in journal["missing"]] == [
        ("A1", "2022-02", "0", "line:3"), ("B2", "2022-01", "", "line:5")]
    lines = tidy.read_text(encoding="utf-8").splitlines()
    assert lines[1] == f"Синтетический товар один,{syn.REGION},2022-01-01,2022-01-31,retail_price,100.5,сум/кг,long.csv,line:2,"
    assert lines[4].split(",")[5] == "7.50"                                    # запись числа как в источнике
    capsys.readouterr()
    assert syn.cli(check.main, tidy, journal_path) == 0
    assert capsys.readouterr().out.startswith("OK: ячеек 6 = строк 4 + пропусков 2")

    terms = tmp_path / "terms.txt"
    terms.write_text("Синтетика для проверки конвейера.\n", encoding="utf-8")
    assert syn.cli(snapshot.main, raw.parent, "--source-name", "synthetic_template_check", "--url",
                   "https://example.invalid/long.csv", "--license-file", terms, "--retrieved-at", syn.T_RETRIEVED,
                   "--synthetic") == 0
    observations = tmp_path / "observations.json"
    assert syn.cli(convert.main, tidy, "--manifest", raw.parent / "manifest.json", "--availability", "retrieved_at",
                   "--synthetic", "-o", observations) == 0
    doc = json.loads(observations.read_text(encoding="utf-8"))
    assert validate(doc) == [] and len(doc["records"]) == 4


@pytest.mark.parametrize("what,old,new,fragment", [
    ("десятичная запятая", "100.5", '"100,5"', "не разобрано"),
    ("пробел между разрядами", "120\n", "1 200\n", "не разобрано"),
    ("неизвестный знак пропуска", "7.25", "н/д", "не разобрано"),
    ("отрицательное значение", "7.25", "-7.25", "отрицательное значение"),
    ("квартал вместо месяца", "2022-03,7.50", "2022-Q1,7.50", "период"),
    ("дубль строки", "B2,Синтетический товар два,2022-03,7.50\n",
     "B2,Синтетический товар два,2022-03,7.50\nB2,Синтетический товар два,2022-03,7.60\n", "дубль"),
    ("один код, два названия", "B2,Синтетический товар два,2022-03", "B2,Синтетический товар три,2022-03", "два названия"),
    ("одно название у двух кодов", "B2,Синтетический товар два", "B2,Синтетический товар один", "дубль товара"),
    ("нет нужного столбца", "code,product,period,value", "code,product,period,price", "в заголовке"),
    ("лишнее поле в строке", "2022-03,7.50", "2022-03,7.50,примечание", "полей"),
])
def test_template_refuses_what_it_was_not_told_about(tmp_path, decided, capsys, what, old, new, fragment):
    assert old in LONG_CSV
    code, _, tidy, journal = run_template(tmp_path, LONG_CSV.replace(old, new))
    err = capsys.readouterr().err
    assert code == 2 and "D_ADAPTER" in err and fragment in err, err
    assert not tidy.exists() and not journal.exists()


def test_template_records_a_dropped_byte_order_mark(tmp_path, decided):
    code, _, _, journal_path = run_template(tmp_path, "﻿" + LONG_CSV)
    assert code == 0
    kinds = [f["kind"] for f in json.loads(journal_path.read_text(encoding="utf-8"))["findings"]]
    assert kinds == ["bom_at_start", "region_not_in_source", "no_publication_date_per_value"]


def test_check_finds_planted_disagreements(tmp_path, capsys):
    raw_path = syn.write_raw(tmp_path)
    code, tidy, journal_path = syn.adapt(tmp_path, raw_path)
    assert code == 0 and syn.cli(check.main, tidy, journal_path) == 0
    original_tidy, original_journal = tidy.read_text(encoding="utf-8"), journal_path.read_text(encoding="utf-8")
    capsys.readouterr()

    def expect(fragment: str) -> None:
        assert syn.cli(check.main, tidy, journal_path) == 1
        out = capsys.readouterr().out
        assert fragment in out, out
        tidy.write_text(original_tidy, encoding="utf-8")
        journal_path.write_text(original_journal, encoding="utf-8")

    lines = original_tidy.splitlines(keepends=True)
    tidy.write_text("".join(lines[:-1]), encoding="utf-8")                       # строка потеряна
    expect("строк в журнале (counts.rows) и в плоском файле: 27 и 26")
    tidy.write_text(original_tidy.replace(",25.0,", ",0,", 1), encoding="utf-8")  # ноль как цена
    expect("не больше нуля")
    tidy.write_text(original_tidy.replace(f"/0/data/0/2021-{syn.CYR}12", f"/0/data/0/2021-{syn.CYR}11", 1), encoding="utf-8")
    expect("ссылаются на одну ячейку")
    journal = json.loads(original_journal)
    journal["missing"].pop()                                                     # пропуск исчез из перечня, счётчик остался
    journal_path.write_text(json.dumps(journal, ensure_ascii=False), encoding="utf-8")
    expect("counts.missing и длины раздела missing: 9 и 8")
    journal = json.loads(original_journal)
    journal["counts"]["missing"] = 8                                             # ячейка потеряна и в счётчике: 36 != 27 + 8
    journal_path.write_text(json.dumps(journal, ensure_ascii=False), encoding="utf-8")
    expect("ячеек источника и суммы строк и пропусков: 36 и 35")
    journal = json.loads(original_journal)
    journal["missing"][0]["period"] = "2022-01"                                  # пропуск на точке, у которой есть строка
    journal_path.write_text(json.dumps(journal, ensure_ascii=False), encoding="utf-8")
    expect("стоит на точке, у которой есть строка")
    journal = json.loads(original_journal)
    del journal["products"]
    journal_path.write_text(json.dumps(journal, ensure_ascii=False), encoding="utf-8")
    expect("нет раздела products")
