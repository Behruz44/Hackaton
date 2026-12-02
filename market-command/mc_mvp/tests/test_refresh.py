"""T-DATA-3: обновление данных на синтетическом «новом» файле с изменениями и полями контакта."""
import csv
import json

from mc_data.snapshot import load_manifest, verify
from mc_data.tidy import COLUMNS, read_tidy

from mc_mvp import refresh
from mc_mvp.provenance import ROOT, sha256_file

CONTACT_STRINGS = ["Ivan Testov", "ivan.testov@example.test", "+998 71 000 00 00", "note.person@example.test"]
LICENSE = "Синтетические условия использования для теста."


def _entry(name, value):
    e = {}
    for lang in ("uz", "ru", "en", "uzc"):
        e[f"name_{lang}"] = name if lang == "en" else f"{name}_{lang}"
        e[f"value_{lang}"] = value if lang == "en" else f"{value}"
    return e


def _meta():
    unit = {"uz": "1 kg so‘mda", "ru": "В сумах за кг", "en": "In soums for kilogram", "uzc": "1 кг сўмда"}
    unit_e = {f"name_{l}": "Unit of measurement" for l in unit} | {f"value_{l}": v for l, v in unit.items()}
    unit_e |= {"name_en": "Unit of measurement"}
    return [
        _entry("Periodicity", "monthly"),
        unit_e,
        _entry("Indicator identification number (code)", "9.99.99.9999"),
        _entry("Official statistics preparer", "Ivan Testov, ivan.testov@example.test, +998 71 000 00 00"),
        _entry("Contact person", "Ivan Testov"),
        _entry("Note", "Вопросы: note.person@example.test"),
        _entry("Methodology", "синтетика"),
    ]


def _item(code, ru, **vals):
    return {"Code": code, "Klassifikator": ru + "_uz", "Klassifikator_ru": ru, "Klassifikator_en": ru + "_en",
            "Klassifikator_uzc": ru + "_uzc", **vals}


def _raw(tmp_path, items):
    p = tmp_path / "new_raw.json"
    p.write_text(json.dumps([{"metadata": _meta(), "data": items}], ensure_ascii=False), encoding="utf-8")
    return p


def _prev(tmp_path):
    rows = [("A", "2024-01", "100"), ("A", "2024-02", "110"), ("B", "2024-01", "50"),
            ("C", "2024-01", "70")]
    p = tmp_path / "prev.csv"
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS)
        for prod, m, v in rows:
            last = "29" if m == "2024-02" else "31"
            w.writerow([prod, "Республика Узбекистан", f"{m}-01", f"{m}-{last}", "retail_price_stores", v, "сум/кг",
                        "sdmx_data_1329.json", "/0/data/0/x", ""])
    return p


def _run(tmp_path, items, **kw):
    prev = _prev(tmp_path)
    kw.setdefault("out_root", tmp_path / "snaps")
    return refresh.prepare(_raw(tmp_path, items), retrieved_at="2026-12-15T10:00:00Z", previous_csv=str(prev),
                           license_text=LICENSE, **kw), prev


ITEMS = [
    _item("1", "A", **{"2024-M01": 100, "2024-M02": 115, "2024-M03": 120.5}),   # пересмотр февраля, новый март
    _item("3", "C", **{"2024-M01": 0, "2024-M02": 71}),                          # точка 2024-01 исчезла (ноль), новый февраль
    _item("4", "D", **{"2024-M01": 10}),                                         # новый ряд; ряд B исчез
]


def test_new_snapshot_and_explicit_changes(tmp_path):
    r, prev = _run(tmp_path, ITEMS)
    assert r["status"] == "ok", r
    snap = tmp_path / "snaps" / "2026-12-15"
    assert str(snap) == r["snapshot_dir"] and (snap / "tidy.csv").is_file()
    assert verify(load_manifest(snap / "raw" / "manifest.json"), snap / "raw") == []
    assert len(read_tidy(snap / "tidy.csv")) == 5
    c = r["changes"]
    assert [(x["product"], x["period_start"], x["previous_value"], x["new_value"], x["change_percent"])
            for x in c["revised_past_values"]] == [("A", "2024-02-01", 110, 115, "4.55")]
    assert {(m["product"], tuple(m["months"])) for m in c["new_months"]} == {("A", ("2024-03",)), ("C", ("2024-02",))}
    assert c["disappeared_series"] == ["B"] and c["new_series"] == ["D"]
    assert [(x["product"], x["period_start"]) for x in c["disappeared_points_in_existing_series"]] == [("C", "2024-01-01")]
    assert c["counts"]["revised_past_values"] == 1 and "Причину" in c["boundary"]
    assert json.loads((snap / "changes.json").read_text(encoding="utf-8"))["counts"] == c["counts"]


