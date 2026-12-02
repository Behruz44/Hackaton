"""Тесты генератора F5 (без вызова продукта): воспроизводимость, истина, классификация."""
from __future__ import annotations

import csv
from decimal import Decimal

import pytest

from . import common, gen_claims as g

ROOT_PILOT = "pilot:test"


@pytest.fixture(scope="module")
def series():
    return common.read_snapshot()


@pytest.fixture(scope="module")
def gen(series):
    return g.generate(ROOT_PILOT, series)


def test_reproducible(series, gen):
    again = g.generate(ROOT_PILOT, series)
    assert common.sha256_obj(gen) == common.sha256_obj(again)
    other = g.generate("pilot:other", series)
    assert common.sha256_obj(gen["T"]) != common.sha256_obj(other["T"])


def test_sizes_match_protocol(gen):
    assert {k: len(v) for k, v in gen.items()} == {"T": 300, "F": 300, "C": 150, "E": 50}


def test_reader_matches_csv_counts(series):
    rows = list(csv.DictReader(open(common.ROOT / common.SNAPSHOT_CSV, encoding="utf-8")))
    assert sum(len(s["values"]) for s in series.values()) == len(rows)
    assert len(series["Крупа манная"]["values"]) == 30


def test_true_and_false_hold_with_margin(gen):
    for c in gen["T"]:
        f, t = c["form"], c["truth"]
        tol = f.get("tolerance", g.default_tolerance(f["magnitude"]) if f["qualifier"] == "about" else 0.0)
        assert g.holds(t["x"], f["direction"], f["magnitude"], f["qualifier"], tol)
        if f["qualifier"] == "about":
            assert abs(t["x"] - g.sign_of(f["direction"]) * f["magnitude"]) <= 0.25 * tol + 1e-12
        else:
            assert g.margin_to_edge(t["x"], f["direction"], f["magnitude"], f["qualifier"], tol) >= g.MARGIN - 1e-9
    for c in gen["F"]:
        f, t = c["form"], c["truth"]
        tol = f.get("tolerance") or 0.0
        assert not g.holds(t["x"], f["direction"], f["magnitude"], f["qualifier"], tol)
        assert g.margin_to_edge(t["x"], f["direction"], f["magnitude"], f["qualifier"], tol) >= g.MARGIN - 1e-9


def test_float_recompute_matches_decimal(series, gen):
    raw = {}
    for r in csv.DictReader(open(common.ROOT / common.SNAPSHOT_CSV, encoding="utf-8")):
        raw[(r["product"], r["period_start"][:7])] = r["value"]
    for c in gen["T"][:80] + gen["F"][:80]:
        f = c["form"]
        d = g.recompute_decimal((raw[(f["product"], f["period_b"])], raw[(f["product"], f["period_a"])]), f["unit"])
        assert abs(Decimal(repr(c["truth"]["x"])) - d) <= Decimal("1e-9") * max(Decimal(1), abs(d))


def test_uncovered_really_uncovered(series, gen):
    for c in gen["C"]:
        f = c["form"]
        vals = series[f["product"]]["values"]
        assert f["period_a"] not in vals or f["period_b"] not in vals


def test_default_tolerance():
    assert g.default_tolerance(0.15) == pytest.approx(0.005)
    assert g.default_tolerance(10.0) == pytest.approx(0.5)
    assert g.default_tolerance(3.27) == pytest.approx(0.005)
    assert g.default_tolerance(2.5) == pytest.approx(0.05)


def _ok(result):
    return {"ok": True, "result": result, "seconds": 0.0}


def test_classify_mock_outputs(gen):
    t = gen["T"][0]
    good = {"status": "checked", "verdict": {"status": "supported_within_limits"},
            "recomputed": {"value": t["truth"]["x"]}, "claim": {"formal": {}}}
    assert g.classify(t, _ok(good))["pass"] and g.classify(t, _ok(good))["value_ok"]
    bad = dict(good, verdict={"status": "refuted"})
    assert not g.classify(t, _ok(bad))["pass"]
    off = dict(good, recomputed={"value": t["truth"]["x"] + 1e-3})
    assert not g.classify(t, _ok(off))["value_ok"]
    assert not g.classify(t, {"ok": False, "error": "boom", "seconds": 0})["pass"]
    c = gen["C"][0]
    assert not g.classify(c, _ok({"status": "checked", "verdict": {"status": "refuted"}}))["pass"]
    assert g.classify(c, _ok({"status": "checked", "verdict": {"status": "non_identifiable"}}))["pass"]
    assert g.classify(c, _ok({"status": "refused", "refusal_reason": "нет месяца"}))["pass"]
    e = gen["E"][0]
    assert not g.classify(e, _ok({"status": "refused", "refusal_reason": " "}))["pass"]
    assert g.classify(e, _ok({"status": "refused", "refusal_reason": "товара нет в каталоге"}))["pass"]


def test_set_s_exact_and_disjoint(series):
    assert g.exact_designs_ok()
    s = g.generate_s(ROOT_PILOT, series)
    assert len(s) == g.S_SIZE
    cells = [(p, m) for c in s for p, ms in c["cells"].items() for m in ms]
    assert len(cells) == len(set(cells))
    for c in s:
        f, t = c["form"], c["truth"]
        assert g.holds(t["x"], f["direction"], f["magnitude"], f["qualifier"], f["tolerance"]) == t["holds"]


def test_synthetic_observations_rehash(series):
    import json
    from mc_contracts import hashing
    s = g.generate_s(ROOT_PILOT, series)[:20]
    real = json.loads((common.ROOT / "handoffs/w1/siat_1329_observations.json").read_text(encoding="utf-8"))
    syn = g.synthetic_observations(real, s)
    changed = [r for r in syn["records"] if r.get("synthetic")]
    assert len(changed) == 40
    for r in changed:
        body = {k: v for k, v in r.items() if k != "content_hash"}
        assert r["content_hash"] == hashing.content_hash(body)
