"""F8 «Справка экономиста»: схема данных (все поля, ссылки https, id рядов существуют) и интерфейс econ."""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import jsonschema
import pytest

import mc_mvp.econ as econ
from mc_mvp.provenance import ROOT, sha256_file

DATA = ROOT / "mc_mvp" / "econ"
SCHEMA = DATA / "schema"


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


SOURCES = load("sources.json")
NOTES = load("notes.json")
PAIRS = load("pairs.json")
REAL = json.loads((ROOT / "mc_model" / "real_pairs.json").read_text(encoding="utf-8"))


def snapshot_names() -> set[str]:
    with (ROOT / "data" / "tidy" / "siat_1329_20261125.csv").open(encoding="utf-8", newline="") as f:
        return {r["product"] for r in csv.DictReader(f) if r["variable"] == "retail_price_stores"}


def all_claims():
    """(где, утверждение) по всем блокам и всем разделам всех справок."""
    for b, claims in NOTES["blocks"].items():
        for c in claims:
            yield f"blocks.{b}", c
    for pid, n in NOTES["notes"].items():
        for sec, spec in n["sections"].items():
            for c in spec["claims"]:
                yield f"{pid}.{sec}", c


def all_texts():
    for where, c in all_claims():
        yield where, c["ru"]
        yield where, c["uz"]
    for p in PAIRS["pairs"]:
        for k in ("mechanism_ru", "mechanism_uz", "caveats_ru", "caveats_uz", "expected_lag_ru"):
            yield p["id"], p[k]
    for r in PAIRS["rejected"]:
        yield r["product"], r["reason_ru"]
        yield r["product"], r["reason_uz"]