def test_contact_data_not_in_snapshot_and_value_text_preserved(tmp_path):
    r, _ = _run(tmp_path, ITEMS)
    assert r["status"] == "ok"
    snap = tmp_path / "snaps" / "2026-12-15"
    assert r["summary"]["sanitize"]["kept_entries_dropped_as_contact_like"] == 1
    for f in snap.rglob("*"):
        if f.is_file():
            text = f.read_text(encoding="utf-8")
            for s in CONTACT_STRINGS:
                assert s not in text, (f.name, s)
            assert "Contact person" not in text and "Official statistics preparer" not in text
    assert "120.5" in (snap / "tidy.csv").read_text(encoding="utf-8")
    assert r["summary"]["original_file"]["sha256"].startswith("sha256:")  # хеш исходного файла записан, файл — нет


def test_previous_untouched_and_no_overwrite(tmp_path):
    prev = _prev(tmp_path)
    real_before = sha256_file(ROOT / refresh.PREVIOUS_CSV)
    before = sha256_file(prev)
    r1, _ = _run(tmp_path, ITEMS)
    assert r1["status"] == "ok" and sha256_file(prev) == before
    assert sha256_file(ROOT / refresh.PREVIOUS_CSV) == real_before
    r2, _ = _run(tmp_path, ITEMS)
    assert r2["status"] == "refused" and "уже существует" in r2["refusal_reason"]
    assert (tmp_path / "snaps" / "2026-12-15" / "changes.json").is_file()


def test_refusals(tmp_path):
    prev = _prev(tmp_path)
    ok = _raw(tmp_path, ITEMS)
    kw = dict(previous_csv=str(prev), license_text=LICENSE, out_root=tmp_path / "s")
    assert refresh.prepare(ok, retrieved_at="вчера", **kw)["status"] == "refused"
    assert refresh.prepare(ok, retrieved_at="2026-12-15T10:00:00Z", dataset="x1", **kw)["status"] == "refused"
    assert refresh.prepare(tmp_path / "нет.json", retrieved_at="2026-12-15T10:00:00Z", **kw)["status"] == "refused"
    bad = tmp_path / "bad.json"
    bad.write_text("{не json", encoding="utf-8")
    assert refresh.prepare(bad, retrieved_at="2026-12-15T10:00:00Z", **kw)["status"] == "refused"
    neg = _raw(tmp_path, [_item("1", "A", **{"2024-M01": -5})])
    r = refresh.prepare(neg, retrieved_at="2026-12-15T10:00:00Z", **kw)
    assert r["status"] == "refused" and not (tmp_path / "s" / "2026-12-15").exists()
    assert refresh.prepare(ok, retrieved_at="2026-12-15T10:00:00Z", previous_csv=str(prev), license_text=LICENSE,
                           out_root="data/raw/x")["status"] == "refused"


def test_no_temp_leftovers_after_refusal(tmp_path):
    prev = _prev(tmp_path)
    neg = _raw(tmp_path, [_item("1", "A", **{"2024-M01": -5})])
    refresh.prepare(neg, retrieved_at="2026-12-15T10:00:00Z", previous_csv=str(prev), license_text=LICENSE,
                    out_root=tmp_path / "s")
    assert not (tmp_path / "s").exists() or list((tmp_path / "s").iterdir()) == []


