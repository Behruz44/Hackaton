"""F1: каталог сверяется с независимым пересчётом прямо по CSV снимка (модуль csv, без mc_data)."""
import csv
import hashlib
import json
import re
import time
from collections import defaultdict
from pathlib import Path

import pytest

from mc_mvp import catalog
from mc_mvp.provenance import ROOT

CSV = ROOT / "data/tidy/siat_1329_20261125.csv"


def _recount():
    by = defaultdict(list)
    with CSV.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            by[r["product"]].append(r)
    out = {}
    for product, rs in by.items():
        months = sorted({r["period_start"][:7] for r in rs})
        y0, m0 = int(months[0][:4]), int(months[0][5:])
        y1, m1 = int(months[-1][:4]), int(months[-1][5:])
        total = (y1 - y0) * 12 + m1 - m0 + 1
        out[product] = {"n": len(rs), "first": months[0], "last": months[-1], "missing": total - len(set(months)),
                        "unit": rs[0]["unit"]}
    return out


def test_every_series_matches_direct_recount():
    want, got = _recount(), {s["product_ru"]: s for s in catalog.list_series()}
    assert set(got) == set(want) and len(got) == 42
    for product, w in want.items():
        s = got[product]
        assert (s["n_obs"], s["periods"], s["missing"], s["unit"]) == (w["n"], [w["first"], w["last"]], w["missing"], w["unit"])
        assert len(s["missing_periods"]) == s["missing"]
        assert s["freq"] == "monthly"


def test_known_gaps_by_hand():
    s = catalog.series("watermelon")
    assert s["missing_periods"] == ["2025-03", "2025-04", "2026-02", "2026-03", "2026-04"]
    assert catalog.series("melon")["missing"] == 2


def test_snapshot_hash_source_and_names():
    sha = hashlib.sha256(CSV.read_bytes()).hexdigest()
    ids = set()
    for s in catalog.list_series():
        assert s["snapshot_sha256"] == sha and re.fullmatch(r"[0-9a-f]{64}", s["raw_sha256"])
        assert "siat.stat.uz" in s["source"] and s["source_url"].startswith("https://")
        assert s["name_ru"] and s["name_uz"] and s["unit_uz"] and s["region_uz"]
        # официальная орфография: только ʻ U+02BB и ʼ U+02BC, без U+2018/U+2019, апострофа и обратного апострофа
        for text in (s["name_uz"], s["unit_uz"], s["region_uz"], s["variable_uz"]):
            assert not re.search("[‘’'`´]", text), text
        ids.add(s["id"])
    assert len(ids) == 42
    assert "Bugʻdoy" == catalog.series("wheat")["name_uz"]


def test_list_series_fast_and_copies():
    t = time.perf_counter()
    s = catalog.list_series()
    assert time.perf_counter() - t < 1.0
    s[0]["n_obs"] = -1
    assert catalog.list_series()[0]["n_obs"] != -1


def test_series_unknown_is_refusal_not_exception():
    r = catalog.series("no_such")
    assert r["status"] == "refused" and r["refusal_reason"]


def test_pairs_are_the_seven_real_pairs():
    real = json.loads((ROOT / "mc_model/real_pairs.json").read_text(encoding="utf-8"))["pairs"]
    got = catalog.pairs()
    assert not (ROOT / "mc_mvp/econ/pairs.json").exists() or len(got) >= 7
    base = [p for p in got if p["origin"] == catalog.REAL_PAIRS]
    assert [p["id"] for p in base] == [p["id"] for p in real] and len(base) == 7
    ids = {s["id"] for s in catalog.list_series()}
    for p in got:
        assert p["input_id"] in ids and p["output_id"] in ids and p["rationale"]
    assert next(p for p in got if p["id"] == "beef_feed")["input_id"] == "compound_feed"


def _with_econ(monkeypatch, tmp_path, content):
    f = tmp_path / "pairs.json"
    f.write_text(content, encoding="utf-8")
    monkeypatch.setattr(catalog, "ECON_PAIRS", str(f))  # ROOT / абсолютный путь = этот путь


