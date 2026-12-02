"""Построитель реального случая: окно, показатель-заместитель, неизменность значений, отказ на неполном окне."""
import json

import pytest

from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate
from mc_model import real_case as rc

CONFIG = rc.load_pairs()
RAW = "sha256:" + "ab" * 32


def _obs(product, month, value, unit="сум/кг", n=0):
    start, end = rc._bounds(month)
    rec = {
        "type": "observation", "id": f"obs_{n:040d}_r0", "variable": "retail_price_stores",
        "entity": {"product": product, "region": CONFIG["region"]}, "value": value, "category": None, "unit": unit,
        "observed_period": {"start": start, "end": end},
        "source": {"name": "тестовый источник", "ref": "https://example.invalid/data.json", "license": "LICENSE.txt"},
        "published_at": None, "retrieved_at": "2026-11-25T18:20:00Z", "available_at": "2026-11-25T18:20:00Z",
        "availability_basis": "retrieved_at", "declared_lag_days": None, "revision": 0, "supersedes": None,
        "method": "published_statistic", "raw_ref": {"sha256": RAW, "locator": f"data.json#/{product}/{month}"},
        "uncertainty": None, "epistemic_status": "observed", "synthetic": False,
    }
    rec["content_hash"] = content_hash(rec)
    return rec


def _handoff(rows):
    return {"schema_version": "0.2.0", "stream": "w1", "direction": "out", "note": "тест",
            "records": [_obs(p, m, v, n=i) for i, (p, m, v) in enumerate(rows)]}


PAIR = CONFIG["pairs"][0]            # хлеб — мука первого сорта
ROWS = [(PAIR["product"], "2021-10", 3000.0), (PAIR["product"], "2022-10", 4800.0),
        (PAIR["input"], "2021-10", 4000.0), (PAIR["input"], "2022-10", 6200.0),
        (PAIR["product"], "2023-10", 5000.0)]                       # для окна 2023-10 нет цены входа


def test_window_uses_month_twelve_months_back_and_keeps_values_and_cells():
    index = rc.index_observations(_handoff(ROWS))
    doc = rc.build_case(index, PAIR, "2022-10", "2026-11-25T19:00:00Z", CONFIG)
    obs = {r["id"]: r for r in doc["records"] if r["type"] == "observation"}
    assert {k: v["value"] for k, v in obs.items()} == {
        "obs_retail_price_t0": 3000.0, "obs_retail_price_t1": 4800.0,
        "obs_upstream_cost_t0": 4000.0, "obs_upstream_cost_t1": 6200.0}
    assert obs["obs_retail_price_t0"]["observed_period"] == {"start": "2021-10-01", "end": "2021-10-31"}
    assert obs["obs_upstream_cost_t1"]["raw_ref"] == {"sha256": RAW, "locator": f"data.json#/{PAIR['input']}/2022-10"}
    assert all(o["entity"]["product"] == PAIR["product"] and o["synthetic"] is False for o in obs.values())
    assert doc["case"]["period"] == {"start": "2021-10-01", "end": "2022-10-31"} and doc["case"]["synthetic"] is False
    assert [str(i) for i in validate(doc)] == []


def test_cost_is_labelled_as_proxy_and_points_to_the_original_observation():
    index = rc.index_observations(_handoff(ROWS))
    doc = rc.build_case(index, PAIR, "2022-10", "2026-11-25T19:00:00Z", CONFIG)
    cost = next(r for r in doc["records"] if r["id"] == "obs_upstream_cost_t1")
    assert "показатель-заместитель" in cost["source"]["name"] and PAIR["input"] in cost["source"]["name"]
    assert index[(PAIR["input"], "2022-10")]["id"] in cost["source"]["ref"]
    msr = {r["id"]: r for r in doc["records"] if r["type"] == "measurement"}
    assert "показатель-заместитель" in msr["msr_upstream_cost"]["description"]
    assert msr["msr_sales_volume"]["availability"] == msr["msr_margin_share"]["availability"] == "requires_request"
    assert msr["msr_retail_price"]["resolution"]["noise_halfwidth"] == CONFIG["noise_halfwidth_percent"]


def test_incomplete_window_gives_no_case_and_all_windows_lists_only_complete_ones():
    index = rc.index_observations(_handoff(ROWS))
    assert rc.build_case(index, PAIR, "2023-10", "2026-11-25T19:00:00Z", CONFIG) is None
    done = [(p["id"], t1) for p, t1, _ in rc.all_windows(index, CONFIG, "2026-11-25T19:00:00Z")]
    assert done == [(PAIR["id"], "2022-10")]


def test_two_live_observations_for_one_point_are_refused():
    with pytest.raises(ValueError):
        rc.index_observations(_handoff(ROWS + [(PAIR["product"], "2022-10", 4900.0)]))


def test_declared_pairs_file_is_honest_about_when_it_was_written():
    assert "ПОСЛЕ первого просмотра" in CONFIG["honest_note"]
    assert len({p["id"] for p in CONFIG["pairs"]}) == len(CONFIG["pairs"]) == 7
    assert rc._shift("2022-01", 12) == "2021-01" and rc._shift("2021-03", 5) == "2020-10"


def test_command_line_writes_one_case(tmp_path):
    src = tmp_path / "obs.json"
    src.write_text(json.dumps(_handoff(ROWS), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "case.json"
    assert rc.main(["--observations", str(src), "--pair", PAIR["id"], "--t1", "2022-10",
                    "--created-at", "2026-11-25T19:00:00Z", "-o", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["case"]["id"] == "case_real_bread_flour1_202110_202210"
    assert rc.main(["--observations", str(src), "--pair", PAIR["id"], "--t1", "2023-10",
                    "--created-at", "2026-11-25T19:00:00Z", "-o", str(out)]) == 2
