"""Тесты входа скрининга (mc_screen.input/0.1) на синтетическом файле. Ожидаемые ряды выписаны вручную.

ВНИМАНИЕ. Входы синтетические (mc_data/tests/synthetic_siat.py): это проверка конвейера, а не данные о ценах.
"""
from __future__ import annotations

import copy
import json

import pytest

from mc_contracts.hashing import content_hash
from mc_data import export_pairs
from mc_data.tests import synthetic_siat as syn


@pytest.fixture
def paths(tmp_path):
    p = syn.pipeline(tmp_path)
    p["pairs"] = tmp_path / "pairs.json"
    p["pairs"].write_text(json.dumps(syn.PAIRS, ensure_ascii=False), encoding="utf-8")
    return p


def run_export(tmp_path, paths, *extra, name="screen_input"):
    out, report = tmp_path / f"{name}.json", tmp_path / f"{name}.report.json"
    code = syn.cli(export_pairs.main, "--observations", paths["observations"], "--pairs", paths["pairs"],
                   "-o", out, "--report", report, *extra)
    return code, out, report


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def edited(tmp_path, paths, change, name="edited") -> dict:
    """Передача наблюдений с правкой; хеши записей пересчитаны, чтобы она проходила валидатор."""
    doc = load(paths["observations"])
    change(doc["records"])
    for r in doc["records"]:
        r["content_hash"] = content_hash(r)
    target = tmp_path / f"{name}.observations.json"
    target.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return {**paths, "observations": target}


def record(records, product, month):
    return next(r for r in records if r["entity"]["product"] == product and r["observed_period"]["start"].startswith(month))


def test_screen_input_matches_hand_written_series(tmp_path, paths):
    code, out, report_path = run_export(tmp_path, paths, "--viewed-before-declaration", "yes")
    assert code == 0
    doc = load(out)
    manifest = load(paths["manifest"])
    assert set(doc) == {"schema", "synthetic", "source", "pairs"}                      # ровно поля интерфейса 0.1
    assert (doc["schema"], doc["synthetic"]) == ("mc_screen.input/0.1", True)
    assert doc["source"] == {"name": "synthetic_siat_check", "ref": "https://example.invalid/sdmx_data_synthetic.json",
                             "sha256": manifest["files"][0]["sha256"], "viewed_before_declaration": True}
    assert [p["pair_id"] for p in doc["pairs"]] == ["a_from_b", "v_from_g", "a_from_absent"]   # все пары, в объявленном порядке
    for got, declared in zip(doc["pairs"], syn.PAIRS["pairs"]):
        assert set(got) == {"pair_id", "output_name", "input_name", "months", "output_price", "input_price"}
        assert got["months"] == syn.MONTHS                                             # месяцы подряд, одна сетка на все пары
        assert (got["output_name"], got["input_name"]) == (declared["product"], declared["input"])
        assert got["output_price"] == syn.EXPECTED_SERIES[declared["product"]]
        assert got["input_price"] == syn.EXPECTED_SERIES[declared["input"]]
    report = load(report_path)
    assert [(c["pair_id"], c["output_present"], c["input_present"], c["both_present"], c["consecutive_both_present"],
             c["input_in_dataset"]) for c in report["pairs"]] == [
        ("a_from_b", 6, 4, 4, 3, True), ("v_from_g", 6, 3, 3, 1, True), ("a_from_absent", 6, 0, 0, 0, False)]
    assert report["output"]["bytes"] == out.stat().st_size and (report["first_month"], report["last_month"]) == ("2021-11", "2022-04")
    # в отчёте только счётчики полноты: значений цен в нём нет
    text = report_path.read_text(encoding="utf-8")
    assert "12.5" not in text and "output_price" not in text


def test_rerun_is_byte_identical(tmp_path, paths):
    a = run_export(tmp_path, paths, "--viewed-before-declaration", "no", name="a")
    b = run_export(tmp_path, paths, "--viewed-before-declaration", "no", name="b")
    assert a[0] == b[0] == 0 and a[1].read_bytes() == b[1].read_bytes()
    assert load(a[1])["source"]["viewed_before_declaration"] is False


