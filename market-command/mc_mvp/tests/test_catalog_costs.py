"""T-DATA-2: список наборов прямых издержек и адаптер файла индекса (синтетический образец, создаётся здесь)."""
import json
import re

from mc_data.tidy import read_tidy

from mc_mvp import catalog

CYR = "М"


def _meta(periodicity="monthly"):
    names = {"Periodicity": periodicity, "Unit of measurement": "Percent"}
    return [{**{f"name_{l}": n for l in ("uz", "ru", "en", "uzc")}, **{f"value_{l}": v for l in ("uz", "ru", "en", "uzc")}}
            | {"name_en": n, "value_en": v} for n, v in names.items()]


def _item(code, ru, **vals):
    return {"Code": code, "Klassifikator": ru + "_uz", "Klassifikator_ru": ru, "Klassifikator_en": ru + "_en",
            "Klassifikator_uzc": ru + "_uzc", **vals}


def _file(items, periodicity="monthly") -> bytes:
    return json.dumps([{"metadata": _meta(periodicity), "data": items}], ensure_ascii=False).encode("utf-8")


def _read(items, **kw):
    kw.setdefault("kind", "ppi_mom")
    return catalog.read_index_file(_file(items), region="Республика Узбекистан", source_file="synthetic.json", **kw)


def test_cost_list_fields_and_honesty():
    d = catalog.cost_datasets()
    assert len(d["datasets"]) >= 6 and "не дают" in d["note"]
    for x in d["datasets"]:
        assert re.fullmatch(r"\d\.\d\d\.\d\d\.\d{4}", x["code"]) and x["url"].startswith("https://siat.stat.uz/data/")
        assert x["freq"] in {"monthly", "quarterly", "annual"} and x["content"] and x["verified"]
    ids = {x["siat_id"]: x for x in d["datasets"]}
    assert ids["1581"]["code"] == "1.11.02.0001" and ids["1581"]["freq"] == "monthly" and ids["1581"]["adapter_ready"]
    assert "не открывалась" in ids["1320"]["verified"]  # импорт и зарплата по каталогу, не по странице
    out = catalog.write_cost_evidence()
    assert out.exists() and b"\r" not in out.read_bytes()   # LF на любой ОС (Windows без newline писал CRLF)


def test_synthetic_sample_to_rows_and_frozen_reader(tmp_path):
    items = [_item("01", "Пищевые продукты (синтетика)", **{"2024-M01": 101.5, "2024-M02": 0, "2024-M03": 100}),
             _item("02", "Напитки (синтетика)", **{"2024-M01": 99, f"2024-{CYR}02": 100.25, "2024-M03": 100})]
    r = _read(items)
    assert r["status"] == "ok" and len(r["rows"]) == 5
    assert [m["period"] for m in r["journal"]["missing"]] == ["2024-02"]
    assert r["journal"]["cells"] == 6 and len(r["journal"]["cyrillic_letter_in_period_key"]) == 1
    row = r["rows"][0]
    assert (row["period_start"], row["period_end"], row["value"], row["variable"]) == ("2024-01-01", "2024-01-31", "101.5", "ppi_industry_mom_percent")
    assert row["source_locator"] == "/0/data/0/2024-M01" and row["published_at"] == ""
    assert r["rows"][3]["value"] == "100.25"  # запись числа сохранена
    out = tmp_path / "x.csv"
    sha = catalog.write_index_tidy(out, r)
    assert len(sha) > 60 and len(read_tidy(out)) == 5  # штатный читатель TIDY принимает файл


def test_refusals_not_exceptions():
    ok = {"2024-M01": 100}
    assert _read([_item("1", "A", **ok)], kind="nope")["status"] == "refused"
    assert catalog.read_index_file(_file([_item("1", "A", **ok)]), kind="ppi_mom", region=" ", source_file="s")["status"] == "refused"
    assert catalog.read_index_file(b"{not json", kind="ppi_mom", region="R", source_file="s")["status"] == "refused"
    assert catalog.read_index_file(_file([_item("1", "A", **ok)], "quarterly"), kind="ppi_mom", region="R", source_file="s")["status"] == "refused"
    for bad in (-1, None, "100", True):
        r = _read([_item("1", "A", **{"2024-M01": bad})])
        assert r["status"] == "refused" and "2024-M01" in r["refusal_reason"], bad
    assert _read([_item("1", "A", **{"2024-M01": 1, f"2024-{CYR}01": 2})])["status"] == "refused"   # два ключа — один период
    assert _read([_item("1", "A", **ok), _item("2", "A", **ok)])["status"] == "refused"           # повтор названия
    assert _read([_item("1", "A", **{"2024-M13": 1})])["status"] == "refused"
    assert _read([_item("1", "A", **{"2024-M01": 0})])["status"] == "refused"                    # нет ни одного значения
    assert _read([])["status"] == "refused"
