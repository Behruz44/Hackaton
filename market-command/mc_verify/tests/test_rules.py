"""Целевые проверки правил на программных правках корректных пакетов."""
import copy

from mc_verify import calc as C
from mc_verify.canon import content_hash, entry_hash, rechain_journal, rehash_records, ZERO_HASH
from mc_verify.checker import check_document
from .conftest import load


def _rec(d, rid):
    return next(r for r in d["records"] if r["id"] == rid)


def codes(d):
    return {f.code for f in check_document(d).findings}


def test_hashes_reproduce_fixture():
    d = load("valid/bundle_valid.json")
    for r in d["records"]:
        assert content_hash(r) == r["content_hash"]
    prev = ZERO_HASH
    for e in d["journal"]:
        assert e["prev_hash"] == prev and entry_hash(e, prev) == e["entry_hash"]
        prev = e["entry_hash"]
    d2 = copy.deepcopy(d)
    rehash_records(d2)
    rechain_journal(d2)
    assert d2 == d


def test_planted_error_in_own_calc_is_detected(monkeypatch):
    """Подложенная ошибка в собственной копии расчёта обнаруживается сравнением с реестром (значениями пакета)."""
    real = C.FUNCTIONS["pct_change"]
    monkeypatch.setitem(C.FUNCTIONS, "pct_change", lambda i, p: real(i, p) * 1.0001)
    ch = check_document(load("valid/bundle_valid.json"))
    bad = {f.path for f in ch.findings if f.code == "E_CALC_MISMATCH"}
    assert {"calc_price_change_a", "calc_cost_change_a"} <= bad


def test_planted_error_in_hypergeometry_is_detected(monkeypatch):
    real = C.hyper_cdf_le
    monkeypatch.setattr(C, "hyper_cdf_le", lambda N0, M, n, k: real(N0, M, n, k) * (1 + C.Fraction(1, 10 ** 6)))
    ch = check_document(load("valid/bundle_valid.json"))
    assert "calc_support_pvalue" in {f.path for f in ch.findings if f.code == "E_CALC_MISMATCH"}


def test_r3_verdict_forbidden_without_stop():
    d = load("valid/bundle_valid.json")
    _rec(d, "msr_firm_margin")["availability"] = "available_public"
    d["journal"] = [e for e in d["journal"] if e["action"] != "stopped"]
    rehash_records(d)
    rechain_journal(d)
    assert codes(d) == {"E_VERDICT_RULE"}


def test_r4_named_measurements_must_match():
    d = load("valid/bundle_budget_exhausted.json")
    _rec(d, "vrd_cost_only")["what_would_suffice"]["measurement_ids"] = ["msr_sales_volume"]
    rehash_records(d)
    assert "E_VERDICT_RULE" in codes(d)


def test_r6_mwi_must_match():
    d = load("valid/bundle_valid.json")
    _rec(d, "vrd_cost_only")["measurements_that_would_identify"] = []
    rehash_records(d)
    assert "E_VERDICT_RULE" in codes(d)


def test_r2_answer_must_match():
    d = load("valid/bundle_with_revision.json")
    _rec(d, "vrd_cost_only_v2")["answer"] = "cost_sufficient"
    rehash_records(d)
    assert "E_VERDICT_RULE" in codes(d)


def test_budget_unit_sign_measurement_is_error():
    """README 0.2.1, Q12: стоимость знакового измерения — в единице бюджета."""
    d = load("valid/bundle_valid.json")
    _rec(d, "msr_wholesale_cost")["cost"]["unit"] = "записей"
    rehash_records(d)
    assert "E_BUDGET" in codes(d)


def test_budget_unit_count_measurement_allowed():
    d = load("valid/bundle_valid.json")
    assert _rec(d, "msr_audit_extension")["cost"]["unit"] != d["case"]["budget"]["unit"]
    assert codes(d) == set()


def test_two_implications_one_variable():
    d = load("valid/bundle_valid.json")
    h = _rec(d, "hyp_cost")
    h["implications"].append(dict(h["implications"][0]))
    rehash_records(d)
    assert "E_HYP_STATE" in codes(d)


