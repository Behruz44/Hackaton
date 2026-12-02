"""Тесты адаптера выгрузки siat.stat.uz на синтетическом файле с теми же ловушками, что в реальном наборе.

ВНИМАНИЕ. Входы синтетические (mc_data/tests/synthetic_siat.py): товары и цены выдуманы. Ожидаемые числа
выведены вручную из таблицы GOODS, а не получены запуском адаптера.
"""
from __future__ import annotations

import copy
import csv
import json

import pytest

from mc_contracts.validate import validate
from mc_data.tests import synthetic_siat as syn
from mc_data.tidy import read_tidy


def rows_of(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def resolve(doc, pointer: str):
    """Независимое от адаптера разрешение указателя RFC 6901."""
    node = doc
    for part in pointer.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


def test_synthetic_file_becomes_rows_and_journal(tmp_path):
    raw_path = syn.write_raw(tmp_path)
    code, tidy, journal_path = syn.adapt(tmp_path, raw_path)
    assert code == 0
    rows, journal = rows_of(tidy), json.loads(journal_path.read_text(encoding="utf-8"))
    assert len(read_tidy(tidy)) == len(rows) == syn.ROWS == 27                # 36 ячеек минус 9 нулей
    # находок 11: 2 ключа с кириллической буквой, 2 единицы в названии, слово со смешением алфавитов в четырёх
    # языковых полях одной записи метаданных, ширина кодов, регион, отсутствие даты публикации
    assert journal["counts"] == {"products": 6, "cells": 36, "rows": 27, "missing": 9, "findings": 11,
                                 "cyrillic_period_keys": 2, "cyrillic_period_key_places": 12}

    # период из ключа с кириллической буквой нормализован, указатель хранит ключ как в источнике
    first = rows[0]
    assert first == {"product": "Товар А", "region": syn.REGION, "period_start": "2021-11-01", "period_end": "2021-11-30",
                     "variable": "retail_price_stores", "value": "25.0", "unit": "сум/кг",
                     "source_file": "sdmx_data_synthetic.json", "source_locator": f"/0/data/0/2021-{syn.CYR}11",
                     "published_at": ""}
    assert {r["published_at"] for r in rows} == {""}                           # дата публикации не выдумана
    assert rows[5]["period_start"] == "2022-04-01" and rows[5]["period_end"] == "2022-04-30"
    feb = [r for r in rows if r["product"] == "Товар Б" and r["period_start"] == "2022-02-01"]
    assert [(r["period_end"], r["value"]) for r in feb] == [("2022-02-28", "50.0")]

    # единица: из названия, если она там есть, иначе из метаданных; расхождение записано находкой
    units = {r["product"]: r["unit"] for r in rows}
    assert units == {"Товар А": "сум/кг", "Товар Б": "сум/кг", "Товар В (1 литр)": "сум/л",
                     "Товар Г (10 штук)": "сум/10 шт", "Товар Д": "сум/кг", "Товар Е": "сум/кг"}
    kinds = [f["kind"] for f in journal["findings"]]
    assert kinds.count("unit_in_name_differs_from_metadata") == 2
    assert [(f["code"], f["unit_from_name"]) for f in journal["findings"]
            if f["kind"] == "unit_in_name_differs_from_metadata"] == [("003", "сум/л"), ("0004", "сум/10 шт")]

    # каждое место с кириллической буквой в ключе периода перечислено
    cyr = [f for f in journal["findings"] if f["kind"] == "cyrillic_letter_in_period_key"]
    assert [(f["key"], f["normalized"], f["item_indexes"], f["places"]) for f in cyr] == [
        (f"2021-{syn.CYR}11", "2021-M11", [0, 1, 2, 3, 4, 5], 6), (f"2021-{syn.CYR}12", "2021-M12", [0, 1, 2, 3, 4, 5], 6)]
    assert kinds.count("mixed_script_word") == 4 and kinds.count("code_width_inconsistent") == 1
    assert {f["word"] for f in journal["findings"] if f["kind"] == "mixed_script_word"} == {"\u041ebservation"}
    assert kinds.count("region_not_in_source") == 1 and kinds.count("no_publication_date_per_value") == 1

    # ноль строкой не стал; каждая такая ячейка перечислена в журнале пропусков
    assert all(float(r["value"]) > 0 for r in rows)
    assert [(m["code"], m["period"]) for m in journal["missing"]] == [
        ("0002", "2021-11"), ("0002", "2021-12"), ("0004", "2021-11"), ("0004", "2021-12"), ("0004", "2022-03"),
        ("005", "2021-12"), ("006", "2021-11"), ("006", "2021-12"), ("006", "2022-02")]
    assert journal["missing"][4] == {"code": "0004", "product": "Товар Г (10 штук)", "period": "2022-03", "key": "2022-M03",
                                     "raw_value": "0.0", "locator": "/0/data/3/2022-M03"}
    assert [(p["code"], p["rows"], p["missing"], p["first_period"], p["last_period"]) for p in journal["products"]] == [
        ("001", 6, 0, "2021-11", "2022-04"), ("0002", 4, 2, "2022-01", "2022-04"), ("003", 6, 0, "2021-11", "2022-04"),
        ("0004", 3, 3, "2022-01", "2022-04"), ("005", 5, 1, "2021-11", "2022-04"), ("006", 3, 3, "2022-01", "2022-04")]

    # сведения о должностном лице в журнал не попали; даты уровня набора — только в журнале
    text = journal_path.read_text(encoding="utf-8")
    assert not any(v in text for v in syn.CONTACT_VALUES)
    assert journal["dataset"]["metadata_entries_not_copied"] == ["Responsible officer name", "Phone number :", "Email"]
    assert journal["dataset"]["last_modified_date"]["en"] == "2026-11-16" and journal["dataset"]["unit"] == "сум/кг"
    assert journal["output"]["rows"] == 27 and journal["input"]["bytes"] == raw_path.stat().st_size


def test_every_row_points_at_its_cell_in_the_source_file(tmp_path):
    raw_path = syn.write_raw(tmp_path)
    code, tidy, _ = syn.adapt(tmp_path, raw_path)
    assert code == 0
    source = json.loads(raw_path.read_text(encoding="utf-8"))
    rows = rows_of(tidy)
    assert len({r["source_locator"] for r in rows}) == len(rows)
    for r in rows:
        assert float(r["value"]) == resolve(source, r["source_locator"]) != 0


def test_numbers_keep_the_notation_of_the_source(tmp_path):
    text = syn.raw_bytes().decode("utf-8")
    text = text.replace('"2022-M01":100.0', '"2022-M01":100.50', 1).replace('"2022-M02":200.0', '"2022-M02":200', 1)
    text = text.replace('"2022-M03":400.0', '"2022-M03":4e2', 1)
    code, tidy, _ = syn.adapt(tmp_path, syn.write_raw(tmp_path, raw=text.encode("utf-8")))
    assert code == 0
    assert [r["value"] for r in rows_of(tidy)[2:5]] == ["100.50", "200", "400"]


@pytest.mark.parametrize("zero", ["0", "0.0", "0.00", "0e0", "-0.0"])
def test_zero_in_any_notation_is_a_missing_observation_not_a_price(tmp_path, zero):
    text = syn.raw_bytes().decode("utf-8").replace('"2022-M02":200.0', f'"2022-M02":{zero}', 1)
    code, tidy, journal_path = syn.adapt(tmp_path, syn.write_raw(tmp_path, raw=text.encode("utf-8")))
    assert code == 0
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    assert len(rows_of(tidy)) == 26 and journal["counts"]["missing"] == 10
    assert ("001", "2022-02") in [(m["code"], m["period"]) for m in journal["missing"]]
    assert not [r for r in rows_of(tidy) if r["product"] == "Товар А" and r["period_start"] == "2022-02-01"]


def mutate(fn):
    doc = copy.deepcopy(syn.document())
    fn(doc[0])
    return doc


def _same_period_twice(d):
    d["data"][0][f"2022-{syn.CYR}01"] = 101.0          # тот же январь 2022, но с кириллической буквой


def _set(path, value):
    def apply(d):
        node = d
        for part in path[:-1]:
            node = node[part]
        node[path[-1]] = value
    return apply


def _duplicate_item(d):
    d["data"].append(copy.deepcopy(d["data"][1]))      # тот же код и то же название второй раз


def _same_code_other_name(d):
    d["data"][2]["Code"] = "001"


def _same_name_other_code(d):
    for field in ("Klassifikator", "Klassifikator_ru", "Klassifikator_en", "Klassifikator_uzc"):
        d["data"][1][field] = d["data"][0][field]


def _unit_text(index, text):
    def apply(d):
        entry = next(e for e in d["metadata"] if e["name_en"] == "Unit of measurement")
        entry[("value_uz", "value_ru", "value_en", "value_uzc")[index]] = text
    return apply


def _drop_metadata(name_en):
    def apply(d):
        d["metadata"] = [e for e in d["metadata"] if e["name_en"] != name_en]
    return apply


PLANTED = [
    ("кириллическая и латинская буква дают один период", _same_period_twice, "дают один период 2022-01"),
    ("ключ не является периодом", _set(("data", 0, "Итого"), 1.0), "не являются периодами"),
    ("месяц 13", _set(("data", 0, "2022-M13"), 1.0), "не являются периодами"),
    ("квартал вместо месяца", _set(("data", 0, "2022-Q1"), 1.0), "не являются периодами"),
    ("отрицательная цена", _set(("data", 0, "2022-M02"), -5.0), "не является ценой"),
    ("null вместо цены", _set(("data", 0, "2022-M02"), None), "не является ценой"),
    ("текст вместо цены", _set(("data", 0, "2022-M02"), "200,0"), "не является ценой"),
    ("булево значение вместо цены", _set(("data", 0, "2022-M02"), True), "не является ценой"),
    ("дубль товара: запись повторена", _duplicate_item, "дубль товара"),
    ("дубль товара: тот же код, другое название", _same_code_other_name, "дубль товара"),
    ("дубль товара: то же название, другой код", _same_name_other_code, "дубль товара"),
    ("неизвестная единица в названии", _set(("data", 0, "Klassifikator_ru"), "Товар А (500 г)"), "неизвестным содержимым"),
    ("единица в названии только на одном языке", _set(("data", 0, "Klassifikator_ru"), "Товар А (1 литр)"), "не согласовано"),
    ("единица в названии разная на разных языках", _set(("data", 2, "Klassifikator_en"), "Item В (10 pieces)"), "не согласовано"),
    ("неизвестная единица набора", _unit_text(1, "В сумах за тонну"), "неизвестная единица измерения"),
    ("единица набора разная на разных языках", _unit_text(2, "1 литр"), "неизвестная единица измерения"),
    ("нет записи о единице", _drop_metadata("Unit of measurement"), "нет записи"),
    ("нет записи о периодичности", _drop_metadata("Periodicity"), "нет записи"),
    ("у товара нет кода", lambda d: d["data"][0].pop("Code"), "ожидается объект"),
    ("лишний ключ верхнего уровня", lambda d: d.update(extra=1), "ожидается массив из одного объекта"),
    ("пустой список товаров", lambda d: d.update(data=[]), "непустой список товаров"),
]


@pytest.mark.parametrize("what,change,fragment", PLANTED, ids=[p[0] for p in PLANTED])
def test_planted_source_errors_are_refused(tmp_path, capsys, what, change, fragment):
    code, tidy, journal = syn.adapt(tmp_path, syn.write_raw(tmp_path, mutate(change)))
    err = capsys.readouterr().err
    assert code == 2 and "D_ADAPTER" in err and fragment in err, err
    assert not tidy.exists() and not journal.exists()


def test_parentheses_declared_not_a_unit_do_not_change_the_unit(tmp_path, monkeypatch):
    from mc_data.adapters import siat_sdmx

    def rename(d):
        for field in ("Klassifikator", "Klassifikator_ru", "Klassifikator_en", "Klassifikator_uzc"):
            d["data"][0][field] += " (свежий)"
    doc = mutate(rename)
    assert syn.adapt(tmp_path, syn.write_raw(tmp_path, doc, name="refused"))[0] == 2      # пока не объявлено — отказ
    monkeypatch.setattr(siat_sdmx, "NOT_A_UNIT", frozenset({"свежий"}))
    code, tidy, _ = syn.adapt(tmp_path, syn.write_raw(tmp_path, doc, name="declared"))
    assert code == 0
    assert (rows_of(tidy)[0]["product"], rows_of(tidy)[0]["unit"]) == ("Товар А (свежий)", "сум/кг")


def test_quarterly_dataset_and_other_shapes_are_refused(tmp_path, capsys):
    cases = {
        "quarterly": json.dumps([{"metadata": syn.metadata(periodicity="quarterly"), "data": syn.document()[0]["data"]}]),
        "two_objects": json.dumps(syn.document() * 2),
        "not_a_list": json.dumps(syn.document()[0]),
        "nan": syn.raw_bytes().decode("utf-8").replace('"2022-M02":200.0', '"2022-M02":NaN', 1),
        "repeated_key": syn.raw_bytes().decode("utf-8").replace('"2022-M02":200.0', '"2022-M02":200.0,"2022-M02":201.0', 1),
        "not_json": "<html>503</html>",
        "too_deep": "[" * 100000 + "]" * 100000,
    }
    for name, text in cases.items():
        code, tidy, journal = syn.adapt(tmp_path, syn.write_raw(tmp_path, raw=text.encode("utf-8"), name=name))
        assert code == 2 and not tidy.exists() and not journal.exists(), name
    err = capsys.readouterr().err
    assert err.count("D_ADAPTER") == len(cases)
    assert "повторяется внутри одного объекта" in err and "NaN" in err and "только месячные" in err
    assert "слишком глубокая вложенность" in err


def test_source_file_must_lie_inside_the_snapshot_directory(tmp_path, capsys):
    raw_path = syn.write_raw(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    code, tidy, _ = syn.adapt(tmp_path, raw_path, "--snapshot-dir", other)
    assert code == 2 and "D_USAGE" in capsys.readouterr().err and not tidy.exists()
    # каталог снимка выше исходного файла: в плоский файл попадает путь относительно снимка
    code, tidy, _ = syn.adapt(tmp_path, raw_path, "--snapshot-dir", tmp_path)
    assert code == 0 and {r["source_file"] for r in rows_of(tidy)} == {"snapshot/sdmx_data_synthetic.json"}


def test_synthetic_pipeline_gives_observations_that_pass_the_validator(tmp_path):
    paths = syn.pipeline(tmp_path)
    doc = json.loads(paths["observations"].read_text(encoding="utf-8"))
    assert validate(doc) == [] and len(doc["records"]) == syn.ROWS
    source = json.loads(paths["raw"].read_text(encoding="utf-8"))
    manifest = json.loads(paths["manifest"].read_text(encoding="utf-8"))
    for rec in doc["records"]:
        file, _, pointer = rec["raw_ref"]["locator"].partition("#")
        assert rec["raw_ref"]["sha256"] == manifest["files"][0]["sha256"] and file == manifest["files"][0]["path"]
        assert rec["value"] == resolve(source, pointer)
        # дата публикации не выдумана: доступность честно привязана ко времени получения снимка
        assert (rec["published_at"], rec["availability_basis"], rec["available_at"]) == (None, "retrieved_at", syn.T_RETRIEVED)
        assert rec["synthetic"] is True and rec["entity"]["region"] == syn.REGION
