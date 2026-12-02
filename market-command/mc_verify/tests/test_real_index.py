"""Индекс W1 на реальных ценах (набор 1329). Нужен сырой файл real_index/sdmx_data_1329.json — иначе пропуск с причиной."""
import copy
import json

import pytest

from mc_verify import real_index as R

from .conftest import ROOT

D = ROOT / "real_index"


def _need(name):
    p = D / name
    if not p.exists():
        pytest.skip(f"нет {name}: снимок набора 1329 есть только в чистой комнате W7 (real_index/)")
    return p


def test_jevons_decimal_simple():
    assert float(R.jevons_decimal([2.0, 8.0], [1.0, 2.0])) == pytest.approx(100 * (2 * 4) ** 0.5, rel=1e-15)


def test_raw_sha_and_counts():
    p = _need("sdmx_data_1329.json")
    assert R.sha(p) == R.RAW_SHA256
    c = R.counts(R.parse_raw(p))
    assert (c["series"], c["periods"], c["values"], c["zeros"]) == (42, 70, 2797, 143)


def test_full_recalc_matches_and_detects_planted_change():
    raw_p = _need("sdmx_data_1329.json")
    raw = R.parse_raw(raw_p)
    spec = json.loads((D / "siat_1329.json").read_text(encoding="utf-8"))
    idx_doc = json.loads(_need("siat_1329_index.json").read_text(encoding="utf-8"))
    mine, window, base = R.recompute_index(raw, spec)
    res = R.compare_index(mine, window, base, _need("index_1329.csv"), idx_doc, raw)
    assert res["values_compared_csv"] == 290 and not res["differences"]
    # подложенная ошибка: цена одного товара в одном месяце +0.1 % — пересчёт обязан разойтись
    raw2 = copy.deepcopy(raw)
    raw2["series"]["001"]["cells"]["2024-05"]["value"] *= 1.001
    mine2, _, _ = R.recompute_index(raw2, spec)
    res2 = R.compare_index(mine2, window, base, D / "index_1329.csv", idx_doc, raw2)
    assert any(d.get("month") == "2024-05" for d in res2["differences"])


def test_all_observations_match_cells():
    raw = R.parse_raw(_need("sdmx_data_1329.json"))
    obs = json.loads(_need("siat_1329_observations.json").read_text(encoding="utf-8"))
    r = R.check_observations(raw, obs)
    assert r["observations_checked"] == 2797 and not r["mismatches"] and not r["nonzero_cells_without_record"]