def test_status_availability_unavailable_must_match():
    d = load("valid/bundle_valid.json")
    _rec(d, "msr_firm_margin")["status"] = "unavailable"
    rehash_records(d)
    assert "E_MSR_STATE" in codes(d)


def test_stopped_must_be_last():
    d = load("valid/bundle_valid.json")
    j = d["journal"]
    j[-1], j[-2] = j[-2], j[-1]
    j[-1]["at"] = j[-2]["at"]
    for n, e in enumerate(j):
        e["seq"] = n + 1
    rechain_journal(d)
    assert "E_STOP" in codes(d)


def test_retrieved_before_available():
    d = load("valid/bundle_valid.json")
    _rec(d, "obs_price_a_oct")["retrieved_at"] = "2026-11-09T00:00:00Z"
    rehash_records(d)
    assert codes(d) == {"E_AVAIL"}


def test_stale_live_verdict_flagged():
    """README 0.2.1, Q14: действующий вердикт сверяется с итоговым состоянием."""
    d = load("valid/bundle_with_revision.json")
    d["records"] = [r for r in d["records"] if r["id"] != "vrd_cost_only_v2"]
    d["journal"] = [e for e in d["journal"] if e["action"] not in ("verdict_revised", "stopped")]
    for n, e in enumerate(d["journal"]):
        e["seq"] = n + 1
    rehash_records(d)
    rechain_journal(d)
    msgs = [f.line() for f in check_document(d).findings]
    assert any("итоговому состоянию" in m for m in msgs), msgs


def test_hash_tamper_detected_and_chain():
    d = load("valid/bundle_valid.json")
    _rec(d, "obs_price_a_sep")["value"] = 20001
    assert "E_HASH" in codes(d)
    d = load("valid/bundle_valid.json")
    d["journal"][4]["reason"] = "x"
    assert codes(d) == {"E_JOURNAL_CHAIN"}


def test_s1_violated_precondition_blocks_support():
    d = load("valid/bundle_blindspot_supported.json")
    _rec(d, "vrd_detector_fnr")["error_control"]["preconditions"][2]["status"] = "not_checked"
    rehash_records(d)
    assert "E_VERDICT_RULE" in codes(d)


def test_s1_tau_must_match_claim():
    d = load("valid/bundle_blindspot_supported.json")
    _rec(d, "clm_detector_fnr")["formal"]["value"] = 0.1
    rehash_records(d)
    rechain_journal(d)
    assert "E_CALC_MISMATCH" in codes(d)


def test_pit_verdict_status_needs_future_data():
    d = load("valid/bundle_with_revision.json")
    v2 = _rec(d, "vrd_cost_only_v2")
    v2["issued_at"] = "2026-11-14T09:30:00Z"  # исход маржи рассчитан в 10:00
    rehash_records(d)
    assert "E_PIT" in codes(d)


def test_handoff_missing_ref_is_error():
    d = load("streams/w3.out.base.json")
    d["records"] = [r for r in d["records"] if r["id"] != "obs_price_a_oct"]
    assert "E_REF" in codes(d)


def test_bad_date_is_schema_error():
    d = load("valid/bundle_valid.json")
    _rec(d, "obs_price_a_sep")["observed_period"]["end"] = "2026-09-31"
    rehash_records(d)
    assert codes(d) == {"E_SCHEMA"}


def test_no_implication_equals_full_outcome_set():
    """Гипотеза без следствия для переменной допускает все исходы: пара с явным полным множеством неразделима."""
    d = load("valid/bundle_valid.json")
    h = _rec(d, "hyp_cost_and_conduct")
    h["implications"] = [i for i in h["implications"] if i["variable"] != "firm_unit_margin_share"]
    rehash_records(d)
    ch = check_document(d)
    m = ch.msrs["msr_firm_margin"]
    assert ch.separability(ch.hyps["hyp_cost"], ch.hyps["hyp_cost_and_conduct"], m) == "outcome_dependent"
    h2 = _rec(d, "hyp_cost")
    h2["implications"][2]["predicted"] = ["up", "flat", "down"]
    rehash_records(d)
    ch = check_document(d)
    assert ch.separability(ch.hyps["hyp_cost"], ch.hyps["hyp_cost_and_conduct"], ch.msrs["msr_firm_margin"]) == "no"