def test_viewed_flag_is_never_guessed_and_cannot_be_relaxed(tmp_path, paths, capsys):
    # неизвестный источник: программа не знает, смотрели ли ряды, — без явного ответа отказ
    code, out, _ = run_export(tmp_path, paths)
    assert code == 2 and "--viewed-before-declaration" in capsys.readouterr().err and not out.exists()

    def rename(source_name):
        def change(records):
            for r in records:
                r["source"]["name"] = source_name
                r.update(synthetic=False, method="published_statistic")
        return change

    # набор 1329 записан как просмотренный: флаг ставится сам, объявить набор непросмотренным нельзя
    viewed = edited(tmp_path, paths, rename("siat.stat.uz, набор 1329"), "as_1329")
    code, out, _ = run_export(tmp_path, viewed, name="as_1329")
    assert code == 0 and load(out)["source"]["viewed_before_declaration"] is True and load(out)["synthetic"] is False
    code, out, _ = run_export(tmp_path, viewed, "--viewed-before-declaration", "no", name="as_1329_relaxed")
    assert code == 2 and "объявить его непросмотренным параметром нельзя" in capsys.readouterr().err and not out.exists()

    # набор 1327 записан как непросмотренный; сказать «просмотрен» можно всегда
    unviewed = edited(tmp_path, paths, rename("siat.stat.uz, набор 1327"), "as_1327")
    code, out, _ = run_export(tmp_path, unviewed, name="as_1327")
    assert code == 0 and load(out)["source"]["viewed_before_declaration"] is False
    code, out, _ = run_export(tmp_path, unviewed, "--viewed-before-declaration", "yes", name="as_1327_viewed")
    assert code == 0 and load(out)["source"]["viewed_before_declaration"] is True

    # набор 1308: неизвестно, смотрели ли его, — нужен явный ответ
    unknown = edited(tmp_path, paths, rename("siat.stat.uz, набор 1308"), "as_1308")
    assert run_export(tmp_path, unknown, name="as_1308")[0] == 2


def test_month_missing_in_every_series_stays_in_the_grid_as_null(tmp_path, paths):
    def drop_february(records):
        records[:] = [r for r in records if not r["observed_period"]["start"].startswith("2022-02")]
    code, out, _ = run_export(tmp_path, edited(tmp_path, paths, drop_february), "--viewed-before-declaration", "yes")
    assert code == 0
    pair = load(out)["pairs"][0]
    assert pair["months"] == syn.MONTHS                                   # календарь без дыр
    assert pair["output_price"] == [25.0, 64.0, 100.0, None, 400.0, 300.0]
    assert pair["input_price"] == [None, None, 50.0, None, 12.5, 150.0]


def test_revision_replaces_the_superseded_value(tmp_path, paths):
    def revise(records):
        old = record(records, "Товар А", "2022-02")
        new = copy.deepcopy(old)
        new.update(id=old["id"][:-3] + "_r1", value=222.0, revision=1, supersedes=old["id"])
        records.append(new)
    code, out, _ = run_export(tmp_path, edited(tmp_path, paths, revise), "--viewed-before-declaration", "yes")
    assert code == 0 and load(out)["pairs"][0]["output_price"][3] == 222.0


def _zero(records):
    record(records, "Товар А", "2022-02")["value"] = 0


def _unit(records):
    record(records, "Товар Б", "2022-03")["unit"] = "сум/л"


def _twin(records):
    twin = copy.deepcopy(record(records, "Товар А", "2022-02"))
    twin["id"] = twin["id"][:-3] + "_r9"
    records.append(twin)


def _half_month(records):
    record(records, "Товар А", "2022-02")["observed_period"]["end"] = "2022-02-14"


def _mixed(records):
    record(records, "Товар А", "2022-02").update(synthetic=False, method="published_statistic")


def _two_sources(records):
    record(records, "Товар А", "2022-02")["source"]["name"] = "другой источник"


REFUSED = [("ноль как цена", _zero, "не больше нуля"), ("смена единицы", _unit, "меняется единица"),
           ("два действующих наблюдения", _twin, "два действующих наблюдения"),
           ("период не месяц", _half_month, "не является календарным месяцем"),
           ("синтетика вперемешку", _mixed, "и синтетические, и несинтетические"),
           ("два источника", _two_sources, "из нескольких источников")]


@pytest.mark.parametrize("what,change,fragment", REFUSED, ids=[r[0] for r in REFUSED])
def test_planted_errors_stop_the_export(tmp_path, paths, capsys, what, change, fragment):
    code, out, report = run_export(tmp_path, edited(tmp_path, paths, change), "--viewed-before-declaration", "yes")
    err = capsys.readouterr().err
    assert code == 2 and "D_PAIRS" in err and fragment in err, err
    assert not out.exists() and not report.exists()


def test_pairs_file_and_output_place_are_checked(tmp_path, paths, capsys):
    for bad in ({"pairs": []}, {"pairs": [{"id": "x", "product": "Товар А"}]}, [1, 2],
                {"pairs": [syn.PAIRS["pairs"][0], syn.PAIRS["pairs"][0]]}):
        paths["pairs"].write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        code, out, _ = run_export(tmp_path, paths, "--viewed-before-declaration", "yes")
        assert code == 2 and not out.exists()
    assert capsys.readouterr().err.count("D_USAGE") == 4
    paths["pairs"].write_text(json.dumps(syn.PAIRS, ensure_ascii=False), encoding="utf-8")
    target = tmp_path / "handoffs" / "w1"
    target.mkdir(parents=True)
    code = syn.cli(export_pairs.main, "--observations", paths["observations"], "--pairs", paths["pairs"],
                   "--viewed-before-declaration", "yes", "-o", target / "screen_input.json")
    assert code == 2 and "D_SYNTHETIC" in capsys.readouterr().err and list(target.iterdir()) == []
