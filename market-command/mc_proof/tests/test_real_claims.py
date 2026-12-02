"""PROOF ENGINE на реальных данных набора 1329: handoffs/w4/real_claims_1329.json и evidence/w4/real_claims.md."""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path

import pytest

from mc_contracts.validate import validate
from mc_proof import axes as ax
from mc_proof import real_claims
from mc_proof.tests import c1_check
from mc_proof.tests.helpers import ROOT

OUT = ROOT / real_claims.OUT_PATH
TABLE = ROOT / real_claims.TABLE_PATH
# Передача W1 лежит вне репозитория: путь задаётся переменной окружения MC_W1_1329.
W1 = Path(os.environ.get("MC_W1_1329", "")) if os.environ.get("MC_W1_1329") else None
W1_NAME = "siat_1329_observations.json"


@pytest.fixture(scope="module")
def doc():
    return json.loads(OUT.read_text(encoding="utf-8"))


def _of(doc, kind):
    return [r for r in doc["records"] if r["type"] == kind]


def test_handoff_passes_validator_0_3_0_and_the_independent_c1_check(doc):
    assert doc["schema_version"] == "0.3.0"
    assert validate(doc) == []
    assert c1_check.violations(doc, every_refuted=True) == []


def test_eight_to_twelve_real_demo_claims_with_a_mix_of_verdicts(doc):
    claims, verdicts = _of(doc, "claim"), _of(doc, "verdict")
    assert 8 <= len(claims) <= 12 and len(verdicts) == len(claims)
    assert all(o["synthetic"] is False and o["variable"] == "retail_price_stores" for o in _of(doc, "observation"))
    assert all(v["data_basis"] in ("real", "none") and v["not_a_legal_finding"] is True for v in verdicts)
    statuses = Counter(v["status"] for v in verdicts)
    assert statuses["supported_within_limits"] >= 2 and statuses["refuted"] >= 2 and statuses["non_identifiable"] >= 2
    for claim in claims:
        assert real_claims.DEMO in claim["text"] and claim["stated_by"]["kind"] == "analyst"
        assert claim["formal"]["scope"] is not None


def test_supported_verdicts_rest_on_the_w1_observations(doc):
    for verdict in _of(doc, "verdict"):
        if verdict["status"] in ("supported_within_limits", "refuted"):
            assert verdict["axes"]["source_authenticity"]["result"] == "pass"
            assert "[SA-3]" in verdict["axes"]["source_authenticity"]["note"]


def test_substitutions_are_never_supported(doc):
    by_claim = {v["subject"]["id"]: v for v in _of(doc, "verdict")}
    for spec in real_claims.CLAIMS:
        if spec[12].startswith(("подмена", "товар, которого нет", "месяцы, за которые", "неверн")):
            assert by_claim[f"clm_real1329_{spec[0]}"]["status"] != "supported_within_limits", spec[0]


def test_no_legal_or_causal_wording(doc):
    written = json.dumps(_of(doc, "verdict") + _of(doc, "claim"), ensure_ascii=False).casefold()
    assert not any(m in written for m in ax.LEGAL_MARKERS + ax.CAUSAL_MARKERS)


def test_table_is_generated_from_the_committed_handoff(doc):
    report = [{"claim_id": v["subject"]["id"], "status": v["status"]} for v in _of(doc, "verdict")]
    digest = doc["note"].split("sha256:")[1].split(")")[0]
    out_sha = hashlib.sha256(OUT.read_bytes()).hexdigest()
    assert TABLE.read_text(encoding="utf-8") == real_claims.table(doc, report, W1_NAME, digest, out_sha)


@pytest.mark.skipif(W1 is None or not W1.exists(),
                    reason="MC_W1_1329 не задана или файла нет: проверка повторяемости по передаче W1 не выполнена")
def test_rebuild_from_w1_is_byte_identical():
    assert hashlib.sha256(W1.read_bytes()).hexdigest() in OUT.read_text(encoding="utf-8")
    out, _report = real_claims.run(str(W1))
    assert real_claims.dump(out) == OUT.read_text(encoding="utf-8")