@pytest.mark.parametrize("name", ["sources", "notes", "pairs"])
def test_files_match_schema(name):
    schema = json.loads((SCHEMA / f"{name}.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(load(f"{name}.json"))


def test_module_is_econ_py_not_data_dir():
    assert Path(econ.__file__).name == "econ.py"
    assert not (DATA / "__init__.py").exists()


def test_sources_https_and_opened_with_webfetch():
    for sid, s in SOURCES["sources"].items():
        assert s["url"].startswith("https://"), sid
        assert s["opened_via"] == "WebFetch" and s["opened"] == "2026-11-29", sid


def test_every_source_is_cited():
    cited = {s for _, c in all_claims() for s in c["sources"]}
    cited |= {s for p in PAIRS["pairs"] for s in p["sources"]} | {s for r in PAIRS["rejected"] for s in r["sources"]}
    limits = ROOT / "docs" / "econ" / "limits.md"
    if limits.exists():
        cited |= set(re.findall(r"\bS[0-9]{2}\b", limits.read_text(encoding="utf-8")))
    assert set(SOURCES["sources"]) <= cited, sorted(set(SOURCES["sources"]) - cited)


def test_all_cited_sources_exist():
    reg = SOURCES["sources"]
    for where, c in all_claims():
        assert all(s in reg for s in c["sources"]), where
    for p in PAIRS["pairs"]:
        assert all(s in reg for s in p["sources"]), p["id"]
    for r in PAIRS["rejected"]:
        assert all(s in reg for s in r["sources"]), r["product"]
    for where, text in all_texts():
        for s in re.findall(r"\(S([0-9]{2})\)", text):
            assert f"S{s}" in reg, where


def test_project_refs_exist():
    for where, c in all_claims():
        for ref in c.get("refs", []):
            assert (ROOT / ref).exists(), (where, ref)


def test_notes_cover_exactly_the_seven_real_pairs():
    real = {p["id"]: p for p in REAL["pairs"]}
    assert set(NOTES["notes"]) == set(real) and len(real) == 7
    for pid, n in NOTES["notes"].items():
        assert (n["product"], n["input"]) == (real[pid]["product"], real[pid]["input"]), pid


def test_each_note_has_every_section_and_a_sourced_fact():
    for pid, n in NOTES["notes"].items():
        for sec in econ.SECTIONS:
            spec = n["sections"][sec]
            assert all(b in NOTES["blocks"] for b in spec["blocks"]), (pid, sec)
            merged = [c for b in spec["blocks"] for c in NOTES["blocks"][b]] + spec["claims"]
            assert merged, (pid, sec)
        facts = [c for sec in econ.SECTIONS for b in n["sections"][sec]["blocks"] for c in NOTES["blocks"][b]]
        facts += [c for sec in econ.SECTIONS for c in n["sections"][sec]["claims"]]
        assert any(c["kind"] == "fact" and c["sources"] for c in facts), pid
        data = [c for b in n["sections"]["direct_cost_data"]["blocks"] for c in NOTES["blocks"][b]]
        data += n["sections"]["direct_cost_data"]["claims"]
        assert all(c.get("availability") for c in data), pid


def test_uz_marked_not_proofread():
    assert NOTES["uz_review"] == PAIRS["uz_review"] == econ.UZ_REVIEW == "не вычитано носителем"


FORBIDDEN = ("сговор", "картел", "наруш", "злоупотреб", "манипул", "виновн", "доказа",
             "til biriktir", "kartel", "buzil", "qoidabuzar", "aybdor")


def test_no_claims_of_violations_or_collusion():
    for where, text in all_texts():
        low = text.lower()
        assert not any(w in low for w in FORBIDDEN), (where, text)


def test_quotes_are_short():
    for where, text in all_texts():
        for q in re.findall(r"«([^»]*)»|“([^”]*)”|\"([^\"]*)\"", text):
            words = "".join(q).split()
            assert len(words) <= 15, (where, q)


def test_new_pairs_series_exist_in_snapshot_and_are_new():
    names = snapshot_names()
    real_ids = {p["id"] for p in REAL["pairs"]}
    real_pairs = {(p["product"], p["input"]) for p in REAL["pairs"]}
    ids = [p["id"] for p in PAIRS["pairs"]]
    assert 1 <= len(ids) <= 10 and len(set(ids)) == len(ids)
    assert not set(ids) & real_ids
    for p in PAIRS["pairs"]:
        assert p["product"] in names and p["input"] in names, p["id"]
        assert p["product"] != p["input"] and (p["product"], p["input"]) not in real_pairs, p["id"]
        assert p["sources"], p["id"]


def test_rejected_pairs_name_existing_or_explained_series():
    names = snapshot_names()
    for r in PAIRS["rejected"]:
        assert r["product"] in names, r["product"]


# --- интерфейс -----------------------------------------------------------------------------------------------

def test_note_full_ru_and_uz():
    for pid in NOTES["notes"]:
        for lang in econ.LANGS:
            r = econ.note(pid, lang)
            assert r["status"] == "ok" and r["kind"] == "full" and r["lang"] == lang
            assert [s["id"] for s in r["sections"]] == list(econ.SECTIONS)
            assert all(c["text"] for s in r["sections"] for c in s["claims"])
            assert r["sources"] and all(s["url"].startswith("https://") for s in r["sources"])
            cited = {x for s in r["sections"] for c in s["claims"] for x in c["sources"]}
            assert cited == {s["id"] for s in r["sources"]}
            assert r["disclaimer"]
            assert (r.get("review_note") == "не вычитано носителем") == (lang == "uz")
            prov = r["provenance"]["inputs"]["notes"]
            assert prov["sha256"] == sha256_file(ROOT / "mc_mvp" / "econ" / "notes.json")


def test_note_short_for_new_pairs():
    for p in PAIRS["pairs"]:
        r = econ.note(p["id"], "uz")
        assert r["status"] == "ok" and r["kind"] == "short" and r["review_note"] == "не вычитано носителем"
        assert r["sources"] and r["product"] == p["product"] and r["input"] == p["input"]
        cited = {x for s in r["sections"] for c in s["claims"] for x in c["sources"]}
        assert cited == {s["id"] for s in r["sources"]} and set(p["sources"]) <= cited


@pytest.mark.parametrize("args", [("нет_такой",), (None,), (123,), ("",), ("bread_flour1", "en"), ("bread_flour1", None)])
def test_note_refuses_bad_input_without_exception(args):
    r = econ.note(*args)
    assert r["status"] == "refused" and r["refusal_reason"]


def test_pairs_api():
    out = econ.pairs()
    assert [p["id"] for p in out] == [p["id"] for p in PAIRS["pairs"]]
    for p in out:
        assert p["in_snapshot"] is True and p["variable"] == "retail_price_stores"
        assert p["sources"] and all(s["url"].startswith("https://") for s in p["sources"])
        assert p["provenance"]["inputs"]["snapshot"]["path"] == "data/tidy/siat_1329_20261125.csv"
        assert p["uz_review"] == "не вычитано носителем"


def test_rejected_api():
    assert econ.rejected() == PAIRS["rejected"]


def test_limits_doc_cites_existing_sources_and_makes_no_violation_claims():
    path = ROOT / "docs" / "econ" / "limits.md"
    if not path.exists():
        pytest.skip("docs/econ/limits.md ещё не написан")
    text = path.read_text(encoding="utf-8")
    cited = set(re.findall(r"\bS[0-9]{2}\b", text))
    assert cited and cited <= set(SOURCES["sources"]), sorted(cited - set(SOURCES["sources"]))
    assert not any(w in text.lower() for w in FORBIDDEN)
    for ref in re.findall(r"`((?:mc_[a-z_]+|docs|data)/[^`\s]+)`", text):
        assert (ROOT / ref).exists(), ref


def test_api_results_do_not_share_cached_state():
    r = econ.rejected()
    r[0]["sources"].append("S99")
    assert "S99" not in econ.rejected()[0]["sources"]
    a, b = econ.pairs()[:2]
    a["provenance"]["params"]["x"] = 1
    assert "x" not in b["provenance"]["params"] and "x" not in econ.pairs()[0]["provenance"]["params"]
    n = econ.note("bread_flour1")
    n["sections"][3]["claims"][0]["dataset"]["codes"].append("junk")
    assert "junk" not in econ.note("bread_flour1")["sections"][3]["claims"][0]["dataset"]["codes"]