def test_dates_are_not_contacts_regression():
    """Даты происхождения набора сохраняются; поля контакта и телефон в Note — нет."""
    meta = [
        _entry("Date of first publication", "2021-05-03"),
        _entry("Last modified date", "2026-11-25"),
        _entry("Indicator name", "Обновлено 25.11.2026 в 2026-11-25T10:00:00Z"),
        _entry("Phone number :", "+000 00 000 00 01"),
        _entry("Email", "someone@example.test"),
        _entry("Responsible officer name", "Ivan Testov"),
        _entry("Note", "справки по телефону +000000000001"),
        _entry("Calculation methodology (briefly)", "без контактов"),
    ]
    clean, san = refresh.sanitize([{"metadata": meta, "data": []}])
    kept = {e["name_en"] for e in clean[0]["metadata"]}
    assert kept == {"Date of first publication", "Last modified date", "Indicator name", "Calculation methodology (briefly)"}
    assert san["kept_entries_dropped_as_contact_like"] == 1   # Note; остальные — вне перечня полей
    assert san["metadata_entries_dropped"] == 4
    # телефон отдельно от даты в одном значении всё равно ловится
    c2, s2 = refresh.sanitize([{"metadata": [_entry("Note", "2026-11-25, тел 000 00 000 00 01")], "data": []}])
    assert c2[0]["metadata"] == [] and s2["kept_entries_dropped_as_contact_like"] == 1


def test_real_file_keeps_dates_if_present(tmp_path):
    import pytest
    raw = ROOT / "data/raw/siat_1329_20261125/sdmx_data_1329.json"   # локальный файл вне git
    if not raw.is_file():
        pytest.skip("настоящий файл набора 1329 в этой копии не лежит (в git его нет)")
    doc = json.loads(raw.read_text(encoding="utf-8"))
    clean, san = refresh.sanitize(doc)
    assert san["kept_entries_dropped_as_contact_like"] == 0
    names = {e["name_en"] for e in clean[0]["metadata"]}
    assert {"Date of first publication", "Last modified date"} <= names


def _bracket_item(code, hints, base="Тестовый товар W7", **vals):
    """Позиция, у которой в названии на каждом языке стоит указание в скобках."""
    return {"Code": code, "Klassifikator": f"{base} ({hints['uz']})", "Klassifikator_ru": f"{base} ({hints['ru']})",
            "Klassifikator_en": f"{base} ({hints['en']})", "Klassifikator_uzc": f"{base} ({hints['uzc']})", **vals}


def test_d5_bracket_unit_derived_is_accepted(tmp_path):
    new = _bracket_item("099", {"ru": "кг", "uz": "kg", "en": "kg", "uzc": "кг"}, **{"2024-M01": 10})
    r, _ = _run(tmp_path, ITEMS + [new])
    assert r["status"] == "ok", r
    assert "Тестовый товар W7 (кг)" in r["changes"]["new_series"]
    rows = read_tidy(tmp_path / "snaps" / "2026-12-15" / "tidy.csv")
    assert {x.unit for x in rows if x.product.startswith("Тестовый")} == {"сум/кг"}


def test_d5_unknown_bracket_refusal_says_what_to_do_and_hints_work(tmp_path):
    h = {"ru": "пачка", "uz": "pachka", "en": "pack", "uzc": "пачка"}
    new = _bracket_item("099", h, **{"2024-M01": 10})
    r, _ = _run(tmp_path, ITEMS + [new])
    assert r["status"] == "refused" and "unit_hints" in r["refusal_reason"] and "not_unit" in r["refusal_reason"]
    assert not (tmp_path / "snaps" / "2026-12-15").exists()
    # без правки кода: единицы подсказываются параметром
    r2, _ = _run(tmp_path, ITEMS + [new], unit_hints={x: "сум/кг" for x in ("пачка", "pachka", "pack")})
    assert r2["status"] == "ok"
    # подсказка не остаётся в замороженном модуле
    from mc_data.adapters import siat_sdmx
    assert "pachka" not in siat_sdmx.UNIT_OF_NAME_HINT and "кг" not in siat_sdmx.UNIT_OF_NAME_HINT


def test_d5_bad_unit_hint_refused_and_not_unit(tmp_path):
    h = {"ru": "пачка", "uz": "pachka", "en": "pack", "uzc": "пачка"}
    new = _bracket_item("099", h, **{"2024-M01": 10})
    r, _ = _run(tmp_path, ITEMS + [new], unit_hints={"пачка": "рубли"})
    assert r["status"] == "refused" and "допустимые единицы" in r["refusal_reason"]
    # уточнение названия, а не единица: единица берётся из метаданных набора
    r2, _ = _run(tmp_path, ITEMS + [new], not_unit=["пачка", "pachka", "pack"])
    assert r2["status"] == "ok"