def test_econ_pairs_added_and_missing_series_refused(monkeypatch, tmp_path):
    econ = {"pairs": [
        {"id": "ok1", "input_id": "wheat", "output_id": "flour_first", "rationale": "мука из пшеницы"},
        {"id": "ru_names", "input": "Картофель", "product": "Лук репчатый", "rationale": "тест"},
        {"id": "bad_in", "input_id": "uranium", "output_id": "beef", "rationale": "x"},
        {"id": "bad_out", "input_id": "wheat", "output_id": "gold", "rationale": "x"},
        {"id": "same", "input_id": "wheat", "output_id": "wheat", "rationale": "x"},
        {"id": "ok1", "input_id": "wheat", "output_id": "bran", "rationale": "дубль id"},
    ]}
    _with_econ(monkeypatch, tmp_path, json.dumps(econ))
    chk = catalog.pairs_checked()
    ok = {p["id"] for p in chk["pairs"]}
    assert {"ok1", "ru_names", "beef_feed"} <= ok and len(chk["pairs"]) == 9
    refused = {r["id"]: r["refusal_reason"] for r in chk["refused"]}
    assert set(refused) == {"bad_in", "bad_out", "same", "ok1"}
    assert "uranium" in refused["bad_in"] and "gold" in refused["bad_out"]
    assert catalog.pairs() == chk["pairs"]


def test_broken_econ_file_is_refusal(monkeypatch, tmp_path):
    _with_econ(monkeypatch, tmp_path, "{не json")
    chk = catalog.pairs_checked()
    assert len(chk["pairs"]) == 7 and len(chk["refused"]) == 1 and "не читается" in chk["refused"][0]["refusal_reason"]


def test_evidence_file_matches_function(tmp_path):
    out = catalog.write_evidence("evidence/mvp/data/catalog.json")
    assert b"\r" not in out.read_bytes()                  # LF на любой ОС: файл в репозитории не переписывается с CRLF
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["series_count"] == 42 and data["series"] == catalog.list_series()
    assert data["provenance"]["inputs"]["snapshot"]["sha256"] == hashlib.sha256(CSV.read_bytes()).hexdigest()


def test_name_uz_official_from_file_and_w7_d3():
    doc = json.loads((ROOT / "mc_mvp/names_uz.json").read_text(encoding="utf-8"))
    assert set(doc) == {"source", "orthography", "names"}          # ни одного поля метаданных
    assert all(set(v) == {"uz", "uz_as_in_file"} for v in doc["names"].values()) and len(doc["names"]) == 42
    text = json.dumps(doc, ensure_ascii=False)
    assert not re.search(r"@|\+998|Contact|preparer", text)
    s = {x["product_ru"]: x for x in catalog.list_series()}
    assert s["Кукуруза"]["name_uz"] == "Joʻhori" and s["Шелуха"]["name_uz"] == "Shulxa"
    assert s["Мясо птицы"]["name_uz"] == "Tovuq goʻshti" and s["Комбикорм"]["name_uz"] == "Kombikorm"
    for x in s.values():
        assert x["name_uz"] == doc["names"][x["product_ru"]]["uz"] and "официальное название" in x["name_uz_status"]
        assert x["name_uz_source"] == "mc_mvp/names_uz.json"
        assert doc["names"][x["product_ru"]]["uz_as_in_file"].replace("'", "") == x["name_uz"].replace("ʻ", "").replace("ʼ", "")


def test_extract_names_uz_synthetic_skips_metadata_and_rejects_contacts():
    def raw(uz):
        item = {"Code": "1", "Klassifikator": uz, "Klassifikator_ru": "Товар", "Klassifikator_en": "x", "Klassifikator_uzc": "y"}
        meta = [{"name_en": "Official statistics preparer", "value_en": "Ivan Testov ivan@example.test"}]
        return json.dumps([{"metadata": meta, "data": [item]}], ensure_ascii=False).encode()
    d = catalog.extract_names_uz(raw("Go'sht o'rdak Sa'y"))
    assert d["names"]["Товар"]["uz"] == "Goʻsht oʻrdak Saʼy"
    assert "Ivan" not in json.dumps(d, ensure_ascii=False) and "preparer" not in json.dumps(d)
    with pytest.raises(ValueError):
        catalog.extract_names_uz(raw("tel +000 00 000 00 01"))
    with pytest.raises(ValueError):
        catalog.extract_names_uz(raw("a@b.test"))
