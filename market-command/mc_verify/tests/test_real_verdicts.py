"""Реальные вердикты ядра W3. Нужны handoffs_real/w3 (или handoffs/w3), наблюдения W1 и real_pairs.json — иначе пропуск с причиной."""
import json

import pytest

from mc_verify import real_verdicts as V

from .conftest import ROOT


def _first(*cands):
    for c in cands:
        if c.exists():
            return c
    return None


def test_real_bread_cases():
    w3 = _first(ROOT / "handoffs_real" / "w3", ROOT / "handoffs" / "w3")
    obs = _first(ROOT / "real_index" / "siat_1329_observations.json", ROOT / "handoffs" / "w1" / "siat_1329_observations.json")
    pairs = _first(ROOT / "eval_open" / "model" / "real_pairs.json", ROOT / "mc_model" / "real_pairs.json")
    if not (w3 and obs and pairs):
        pytest.skip("нет реальных выходов W3, наблюдений W1 или real_pairs.json в этом дереве")
    files = sorted(w3.glob("real_*.json"))
    if not files:
        pytest.skip("в каталоге W3 нет файлов real_*.json")
    w1 = {r["id"]: r for r in json.loads(obs.read_text(encoding="utf-8"))["records"] if r["type"] == "observation"}
    pj = json.loads(pairs.read_text(encoding="utf-8"))
    for p in files:
        r = V.check_one(json.loads(p.read_text(encoding="utf-8")), None, w1, pj)
        assert not r["problems"], (p.name, r["problems"])
        assert r["text"]["limit_sentence"] and r["text"]["proxy_in_assumptions"]


def test_pct_exact():
    assert float(V.pct(5142.5, 3205.9)) == pytest.approx(60.40737390436383, rel=1e-14)
