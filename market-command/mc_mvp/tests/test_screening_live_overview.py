"""T-SCREEN-3: run_all(start, end) — обзор всех пар каталога на окне; семьи и поправка в ответе; те же p, что run()."""
from __future__ import annotations

import json

import pytest

from mc_mvp import catalog
from mc_mvp import screening_live as sl
from mc_mvp.provenance import ROOT
from mc_screen.model import holm

RECORDED = json.loads((ROOT / sl.RECORDED_W9).read_text(encoding="utf-8"))
RECORDED_BY_ID = {s["pair_id"]: s for s in RECORDED["signals"]}
CAT_PAIRS = catalog.pairs()
DECLARED_IDS = [p["pair_id"] for p in sl._declared_pairs()]
ECON_IDS = [p["id"] for p in CAT_PAIRS if p["origin"] == sl.ECON_PAIRS]


@pytest.fixture(scope="module")
def overview():
    return sl.run_all(*sl.RECORDED_WINDOW)


def test_families_and_correction_are_written(overview):
    assert overview["status"] == "ok" and overview["family_definition"] == sl.FAMILY_DEFINITION
    fams = {f["id"]: f for f in overview["families"]}
    assert set(fams) == {"w9_declared", "econ_declared"}
    assert fams["w9_declared"]["members"] == DECLARED_IDS and fams["w9_declared"]["size"] == 7
    assert fams["econ_declared"]["members"] == ECON_IDS and fams["econ_declared"]["size"] == len(ECON_IDS) == 10
    assert fams["econ_declared"]["declared_in_file"] == 10 and fams["econ_declared"]["note"] is None
    for f in fams.values():
        assert (f["method"], f["alpha"]) == ("holm", 0.05)
    assert overview["table_wide"]["size"] == 17 and overview["table_wide"]["column"] == "p_holm_table"
    assert [r["pair_id"] for r in overview["rows"]] == [p["id"] for p in CAT_PAIRS]


def test_every_row_has_the_same_p_as_run_one_by_one(overview):
    for row in overview["rows"]:
        one = sl.run(row["input_id"], row["output_id"], *sl.RECORDED_WINDOW)
        assert one["pair"]["pair_id"] == row["pair_id"]
        assert (one["p_value"], one["p_adjusted"], one["status"]) == (row["p_value"], row["p_holm"], row["status"])
        assert one["holm"]["family_size"] == row["family_size"]


def test_original_seven_match_recorded_w9(overview):
    rows = {r["pair_id"]: r for r in overview["rows"]}
    for pid in DECLARED_IDS:
        rec, row = RECORDED_BY_ID[pid], rows[pid]
        assert (row["p_value"], row["p_holm"]) == (rec["p_value"], rec["p_adjusted"])
        assert row["core_status"] == rec["status"] and row["selection"] == sl.W9_LABEL
        assert row["status"] == ("refused" if rec["status"] == "insufficient_data" else rec["status"])
    assert overview["provenance"]["params"]["core_output_content_hash"]["w9_declared"] == RECORDED["content_hash"]


def test_econ_pairs_are_labelled(overview):
    for row in overview["rows"]:
        if row["pair_id"] in ECON_IDS:
            assert row["selection"] == sl.ECON_LABEL == "выбраны по механизму, часть рядов просматривалась до объявления"
            assert row["origin"] == sl.ECON_PAIRS and row["family"] == "econ_declared"
            viewed = {n for p in sl._declared_pairs() for n in (p["input_name"], p["output_name"])}
            assert set(row["series_viewed_before_declaration"]) == {row["input_name"], row["output_name"]} & viewed
        else:
            assert "disclosure" not in row
    barley = next(r for r in overview["rows"] if r["pair_id"] == "feed_barley")
    assert "до объявления пар ECON" in barley["disclosure"]


def test_table_wide_holm_is_reference_only(overview):
    tested = [r for r in overview["rows"] if r["p_value"] is not None]
    expected = holm([r["p_value"] for r in tested], 17)
    assert [r["p_holm_table"] for r in tested] == [round(q, 10) for q in expected]
    bread = next(r for r in overview["rows"] if r["pair_id"] == "bread_flour1")
    assert bread["status"] == "signal" and bread["p_holm"] == 0.021 and bread["p_holm_table"] == 0.051
    assert overview["table_wide"]["signals_at_alpha"] == sum(r["p_holm_table"] <= 0.05 for r in tested)
    assert any("p_holm_table" in x for x in overview["limits"])
    assert overview["counts"] == {s: sum(r["status"] == s for r in overview["rows"])
                                  for s in ("signal", "no_signal", "refused")}


def test_other_window_also_matches_run():
    res = sl.run_all("2022-03", "2026-08")
    assert res["status"] == "ok" and res["window"]["n_months"] == 54
    for row in res["rows"]:
        one = sl.run(row["input_id"], row["output_id"], "2022-03", "2026-08")
        assert (one["p_value"], one["p_adjusted"], one["status"]) == (row["p_value"], row["p_holm"], row["status"])
    json.dumps(res, allow_nan=False)


@pytest.mark.parametrize("start, end, code", [
    ("2021-13", "2026-10", "bad_month"), ("2026-10", "2021-01", "window_reversed"),
    ("2020-01", "2026-10", "window_outside_snapshot"), (None, "2026-10", "bad_argument"),
])
def test_bad_window_is_refused(start, end, code):
    res = sl.run_all(start, end)
    assert res["status"] == "refused" and res["refusal_reason"]["code"] == code and res["rows"] == []
    assert res["provenance"] is not None


def test_repeat_window_comes_from_cache(monkeypatch):
    sl.clear_cache()
    calls = []
    real = sl.screen
    monkeypatch.setattr(sl, "screen", lambda doc, config: calls.append(1) or real(doc, config))
    first = sl.run_all("2021-06", "2026-10")
    n = len(calls)
    second = sl.run_all("2021-06", "2026-10")
    assert n == 2 and len(calls) == n and first == second          # две семьи — два расчёта, повтор — из кэша


def test_without_catalog_only_declared_family(monkeypatch):
    monkeypatch.setattr(sl, "_catalog", lambda: None)
    res = sl.run_all(*sl.RECORDED_WINDOW)
    assert [f["id"] for f in res["families"]] == ["w9_declared"] and len(res["rows"]) == 7
    assert res["table_wide"]["size"] == 7
    assert [r["p_holm"] for r in res["rows"]] == [r["p_holm_table"] for r in res["rows"]]


def test_overview_evidence_is_consistent():
    rep = json.loads((ROOT / "evidence/mvp/screening/run_all.json").read_text(encoding="utf-8"))
    assert rep["timing"]["pairs"] == 17 and rep["timing"]["repeat_identical"] is True
    assert rep["timing"]["cold_median"] > rep["timing"]["warm_median"] > 0
    assert rep["overview"] == json.loads(json.dumps(sl.run_all(*sl.RECORDED_WINDOW)))
