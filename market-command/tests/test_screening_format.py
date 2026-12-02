"""Проверка формата документов скрининга по интерфейсу protocol/screening/INTERFACE.md."""
from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import screening_format as sf  # noqa: E402
from mc_contracts.hashing import content_hash  # noqa: E402

SOURCE = {"name": "синтетика", "ref": "tests", "sha256": None, "viewed_before_declaration": False}
INPUT = {"schema": "mc_screen.input/0.1", "synthetic": True, "source": SOURCE,
         "pairs": [{"pair_id": "a_b", "output_name": "A", "input_name": "B", "months": ["2021-11", "2021-12", "2022-01"],
                    "output_price": [1.0, None, 1.2], "input_price": [2.0, 2.1, 2.0]}]}


def signal_doc(**over):
    s = {"pair_id": "a_b", "status": "no_signal", "n_months_used": 60, "n_input_up": 30, "n_input_down": 20, "lag_k": 3,
         "cpt_up": 0.5, "cpt_down": 0.45, "asymmetry": 0.05, "p_value": 0.4, "p_adjusted": 0.4,
         "explanation": {"by_lag": [], "episodes": [], "text": "…"}, "limits": ["цена входа — заместитель издержек"],
         "needed_data": ["прямые издержки"], "details": {}}
    s.update(over)
    doc = {"schema": "mc_screen.signal/0.1", "procedure": {"name": "pts_adl_asymmetry", "version": "0.1.0", "config_sha256": "ab"},
           "synthetic": True, "source": SOURCE, "input_sha256": "sha256:00", "family": {"alpha": 0.05, "method": "holm", "size": 1},
           "not_a_legal_finding": True, "signals": [s]}
    doc["content_hash"] = content_hash(doc)
    return doc


def test_valid_input_and_signal_pass():
    assert sf.check(INPUT) == []
    assert sf.check(signal_doc()) == []


def test_calendar_gap_and_non_positive_price_are_reported():
    bad = deepcopy(INPUT)
    bad["pairs"][0]["months"][2] = "2022-02"
    bad["pairs"][0]["input_price"][0] = 0
    text = "\n".join(sf.check(bad))
    assert "подряд" in text and "положительное число" in text


def test_insufficient_data_must_not_carry_numbers():
    assert any("null" in i for i in sf.check(signal_doc(status="insufficient_data")))
    clean = signal_doc(status="insufficient_data", cpt_up=None, cpt_down=None, asymmetry=None, p_value=None, p_adjusted=None)
    assert sf.check(clean) == []


def test_signal_above_family_level_and_tampered_hash_are_reported():
    assert any("выше уровня семейства" in i for i in sf.check(signal_doc(status="signal")))
    doc = signal_doc()
    doc["signals"][0]["asymmetry"] = 0.9
    assert any("content_hash" in i for i in sf.check(doc))


def test_legal_finding_flag_cannot_be_dropped():
    doc = signal_doc()
    doc["not_a_legal_finding"] = False
    doc["content_hash"] = content_hash({k: v for k, v in doc.items() if k != "content_hash"})
    assert any("not_a_legal_finding" in i for i in sf.check(doc))
