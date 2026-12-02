import json

import pytest

from mc_verify.checker import check_file, check_document
from .conftest import FIX, load

VALID = sorted((FIX / "valid").glob("*.json"))
STREAMS = sorted(p for p in (FIX / "streams").glob("*.json") if p.name != "expected.json")
INVALID = load("invalid/expected.json")

# README, таблица фикстур: правило, которое должно выводиться для вопроса в каждом корректном пакете
README_RULE = {
    "bundle_valid.json": "R6", "bundle_model_rejected.json": "R1", "bundle_noise_limited.json": "R5",
    "bundle_budget_exhausted.json": "R4", "bundle_with_revision.json": "R2", "bundle_blindspot_supported.json": "R6",
}


@pytest.mark.parametrize("p", VALID, ids=lambda p: p.name)
def test_valid_bundles_have_no_findings(p):
    ch = check_file(p)
    assert ch.findings == [], [f.line() for f in ch.findings]


@pytest.mark.parametrize("p", STREAMS, ids=lambda p: p.name)
def test_stream_fixtures_have_no_findings(p):
    ch = check_file(p)
    assert ch.findings == [], [f.line() for f in ch.findings]
    assert ch.is_handoff


@pytest.mark.parametrize("name", sorted(INVALID), ids=str)
def test_invalid_expected_code_found(name):
    ch = check_file(FIX / "invalid" / name)
    codes = {f.code for f in ch.findings}
    assert set(INVALID[name]) <= codes, (INVALID[name], [f.line() for f in ch.findings])
    assert "E_INTERNAL" not in codes


@pytest.mark.parametrize("name,rule", sorted(README_RULE.items()))
def test_readme_rule_per_valid_bundle(name, rule):
    ch = check_document(load(f"valid/{name}"))
    assert ch.derive_question("q_cost_only")["rule"] == rule


def test_stream_expected_statuses():
    exp = load("streams/expected.json")
    for inp, e in exp.items():
        ref = load(f"streams/{e['reference_output']}")
        ch = check_document(ref)
        if "question" in e:
            d = ch.derive_question(e["question"])
            assert (d["status"], d["stop"]) == (e["status"], e["stop_condition"]), inp
            assert ref["stop_condition"] == e["stop_condition"]
        live = [v for v in ch.live_verdicts if v["subject"]["id"] == e.get("question", e.get("claim"))]
        assert [v["status"] for v in live] == [e["status"]], inp


def test_with_revision_old_verdict_checked_at_issue_time():
    ch = check_document(load("valid/bundle_with_revision.json"))
    import datetime as dt
    old = ch.verdicts["vrd_cost_only"]
    t = dt.datetime.strptime(old["issued_at"], "%Y-%m-%dT%H:%M:%SZ")
    assert ch.derive_question("q_cost_only", t)["rule"] == "R6"
    assert ch.derive_question("q_cost_only")["answer"] == "conduct_changed"
