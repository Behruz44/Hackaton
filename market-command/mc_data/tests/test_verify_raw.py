"""Тесты сверки двух выгрузок на синтетических файлах в формате источника.

ВНИМАНИЕ. Файлы синтетические (mc_data/tests/synthetic_siat.py): товары, цены и «должностное лицо» выдуманы.
Три обязательных случая: файлы одинаковы; одна ревизия значения; добавлен месяц. Остальные — то, что источник
ещё может изменить между выгрузками.
"""
from __future__ import annotations

import copy
import json

import pytest

from mc_data import verify_raw
from mc_data.tests import synthetic_siat as syn


def run_verify(tmp_path, first: bytes, second: bytes, *extra, name="redownload"):
    for side, data in (("first", first), ("second", second)):
        (tmp_path / f"{name}_{side}").mkdir(exist_ok=True)
        (tmp_path / f"{name}_{side}" / "sdmx_data_synthetic.json").write_bytes(data)
    out = tmp_path / f"{name}.json"
    code = syn.cli(verify_raw.main, "--first", tmp_path / f"{name}_first" / "sdmx_data_synthetic.json",
                   "--second", tmp_path / f"{name}_second" / "sdmx_data_synthetic.json", "-o", out, *extra)
    return code, (json.loads(out.read_text(encoding="utf-8")) if out.exists() else None), out


def changed(fn) -> bytes:
    doc = copy.deepcopy(syn.document())
    fn(doc[0])
    return syn.raw_bytes(doc)


def test_identical_files_are_reported_as_byte_identical(tmp_path, capsys):
    code, r, _ = run_verify(tmp_path, syn.raw_bytes(), syn.raw_bytes())
    assert code == 0 and r["byte_identical"] is True and r["conclusion"] == "файлы совпадают побайтно"
    assert capsys.readouterr().out.startswith("файлы совпадают побайтно; отчёт:")
    assert r["first"] == r["second"] and r["first"]["bytes"] == len(syn.raw_bytes())
    assert (r["structure_identical"], r["metadata_identical"], r["values_identical"]) == (True, True, True)
    # 36 ячеек: 27 значений и 9 пропусков, ничего не изменилось
    v = r["values"]
    assert (v["cells_compared"], v["unchanged"], v["unchanged_missing"], v["revised"], v["changes"]) == (36, 27, 9, 0, [])
    # происхождение второй копии не указано: совпадение не выдаётся за подтверждение выгрузки
    assert r["second_origin"] is None and "не подтверждает выгрузку" in r["independence"]


def test_one_revised_value_is_listed(tmp_path, capsys):
    def revise(d):
        d["data"][0]["2022-M02"] = 210.5                     # Товар А, 2022-02: было 200.0
    code, r, _ = run_verify(tmp_path, syn.raw_bytes(), changed(revise), "--second-origin",
                            "синтетика: вторая копия создана в тесте")
    assert code == 1 and r["byte_identical"] is False
    v = r["values"]
    assert (v["cells_compared"], v["unchanged"], v["unchanged_missing"], v["revised"], v["appeared"], v["disappeared"]) == (36, 26, 9, 1, 0, 0)
    assert v["changes"] == [{"code": "001", "name_ru": "Товар А", "period": "2022-02", "kind": "revised",
                             "first": "200.0", "second": "210.5"}]
    assert (r["structure_identical"], r["metadata_identical"], r["values_identical"]) == (True, True, False)
    assert r["conclusion"].startswith("файлы различаются: пересмотрено значений: 1; появилось: 0; исчезло: 0")
    assert r["second_origin"] == "синтетика: вторая копия создана в тесте"
    assert "файлы различаются" in capsys.readouterr().out


def test_added_month_is_reported_with_its_cells(tmp_path):
    def add_month(d):
        for item, value in zip(d["data"], [350.0, 160.0, 30.0, 0.0, 30.0, 5.0]):
            item["2022-M05"] = value
    code, r, _ = run_verify(tmp_path, syn.raw_bytes(), changed(add_month))
    assert code == 1
    periods = r["structure"]["periods"]
    assert (periods["first"], periods["second"], periods["added"], periods["removed"]) == (6, 7, ["2022-05"], [])
    assert (periods["first_range"], periods["second_range"]) == (["2021-11", "2022-04"], ["2021-11", "2022-05"])
    v = r["values"]
    # старые 36 ячеек не изменились; в новом месяце 6 ячеек, из них 5 со значением (у товара Г ноль)
    assert (v["cells_compared"], v["unchanged"], v["unchanged_missing"], v["revised"]) == (36, 27, 9, 0)
    assert (v["cells_only_in_second"], v["values_only_in_second"], v["cells_only_in_first"], v["changes"]) == (6, 5, 0, [])
    assert r["structure_identical"] is False and r["values_identical"] is False
    assert "периодов добавлено: 1" in r["conclusion"]


def test_value_appearing_and_disappearing(tmp_path):
    def change(d):
        d["data"][3]["2022-M03"] = 8.5                       # Товар Г: было 0.0 — наблюдение появилось
        d["data"][0][f"2021-{syn.CYR}12"] = 0.0              # Товар А: было 64.0 — наблюдение исчезло
    code, r, _ = run_verify(tmp_path, syn.raw_bytes(), changed(change))
    v = r["values"]
    assert code == 1 and (v["revised"], v["appeared"], v["disappeared"], v["unchanged"], v["unchanged_missing"]) == (0, 1, 1, 26, 8)
    assert sorted((c["code"], c["period"], c["kind"], c["first"], c["second"]) for c in v["changes"]) == [
        ("0004", "2022-03", "appeared", None, "8.5"), ("001", "2021-12", "disappeared", "64.0", None)]


def test_same_content_in_different_bytes_and_respelled_keys(tmp_path):
    pretty = json.dumps(syn.document(), ensure_ascii=False, indent=2).encode("utf-8")
    code, r, _ = run_verify(tmp_path, syn.raw_bytes(), pretty, name="pretty")
    assert code == 1 and r["byte_identical"] is False
    assert (r["structure_identical"], r["metadata_identical"], r["values_identical"]) == (True, True, True)
    assert r["conclusion"].startswith("байты различаются, но структура, метаданные и все значения одинаковы")

    # источник исправил букву в ключах 2021 года: значения те же, написание ключа записано как изменение структуры
    latin = syn.raw_bytes().decode("utf-8").replace(f"2021-{syn.CYR}", "2021-M").encode("utf-8")
    code, r, _ = run_verify(tmp_path, syn.raw_bytes(), latin, name="latin")
    assert code == 1 and r["values_identical"] is True and r["structure_identical"] is False
    assert r["structure"]["periods"]["key_spelling_changed"] == [
        {"period": "2021-11", "first": [f"2021-{syn.CYR}11"], "second": ["2021-M11"]},
        {"period": "2021-12", "first": [f"2021-{syn.CYR}12"], "second": ["2021-M12"]}]
    assert r["values"]["cells_compared"] == 36 and r["values"]["changes"] == []


def test_products_added_removed_renamed_and_reordered(tmp_path):
    def change(d):
        removed = d["data"].pop(4)                           # Товар Д убран
        d["data"].append(syn.item("0007", "Товар Ж", None, [1.0, 2.0, 3.0, 4.0, 5.0, 0.0]))
        d["data"][0]["Klassifikator_ru"] = "Товар А новый"
        d["data"][1], d["data"][2] = d["data"][2], d["data"][1]
        assert removed["Code"] == "005"
    code, r, _ = run_verify(tmp_path, syn.raw_bytes(), changed(change))
    products = r["structure"]["products"]
    assert code == 1 and (products["first"], products["second"]) == (6, 6)
    assert products["added"] == [{"code": "0007", "name_ru": "Товар Ж"}]
    assert products["removed"] == [{"code": "005", "name_ru": "Товар Д"}]
    assert [(x["code"], x["first"]["ru"], x["second"]["ru"]) for x in products["renamed"]] == [("001", "Товар А", "Товар А новый")]
    assert products["order_changed"] is True
    v = r["values"]
    # сравнимы 5 общих товаров по 6 месяцев; у нового товара 6 ячеек (5 значений), у убранного 6 ячеек (5 значений)
    assert (v["cells_compared"], v["cells_only_in_second"], v["values_only_in_second"],
            v["cells_only_in_first"], v["values_only_in_first"]) == (30, 6, 5, 6, 5)


def test_metadata_changes_are_shown_except_contact_details(tmp_path):
    def change(d):
        for entry in d["metadata"]:
            if entry["name_en"] == "Last modified date":
                entry.update({f"value_{lang}": "2026-12-16" for lang in ("uz", "ru", "en", "uzc")})
            if entry["name_en"] == "Email":
                entry.update({f"value_{lang}": "another@example.invalid" for lang in ("uz", "ru", "en", "uzc")})
        d["metadata"].append({**d["metadata"][0], "name_en": "New entry"})
    code, r, out = run_verify(tmp_path, syn.raw_bytes(), changed(change))
    m = r["structure"]["metadata"]
    assert code == 1 and (m["entries_first"], m["entries_second"], m["added"], m["removed"]) == (11, 12, ["New entry"], [])
    assert [(c["name_en"], c["first"]["en"], c["second"]["en"]) for c in m["changed"]] == [
        ("Last modified date", "2026-11-16", "2026-12-16")]
    assert m["entries_not_shown_changed"] is True and r["metadata_identical"] is False and r["values_identical"] is True
    text = out.read_text(encoding="utf-8")
    assert "another@example.invalid" not in text and not any(v in text for v in syn.CONTACT_VALUES)
    assert "метаданные изменились" in r["conclusion"]


def test_files_that_are_not_an_export_of_the_source_are_refused(tmp_path, capsys):
    repeated = syn.raw_bytes().decode("utf-8").replace('"2022-M02":200.0', '"2022-M02":200.0,"2022-M02":201.0', 1).encode("utf-8")
    negative = changed(lambda d: d["data"][0].update({"2022-M02": -1.0}))
    same_period = changed(lambda d: d["data"][0].update({f"2022-{syn.CYR}02": 1.0}))
    twice = changed(lambda d: d["data"].append(copy.deepcopy(d["data"][0])))
    for name, second in (("html", b"<html>503</html>"), ("repeated", repeated), ("negative", negative),
                         ("same_period", same_period), ("twice", twice), ("object", b'{"metadata": [], "data": []}')):
        code, r, out = run_verify(tmp_path, syn.raw_bytes(), second, name=name)
        assert code == 2 and r is None and not out.exists(), name
    assert capsys.readouterr().err.count("D_VERIFY") >= 6
