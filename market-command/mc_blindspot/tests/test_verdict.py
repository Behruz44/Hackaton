"""Тесты вердикта BLINDSPOT: расчёты, предпосылки, правило S1, несколько утверждений, командный интерфейс."""
from __future__ import annotations

import json
from copy import deepcopy
from itertools import product

import pytest

from mc_contracts import VALIDATOR_VERSION, calc
from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate

from fractions import Fraction
from math import comb

from mc_blindspot import protocol, run
from mc_blindspot.synthetic import make_input, next_run_input
from mc_blindspot.verdict import (DEFINITE, FAMILY_COUNTED, NEW_SAMPLE, PROTOCOL_CHECK, FamilyRuleError, InputError,
                                  build_output, evaluate, s2_problems, stat_status, verdicts)

from .helpers import REF, ROOT, load, p_refute, p_support, verified_check

AS_OF, ISSUED_AT = "2026-11-13T10:00:00Z", "2026-11-13T11:00:00Z"
LATER = {"as_of": "2026-11-16T10:00:00Z", "issued_at": "2026-11-16T11:00:00Z"}
NAMES = protocol.PRECONDITIONS
ALL_NAMES = [*NAMES, "reference_procedure_error_free", FAMILY_COUNTED]
FIRST_REF, PRIOR_REF = "evidence/w5/protocol_check_first_run.json", "handoffs/w5/first_run.json"
# Правило S2 появилось в валидаторе 0.3.0; собственная проверка BLINDSPOT от версии валидатора не зависит.
VALIDATOR_KNOWS_S2 = tuple(int(part) for part in VALIDATOR_VERSION.split(".")) >= (0, 3, 0)
INSUFFICIENT = "fixtures/streams/w5.in.insufficient.json"
SUPPORTED = "fixtures/streams/w5.in.supported.json"


def by_id(doc):
    return {r["id"]: r for r in doc["records"]}


def pre(verdict):
    return {p["name"]: p for p in verdict["error_control"]["preconditions"]}


def with_statuses(check, statuses):
    """Копия файла проверки с заданными статусами предпосылок и пересчитанным content_hash."""
    doc = deepcopy(check)
    for p, status in zip(doc["preconditions"], statuses):
        p["status"] = status
        p["reasons"] = [] if status == "verified" else ["подложено тестом"]
    doc["all_verified"] = all(s == "verified" for s in statuses)
    doc["content_hash"] = content_hash(doc)
    return doc


def build(source, check=None, **kw):
    doc = load(source) if isinstance(source, str) else source
    return build_output(doc, protocol_check=check, protocol_check_ref=REF if check is not None else None, **kw)


# ---------- входы для разработки ----------

def test_single_planned_check_gives_insufficient_evidence_and_required_n_1033():
    """Одна заранее запланированная проверка (family_size = 1): объём 1033, а повторной проверки семейство не допускает."""
    doc = build(INSUFFICIENT, verified_check(9500, 300, 0), as_of=AS_OF, issued_at=ISSUED_AT)
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "insufficient_evidence" and v["error_control"]["family_size"] == 1
    wws = v["what_would_suffice"]
    assert wws["required_n"] == 1033 and wws["required_n_calculation_id"] == "calc_required_n"
    assert by_id(doc)["calc_required_n"]["output"]["value"] == 1033
    assert wws["measurement_ids"] == [NEW_SAMPLE] and by_id(doc)[NEW_SAMPLE]["cost"]["amount"] == 1033
    assert "семейство исчерпано" in wws["description"] and "решения владельца" in wws["description"]
    assert {p["status"] for name, p in pre(v).items() if name in NAMES} == {"verified"}
    assert v["axes"]["statistical_sufficiency"]["result"] == "fail"
    assert by_id(doc)["clm_detector_fnr"]["epistemic_status"] == "unverified"


def test_supported_input_gives_supported_within_limits_with_verified_protocol():
    doc = build(SUPPORTED, verified_check(9500, 1033, 0), as_of=AS_OF, issued_at=ISSUED_AT)
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "supported_within_limits"
    assert v["what_would_suffice"] is None and v["limits"]
    assert v["error_control"]["prespecified"] is True and v["error_control"]["alpha"] == 0.05
    assert all(pre(v)[name] == {"name": name, "status": "verified", "evidence_ref": REF} for name in NAMES)
    assert by_id(doc)["calc_support_pvalue"]["output"]["value"] <= 0.05
    assert by_id(doc)["clm_detector_fnr"]["epistemic_status"] == "computed"
    assert not any(r["type"] == "measurement" for r in doc["records"])


@pytest.mark.parametrize("source, n", [(INSUFFICIENT, 300), (SUPPORTED, 1033)])
def test_statuses_and_calculations_match_reference_fixtures(source, n):
    expected = load("fixtures/streams/expected.json")[source.rsplit("/", 1)[1]]
    reference = by_id(load("fixtures/streams/" + expected["reference_output"]))
    doc = build(source, verified_check(9500, n, 0), as_of=AS_OF, issued_at=ISSUED_AT)
    mine = by_id(doc)
    assert mine["vrd_detector_fnr"]["status"] == expected["status"]
    assert mine["vrd_detector_fnr"]["subject"]["id"] == expected["claim"]
    for rid in ("calc_m_star", "calc_m_upper", "calc_support_pvalue", "calc_refute_pvalue", "calc_required_n",
                "ev_audit", "obs_audit_frame_n0", "obs_audit_sample_n"):
        assert mine[rid] == reference[rid], rid
    # Запись утверждения отличается от образца только ссылками: расчёт утверждения — порог числа пропусков,
    # один на все прогоны; доказательства конкретной выборки привязаны к вердикту, а не к утверждению.
    changed = {key for key in reference["clm_detector_fnr"] if mine["clm_detector_fnr"][key] != reference["clm_detector_fnr"][key]}
    assert changed == {"calculation_id", "evidence_ids", "content_hash"}
    assert mine["clm_detector_fnr"]["calculation_id"] == "calc_m_star" and mine["clm_detector_fnr"]["evidence_ids"] == []


# ---------- предпосылки ----------

@pytest.mark.parametrize("source", [INSUFFICIENT, SUPPORTED])
def test_without_protocol_check_preconditions_are_not_checked_and_verdict_is_not_definite(source):
    doc = build(source)
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "insufficient_evidence"
    assert all(pre(v)[name] == {"name": name, "status": "not_checked", "evidence_ref": None} for name in NAMES)
    assert v["error_control"]["prespecified"] is False
    assert v["axes"]["statistical_sufficiency"]["result"] == "not_assessed"
    assert PROTOCOL_CHECK in v["what_would_suffice"]["measurement_ids"]
    assert "verify_protocol" in v["what_would_suffice"]["description"]
    assert by_id(doc)["clm_detector_fnr"]["epistemic_status"] == "unverified"


def test_without_protocol_check_required_n_is_named_only_when_sample_is_too_small():
    small, enough = verdicts(build(INSUFFICIENT))[0], verdicts(build(SUPPORTED))[0]
    assert small["what_would_suffice"]["required_n"] == 1033
    assert small["what_would_suffice"]["measurement_ids"] == [PROTOCOL_CHECK, NEW_SAMPLE]
    assert enough["what_would_suffice"]["required_n"] is None
    assert enough["what_would_suffice"]["measurement_ids"] == [PROTOCOL_CHECK]


@pytest.mark.parametrize("check_statuses", [None, ("verified",) * 3, ("violated", "verified", "verified"),
                                            ("verified", "violated", "violated")])
def test_reference_procedure_is_always_declared_and_named_in_assumptions(check_statuses):
    check = None if check_statuses is None else with_statuses(verified_check(9500, 1033, 0), check_statuses)
    (v,) = verdicts(build(SUPPORTED, check))
    assert pre(v)["reference_procedure_error_free"] == {
        "name": "reference_procedure_error_free", "status": "declared", "evidence_ref": None}
    assert any("reference_procedure_error_free" in text and "заявлено" in text for text in v["assumptions"])
    assert [p["name"] for p in v["error_control"]["preconditions"]] == ALL_NAMES
    assert pre(v)[FAMILY_COUNTED] == {"name": FAMILY_COUNTED, "status": "declared", "evidence_ref": None}
    assert any(FAMILY_COUNTED in text and "заявлено" in text for text in v["assumptions"])


@pytest.mark.parametrize("k, would_be", [(0, "supported_within_limits"), (8, "refuted")])
@pytest.mark.parametrize("check_statuses", list(product(("verified", "violated"), repeat=3)))
def test_definite_verdict_only_when_all_protocol_preconditions_are_verified(check_statuses, k, would_be):
    check = with_statuses(verified_check(9500, 1033, k), check_statuses)
    doc = build(make_input(9500, 100, 1033, k), check)
    assert validate(doc) == []
    (v,) = verdicts(doc)
    if all(s == "verified" for s in check_statuses):
        assert v["status"] == would_be
    else:
        assert v["status"] == "insufficient_evidence"
        assert [pre(v)[name]["status"] for name in NAMES] == list(check_statuses)
        wws = v["what_would_suffice"]
        assert wws["measurement_ids"] == [NEW_SAMPLE] and "новая выборка" in wws["description"].lower()
        assert REF in wws["description"]
        assert v["axes"]["statistical_sufficiency"]["result"] == "fail"
        assert by_id(doc)["clm_detector_fnr"]["epistemic_status"] == "unverified"


def test_prespecified_follows_the_volume_precondition():
    base = verified_check(9500, 1033, 0)
    assert verdicts(build(SUPPORTED, with_statuses(base, ("violated", "verified", "verified"))))[0]["error_control"]["prespecified"] is True
    assert verdicts(build(SUPPORTED, with_statuses(base, ("verified", "verified", "violated"))))[0]["error_control"]["prespecified"] is False


@pytest.mark.parametrize("counts", [(9500, 300, 0), (9500, 1033, 1), (9499, 1033, 0)])
def test_protocol_check_for_other_counts_withdraws_the_guarantee(counts):
    doc = build(SUPPORTED, verified_check(*counts))
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "insufficient_evidence"
    assert pre(v)["sample_matches_committed_draw"]["status"] == "violated"
    assert "не совпадают с проверенным протоколом" in v["what_would_suffice"]["description"]


def test_tampered_or_foreign_protocol_check_is_rejected():
    check = verified_check(9500, 1033, 0)
    forged = deepcopy(check)
    forged["counts"]["k"] = 5
    with pytest.raises(InputError):
        build(SUPPORTED, forged)
    with pytest.raises(InputError):
        build(SUPPORTED, {"kind": "something_else"})
    broken = deepcopy(check)
    broken["preconditions"][0]["status"] = "declared"
    broken["content_hash"] = content_hash(broken)
    with pytest.raises(InputError):
        build(SUPPORTED, broken)
    with pytest.raises(InputError):
        build_output(load(SUPPORTED), protocol_check=check, protocol_check_ref=None)


# ---------- правило S1 и расчёты ----------

def test_status_rule_boundaries():
    assert stat_status(0.05, 1.0, 0.05, 1) == "supported_within_limits"       # равенство уровню допускается
    assert stat_status(0.0500001, 0.05, 0.05, 1) == "refuted"
    assert stat_status(0.0500001, 0.0500001, 0.05, 1) == "insufficient_evidence"
    assert stat_status(0.03, 0.03, 0.05, 2) == "insufficient_evidence"          # уровень 0,025 на утверждение
    assert stat_status(0.025, 0.5, 0.05, 2) == "supported_within_limits"
    assert stat_status(0.01, 0.01, 0.05, 1) == "supported_within_limits"        # поддержка проверяется первой


def test_all_numbers_come_from_the_registry_and_recompute():
    doc = build(SUPPORTED, verified_check(9500, 1033, 0))
    pool = by_id(doc)
    for r in doc["records"]:
        if r["type"] != "calculation":
            continue
        assert calc.known(r["function"]["name"], r["function"]["version"])
        values = [pool[i]["value"] if pool[i]["type"] == "observation" else pool[i]["output"]["value"] for i in r["inputs"]]
        assert calc.close(r["output"]["value"], calc.compute(r["function"]["name"], calc.VERSION, values, r["params"]))
    values = evaluate(9500, 100, 1033, 0, 0.2, 0.05, 1)
    assert (values["m_star"], values["m_upper"], values["required_n"]) == (25, 25, 1033)
    assert values["stat_status"] == "supported_within_limits"


def test_refuted_when_too_many_misses_in_sample():
    doc = build(make_input(9500, 100, 1033, 8), verified_check(9500, 1033, 8))
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "refuted" and v["what_would_suffice"] is None
    assert by_id(doc)["calc_refute_pvalue"]["output"]["value"] <= 0.05 < by_id(doc)["calc_support_pvalue"]["output"]["value"]
    assert by_id(doc)["clm_detector_fnr"]["epistemic_status"] == "unverified"
    assert v["axes"]["statistical_sufficiency"]["result"] == "pass"


def test_three_quantities_are_separate_records_with_separate_units():
    doc = build(SUPPORTED, verified_check(9500, 1033, 0))
    pool = by_id(doc)
    assert pool["calc_m_star"]["output"]["unit"] == pool["calc_m_upper"]["output"]["unit"] == "записей"
    share = pool["calc_unflagged_share_upper"]
    assert share["function"]["name"] == "ratio" and share["inputs"] == ["calc_m_upper", "obs_audit_frame_n0"]
    assert share["output"] == {"value": calc.compute("ratio", calc.VERSION, [25, 9500], {}),
                               "unit": "доля неотобранного сегмента"}
    claim_unit = pool["clm_detector_fnr"]["formal"]["unit"]
    # Числа с единицей утверждения (доля пропусков детектора) BLINDSPOT не выдаёт: в реестре нет такой функции.
    assert all(r["output"]["unit"] != claim_unit for r in doc["records"] if r["type"] == "calculation")
    (v,) = verdicts(doc)
    assert any("доля пропусков детектора — другие величины" in text for text in v["limits"])


# ---------- несколько утверждений ----------

def test_two_claims_use_bonferroni_and_family_size_two():
    doc = build(make_input(9500, 100, 1033, 0, taus=(0.2, 0.3)), verified_check(9500, 1033, 0, family_size=2))
    assert validate(doc) == []
    first, second = verdicts(doc)
    pool = by_id(doc)
    assert first["error_control"]["family_size"] == second["error_control"]["family_size"] == 2
    assert first["error_control"]["alpha"] == 0.05
    # Порог 0,2: p поддержки 0,0499 проходит уровень 0,05, но не уровень 0,05 / 2.
    assert 0.025 < pool["calc_support_pvalue_c1"]["output"]["value"] <= 0.05
    assert first["status"] == "insufficient_evidence"
    assert pool["calc_support_pvalue_c2"]["output"]["value"] <= 0.025
    assert second["status"] == "supported_within_limits"
    for name in ("m_upper", "required_n"):
        assert pool[f"calc_{name}_c1"]["params"]["alpha"] == 0.025 == pool[f"calc_{name}_c2"]["params"]["alpha"]
    assert first["what_would_suffice"]["required_n"] == pool["calc_required_n_c1"]["output"]["value"] > 1033
    assert first["what_would_suffice"]["measurement_ids"] == ["msr_audit_new_sample_c1"]
    assert any("Бонферрони" in text for text in first["limits"])
    assert len({r["id"] for r in doc["records"]}) == len(doc["records"])
    assert pool["clm_detector_fnr_1"]["calculation_id"] == "calc_m_star_c1"
    assert pool["clm_detector_fnr_2"]["epistemic_status"] == "computed"


def test_same_claim_alone_is_supported_so_the_correction_matters():
    alone = build(make_input(9500, 100, 1033, 0, taus=(0.2,)), verified_check(9500, 1033, 0))
    assert verdicts(alone)[0]["status"] == "supported_within_limits"
    assert verdicts(alone)[0]["error_control"]["family_size"] == 1


def test_family_size_is_never_smaller_than_the_number_of_claims_or_the_design():
    two = make_input(9500, 100, 1033, 0, taus=(0.2, 0.3))
    assert {v["error_control"]["family_size"] for v in verdicts(build(two, verified_check(9500, 1033, 0)))} == {2}
    assert {v["error_control"]["family_size"] for v in verdicts(build(two))} == {2}
    one = make_input(9500, 100, 1033, 0)
    assert verdicts(build(one, verified_check(9500, 1033, 0, family_size=3)))[0]["error_control"]["family_size"] == 3
    widened = verdicts(build(one, verified_check(9500, 1033, 0), family_size=2))[0]
    assert widened["error_control"]["family_size"] == 2 and widened["status"] == "insufficient_evidence"


# ---------- область применения ----------

def test_alpha_different_from_the_prespecified_one_is_rejected():
    with pytest.raises(InputError):
        build(SUPPORTED, verified_check(9500, 1033, 0), alpha=0.1)
    assert verdicts(build(SUPPORTED, verified_check(9500, 1033, 0), alpha=0.05))[0]["status"] == "supported_within_limits"
    assert verdicts(build(SUPPORTED, alpha=0.1))[0]["error_control"]["alpha"] == 0.1


def reseal(doc):
    for r in doc["records"]:
        r["content_hash"] = content_hash(r)
    return doc


def mutated(change, source=None):
    doc = deepcopy(source or make_input(9500, 100, 1033, 0))
    change(by_id(doc), doc)
    return reseal(doc)


@pytest.mark.parametrize("change", [
    lambda r, d: r["obs_audit_positive_k"].__setitem__("value", 2000),                 # k > n
    lambda r, d: r["obs_audit_sample_n"].__setitem__("value", 9501),                   # n > N0
    lambda r, d: r["obs_audit_sample_n"].__setitem__("value", 300.5),
    lambda r, d: r["obs_flagged_positive_t1"].__setitem__("value", 0),
    lambda r, d: r["obs_audit_frame_n0"].__setitem__("synthetic", False),
    lambda r, d: r["obs_audit_frame_n0"].__setitem__("epistemic_status", "unverified"),
    lambda r, d: r["obs_audit_frame_n0"]["entity"].__setitem__("region", "region_b"),
    lambda r, d: d["records"].remove(r["obs_flagged_positive_t1"]),
    lambda r, d: d["records"].remove(r["clm_detector_fnr"]),
    lambda r, d: r["clm_detector_fnr"]["formal"].__setitem__("operator", "ge"),
    lambda r, d: r["clm_detector_fnr"]["formal"].__setitem__("metric", "precision"),
    lambda r, d: r["clm_detector_fnr"]["formal"].__setitem__("tolerance", 0.01),
    lambda r, d: r["clm_detector_fnr"]["formal"].__setitem__("value", 1.0),
    lambda r, d: r["clm_detector_fnr"]["stated_by"].__setitem__("kind", "system"),
    lambda r, d: r["obs_audit_frame_n0"].__setitem__("value", 20),                     # m* >= N0, n > N0
])
def test_inputs_outside_the_scope_are_rejected_without_a_verdict(change):
    with pytest.raises(InputError):
        build(mutated(change))


def test_threshold_not_below_population_is_outside_the_scope():
    with pytest.raises(InputError):          # m* = 25 >= N0 = 20: утверждение выполняется при любом M
        build(make_input(20, 100, 10, 0))


def test_input_that_fails_the_contract_validator_is_rejected():
    doc = make_input(9500, 100, 1033, 0)
    doc["records"][0]["value"] = 9000          # content_hash больше не соответствует содержимому
    with pytest.raises(InputError):
        build(doc)
    with pytest.raises(InputError):
        build({"schema_version": "0.2.0", "records": []})


def test_time_order_is_enforced():
    with pytest.raises(InputError):
        build(SUPPORTED, as_of="2026-11-13T08:00:00Z")
    with pytest.raises(InputError):
        build(SUPPORTED, as_of=AS_OF, issued_at="2026-11-13T09:30:00Z")
    with pytest.raises(InputError):
        build(SUPPORTED, as_of="13.11.2026")
    doc = build(SUPPORTED)
    assert {r["as_of"] for r in doc["records"] if r["type"] == "calculation"} == {"2026-11-13T09:00:00Z"}


# ---------- командный интерфейс ----------

def test_cli_writes_validated_output_and_is_reproducible(tmp_path, capsys):
    check_path = tmp_path / "protocol_check_unit_case.json"
    protocol.write_json(check_path, verified_check(9500, 1033, 0))
    out = tmp_path / "out.json"
    args = [str(ROOT / SUPPORTED), str(out), "--protocol-check", str(check_path), "--as-of", AS_OF,
            "--issued-at", ISSUED_AT]
    assert run.main(args) == 0
    first = out.read_bytes()
    doc = json.loads(first)
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "supported_within_limits"
    assert pre(v)["frame_committed_before_seed"]["evidence_ref"] == "protocol_check_unit_case.json"
    assert str(tmp_path) not in first.decode("utf-8")
    assert run.main(args) == 0 and out.read_bytes() == first
    assert "supported_within_limits" in capsys.readouterr().out


def test_cli_reproduces_the_protocol_check_from_protocol_files(tmp_path, capsys):
    from mc_blindspot import verify_protocol
    from mc_blindspot.synthetic import det_hex, honest_protocol, make_ids
    ids, seed = make_ids(9500), det_hex("test_verdict", "cli")
    folder = tmp_path / "protocol"
    names = ("frame.json", "log.json", "results.json")
    for name, doc in zip(names, honest_protocol("cli_case", ids, seed, 1033)):
        protocol.write_json(folder / name, doc)
    files = [str(folder / name) for name in names]
    root = ["--root", str(tmp_path)]
    assert verify_protocol.main(["--frame", files[0], "--log", files[1], "--results", files[2], *root]) == 0
    check_path = tmp_path / "evidence" / "w5" / "protocol_check_cli_case.json"
    out = tmp_path / "out.json"
    args = [str(ROOT / SUPPORTED), str(out), "--protocol-check", str(check_path), *root]
    assert run.main(args) == 0
    (v,) = verdicts(json.loads(out.read_text(encoding="utf-8")))
    assert v["status"] == "supported_within_limits"
    assert pre(v)["fixed_n_no_interim_looks"]["evidence_ref"] == "evidence/w5/protocol_check_cli_case.json"
    assert not any("не воспроизводился" in text for text in v["limits"])

    # Проверка, сделанная до правки файлов протокола, больше не принимается.
    out.unlink()
    results = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    results["records"][0]["id"] = protocol.draw_order(ids, seed)[2000]
    protocol.write_json(folder / "results.json", results)
    assert run.main(args) == 2 and not out.exists()
    assert "не воспроизводится" in capsys.readouterr().err

    # Файлов протокола нет: проверка принимается по content_hash, и это названо в ограничениях.
    (folder / "results.json").unlink()
    assert run.main(args) == 0
    (v,) = verdicts(json.loads(out.read_text(encoding="utf-8")))
    assert any("не воспроизводился" in text for text in v["limits"])


def test_cli_without_protocol_check_never_gives_a_definite_verdict(tmp_path):
    out = tmp_path / "out.json"
    assert run.main([str(ROOT / SUPPORTED), str(out)]) == 0
    assert verdicts(json.loads(out.read_text(encoding="utf-8")))[0]["status"] not in DEFINITE


def test_cli_returns_two_and_writes_nothing_on_bad_input(tmp_path, capsys):
    out = tmp_path / "out.json"
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    assert run.main([str(bad), str(out)]) == 2
    assert run.main([str(tmp_path / "missing.json"), str(out)]) == 2
    protocol.write_json(bad, mutated(lambda r, d: r["obs_audit_positive_k"].__setitem__("value", 2000)))
    assert run.main([str(bad), str(out)]) == 2
    check_path = tmp_path / "check.json"
    protocol.write_json(check_path, verified_check(9500, 1033, 0))
    assert run.main([str(ROOT / SUPPORTED), str(out), "--protocol-check", str(check_path), "--alpha", "0.1"]) == 2
    assert not out.exists()
    assert "ошибка входа" in capsys.readouterr().err


# ---------- семейство из двух прогонов: повторная проверка после отказа ----------

def first_run(family_size=2, n=300, k=0):
    check = verified_check(9500, n, k, family_size=family_size, protocol_id="first_run")
    return build_output(load(INSUFFICIENT) if (n, k) == (300, 0) else make_input(9500, 100, n, k),
                        protocol_check=check, protocol_check_ref=FIRST_REF, as_of=AS_OF, issued_at=ISSUED_AT)


def repeat_run(first, n=1255, k=0, family_size=2, source=None, **kw):
    check = verified_check(9500, n, k, family_size=family_size, protocol_id="repeat_run")
    return build_output(source or next_run_input(load(INSUFFICIENT), n, k), protocol_check=check,
                        protocol_check_ref=REF, prior=first, prior_ref=PRIOR_REF, **{**LATER, **kw})


def test_minimal_sample_for_half_alpha_is_1255_by_independent_arithmetic():
    """Ожидаемые значения получены рациональной арифметикой, без реестра: P(K = 0 | M = 26) = C(9474, n) / C(9500, n)."""
    def p_zero(n):
        return Fraction(comb(9500 - 26, n), comb(9500, n))

    level = Fraction(1, 40)                       # alpha / 2 при alpha = 1/20
    smallest = next(n for n in range(1, 9500) if p_zero(n) <= level)
    assert smallest == 1255 and p_zero(1254) > level
    assert next(n for n in range(1, 9500) if p_zero(n) <= Fraction(1, 20)) == 1033
    values = evaluate(9500, 100, 1255, 0, 0.2, 0.05, 2)
    assert values["required_n"] == smallest
    assert values["support_pvalue"] == pytest.approx(float(p_zero(1255)), rel=1e-12)
    assert values["support_pvalue"] <= 0.025 < float(p_zero(1254))
    assert values["stat_status"] == "supported_within_limits"
    assert evaluate(9500, 100, 1254, 0, 0.2, 0.05, 2)["stat_status"] == "insufficient_evidence"
    assert evaluate(9500, 100, 1033, 0, 0.2, 0.05, 2)["stat_status"] == "insufficient_evidence"


@pytest.mark.parametrize("n, k", [(300, 0), (300, 3), (300, 4), (1255, 0), (1255, 1), (1255, 7), (1255, 8), (1033, 0)])
def test_p_values_and_status_agree_with_independent_arithmetic(n, k):
    values = evaluate(9500, 100, n, k, 0.2, 0.05, 2)
    support, refute = p_support(9500, n, k, 25), p_refute(9500, n, k, 25)
    assert values["support_pvalue"] == pytest.approx(float(support), rel=1e-12)
    assert values["refute_pvalue"] == pytest.approx(float(refute), rel=1e-12, abs=1e-300)
    expected = ("supported_within_limits" if support <= Fraction(1, 40)
                else "refuted" if refute <= Fraction(1, 40) else "insufficient_evidence")
    assert values["stat_status"] == expected


def test_first_run_of_family_of_two_names_a_new_sample_of_1255():
    doc = first_run()
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "insufficient_evidence" and v["supersedes"] is None
    assert v["error_control"]["family_size"] == 2 and v["error_control"]["alpha"] == 0.05
    wws = v["what_would_suffice"]
    assert wws["required_n"] == 1255 == by_id(doc)["calc_required_n"]["output"]["value"]
    assert by_id(doc)["calc_required_n"]["params"] == {"alpha": 0.025, "k": 0}
    assert by_id(doc)[NEW_SAMPLE]["cost"]["amount"] == 1255
    text = wws["description"]
    assert "новая выборка по новому протоколу" in text and "family_size = 2" in text and "1255" in text
    assert "Дополнять уже просмотренную выборку нельзя" in text
    assert "прогон 1 семейства, family_size = 2" in v["error_control"]["stopping_rule"]
    assert pre(v)[FAMILY_COUNTED]["status"] == "declared"


def test_repeat_run_after_refusal_is_supported_at_half_alpha_and_replaces_the_first_verdict():
    first = first_run()
    doc = repeat_run(first)
    assert validate(doc) == []
    (v,) = verdicts(doc)                                  # действующий вердикт один
    assert (v["id"], v["supersedes"], v["status"]) == ("vrd_detector_fnr_r2", "vrd_detector_fnr", "supported_within_limits")
    assert v["error_control"]["family_size"] == 2 and v["error_control"]["prespecified"] is True
    assert [p["name"] for p in v["error_control"]["preconditions"]] == ALL_NAMES
    assert pre(v)[FAMILY_COUNTED] == {"name": FAMILY_COUNTED, "status": "verified", "evidence_ref": FIRST_REF}
    assert all(pre(v)[name]["evidence_ref"] == REF for name in NAMES)
    pool = by_id(doc)
    assert pool["calc_support_pvalue_r2"]["output"]["value"] == pytest.approx(float(p_support(9500, 1255, 0, 25)), rel=1e-12)
    assert pool["calc_support_pvalue_r2"]["output"]["value"] <= 0.025
    assert v["calculation_ids"] == ["calc_m_star", "calc_m_upper_r2", "calc_support_pvalue_r2", "calc_refute_pvalue_r2",
                                    "calc_required_n_r2", "calc_unflagged_share_upper_r2"]
    assert v["evidence_ids"] == ["ev_audit_r2"]
    assert pool["ev_audit_r2"]["items"] == ["obs_audit_frame_n0", "obs_flagged_positive_t1",
                                            "obs_audit_sample_n_run2", "obs_audit_positive_k_run2"]
    # Записи первого прогона перенесены без изменений; запись утверждения одна и обновлена.
    for record in first["records"]:
        if record["type"] != "claim":
            assert pool[record["id"]] == record
    assert pool["clm_detector_fnr"]["calculation_id"] == "calc_m_star"
    assert pool["clm_detector_fnr"]["epistemic_status"] == "computed"
    assert sum(1 for r in doc["records"] if r["type"] == "claim") == 1
    assert any("прогон 2 семейства" in text and "vrd_detector_fnr" in text for text in v["limits"])
    assert "прогон 2 семейства, family_size = 2" in v["error_control"]["stopping_rule"]
    assert PRIOR_REF in doc["note"]


def test_repeat_run_with_1033_records_is_not_supported_in_family_of_two():
    """Сценарий находки W7: повторная проверка объёмом 1033 при p поддержки 0,0499 и уровне alpha / 2."""
    doc = repeat_run(first_run(), n=1033)
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "insufficient_evidence" and v["supersedes"] == "vrd_detector_fnr"
    assert 0.025 < by_id(doc)["calc_support_pvalue_r2"]["output"]["value"] <= 0.05
    assert "семейство исчерпано" in v["what_would_suffice"]["description"]
    assert by_id(doc)["clm_detector_fnr"]["epistemic_status"] == "unverified"


@pytest.mark.parametrize("repeat_family", [1, 2])
def test_repeat_run_after_a_first_run_that_spent_the_whole_level_gets_no_verdict(repeat_family):
    """Первый прогон с family_size = 1 израсходовал alpha: по правилу S2 ещё один вердикт недопустим, BLINDSPOT отказывает."""
    first = first_run(family_size=1)
    assert evaluate(9500, 100, 1255, 0, 0.2, 0.05, 2)["stat_status"] == "supported_within_limits"   # сам прогон дал бы поддержку
    with pytest.raises(FamilyRuleError) as refusal:
        repeat_run(first, family_size=repeat_family)
    text = str(refusal.value)
    assert "правило S2" in text and "израсходовали уровень семейства" in text and "вердикт не выдаётся" in text
    assert isinstance(refusal.value, InputError)             # для командной строки это ошибка входа, код 2
    # Первый вердикт заранее говорит, что семейство исчерпано и следующего вердикта не будет.
    assert "нарушил бы правило S2" in verdicts(first)[0]["what_would_suffice"]["description"]


def test_family_size_is_raised_when_the_repeat_design_understates_it():
    doc = repeat_run(first_run(), family_size=1)             # в design_fixed повторного прогона стоит family_size = 1
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["error_control"]["family_size"] == 2 and v["status"] == "supported_within_limits"
    assert by_id(doc)["calc_m_upper_r2"]["params"] == {"alpha": 0.025}
    assert any("больше заявленного" in text for text in v["limits"])
    assert verdicts(repeat_run(first_run(), n=1033, family_size=1))[0]["status"] == "insufficient_evidence"


def test_repeat_check_presented_as_a_first_one_is_only_a_declared_precondition():
    """Известная граница: без --prior прежний прогон не виден; это названо в допущениях и ограничениях."""
    doc = build_output(next_run_input(load(INSUFFICIENT), 1033, 0), protocol_check=verified_check(9500, 1033, 0),
                       protocol_check_ref=REF)
    (v,) = verdicts(doc)
    assert v["status"] == "supported_within_limits" and v["error_control"]["family_size"] == 1
    assert pre(v)[FAMILY_COUNTED]["status"] == "declared"
    assert any("не предъявлены" in text and "гарантия не действует" in text for text in v["limits"])


THIRD = {"as_of": "2026-11-18T10:00:00Z", "issued_at": "2026-11-18T11:00:00Z"}
THIRD_REF, SECOND_OUT = "evidence/w5/protocol_check_third_run.json", "handoffs/w5/repeat_run.json"


def third_run(second, family_size, n=1500, alpha=0.05):
    check = verified_check(9500, n, 0, alpha=alpha, family_size=family_size, protocol_id="third_run")
    return build_output(next_run_input(load(INSUFFICIENT), n, 0, run=3), protocol_check=check,
                        protocol_check_ref=THIRD_REF, prior=second, prior_ref=SECOND_OUT, **THIRD)


def test_third_run_in_a_family_planned_as_three_is_counted():
    second = repeat_run(first_run(family_size=3), n=1033, family_size=3)
    assert verdicts(second)[0]["status"] == "insufficient_evidence"
    third = third_run(second, family_size=3)
    assert validate(third) == [] and s2_problems(third["records"]) == []
    (v,) = verdicts(third)
    assert (v["id"], v["supersedes"]) == ("vrd_detector_fnr_r3", "vrd_detector_fnr_r2")
    assert v["error_control"]["family_size"] == 3 and pre(v)[FAMILY_COUNTED]["status"] == "verified"
    assert v["status"] == evaluate(9500, 100, 1500, 0, 0.2, 0.05, 3)["stat_status"] == "supported_within_limits"
    assert float(p_support(9500, 1500, 0, 25)) <= 0.05 / 3
    found = [r for r in third["records"] if r["type"] == "verdict"]
    assert [r["id"] for r in found] == ["vrd_detector_fnr", "vrd_detector_fnr_r2", "vrd_detector_fnr_r3"]
    assert sum(Fraction(1, r["error_control"]["family_size"]) for r in found) == 1      # сумма по S2 ровно 1
    assert "нарушил бы правило S2" not in verdicts(first_run(family_size=3))[0]["what_would_suffice"]["description"]


def test_third_run_understating_the_family_is_recounted_when_the_level_allows():
    """Дизайн третьего прогона объявил family_size = 2, а два прежних шли на alpha / 3: семейство пересчитывается до 3."""
    second = repeat_run(first_run(family_size=3), n=1033, family_size=3)
    third = third_run(second, family_size=2)
    (v,) = verdicts(third)
    assert v["error_control"]["family_size"] == 3 and s2_problems(third["records"]) == []
    assert any("больше заявленного" in text for text in v["limits"])


@pytest.mark.parametrize("third_family", [1, 2, 3, 7])
def test_third_run_without_recount_of_the_family_gets_no_verdict(third_family):
    """Два прогона на alpha / 2 израсходовали уровень: третий вердикт нарушил бы S2 при любом своём family_size."""
    second = repeat_run(first_run(), n=1033)
    assert verdicts(second)[0]["status"] == "insufficient_evidence"
    assert "нарушил бы правило S2" in verdicts(second)[0]["what_would_suffice"]["description"]
    with pytest.raises(FamilyRuleError) as refusal:
        third_run(second, family_size=third_family)
    assert "1/2 + 1/2 = 1" in str(refusal.value) and "вердикт не выдаётся" in str(refusal.value)


@pytest.mark.parametrize("other_alpha", [0.1, 0.01, 0.025])
def test_repeat_run_with_another_alpha_gets_no_verdict(other_alpha):
    first = first_run()
    check = verified_check(9500, 1255, 0, alpha=other_alpha, family_size=2, protocol_id="repeat_run")
    with pytest.raises(FamilyRuleError) as refusal:
        build_output(next_run_input(load(INSUFFICIENT), 1255, 0), protocol_check=check, protocol_check_ref=REF,
                     prior=first, prior_ref=PRIOR_REF, **LATER)
    assert "правило S2" in str(refusal.value) and "уровень alpha этого прогона" in str(refusal.value)
    with pytest.raises(FamilyRuleError):                     # то же без файла проверки протокола
        build_output(next_run_input(load(INSUFFICIENT), 1255, 0), alpha=other_alpha, prior=first, prior_ref=PRIOR_REF,
                     **LATER)


# ---------- правило S2: отрицательные примеры на уровне записей ----------

def resealed(doc, verdict_id, **error_control):
    """Копия передачи, в которой у одного вердикта изменены поля error_control и пересчитан content_hash."""
    doc = deepcopy(doc)
    for record in doc["records"]:
        if record["id"] == verdict_id:
            record["error_control"].update(error_control)
            record["content_hash"] = content_hash(record)
    return doc


def s2_negative_examples() -> dict:
    """Передачи, в которых нарушено только правило S2; статус каждого вердикта по-прежнему следует из S1."""
    three = third_run(repeat_run(first_run(family_size=3), n=1033, family_size=3), family_size=3)
    two = repeat_run(first_run())
    return {
        # 1/3 + 1/3 + 1/2 > 1: третий прогон записан с family_size = 2, семейство не пересчитано
        "third_run_without_recount": resealed(three, "vrd_detector_fnr_r3", family_size=2),
        # 1/2 + 1/2 + 1/2 > 1: все три прогона на alpha / 2
        "three_runs_at_half_level": resealed(resealed(resealed(three, "vrd_detector_fnr", family_size=2),
                                                      "vrd_detector_fnr_r2", family_size=2),
                                             "vrd_detector_fnr_r3", family_size=2),
        # повторный прогон записан с другим alpha
        "repeat_run_with_other_alpha": resealed(two, "vrd_detector_fnr_r2", alpha=0.1),
        # первый прогон на полном alpha, повторный на alpha / 2: 1 + 1/2 > 1
        "first_run_at_full_alpha": resealed(two, "vrd_detector_fnr", family_size=1),
    }


S2_EXAMPLES = ["third_run_without_recount", "three_runs_at_half_level", "repeat_run_with_other_alpha",
               "first_run_at_full_alpha"]


def test_delivered_family_shape_satisfies_s2_by_own_check():
    two = repeat_run(first_run())
    assert s2_problems(two["records"]) == [] and s2_problems(first_run()["records"]) == []
    found = [r for r in two["records"] if r["type"] == "verdict"]
    assert {r["error_control"]["alpha"] for r in found} == {0.05}
    assert sum(Fraction(1, r["error_control"]["family_size"]) for r in found) == 1


@pytest.mark.parametrize("name", S2_EXAMPLES)
def test_s2_negative_examples_are_caught_by_own_check(name):
    doc = s2_negative_examples()[name]
    problems = s2_problems(doc["records"])
    assert len(problems) == 1 and problems[0].startswith("clm_detector_fnr: ")
    assert ("разные уровни alpha" in problems[0]) is (name == "repeat_run_with_other_alpha")
    assert ("больше 1" in problems[0]) is (name != "repeat_run_with_other_alpha")


@pytest.mark.parametrize("name", S2_EXAMPLES)
def test_s2_negative_examples_violate_nothing_but_s2(name):
    """До 0.3.0 валидатор правила S2 не знает и такие передачи принимает; с 0.3.0 — E_VERDICT_RULE и только он."""
    issues = validate(s2_negative_examples()[name])
    if VALIDATOR_KNOWS_S2:
        assert issues and {issue.code for issue in issues} == {"E_VERDICT_RULE"}
    else:
        assert issues == []


def s2_broken_priors() -> dict:
    """Прежние выходы, в которых уже нарушено только S2, а последний вердикт — отказ: (передача, номер следующего прогона)."""
    two = repeat_run(first_run(), n=1033)                                    # оба прогона — отказ, family_size = 2
    three = third_run(repeat_run(first_run(family_size=3), n=1033, family_size=3), family_size=3, n=1100)
    assert verdicts(two)[0]["status"] == verdicts(three)[0]["status"] == "insufficient_evidence"
    return {
        "third_run_without_recount": (resealed(three, "vrd_detector_fnr_r3", family_size=2), 4),
        "repeat_run_with_other_alpha": (resealed(two, "vrd_detector_fnr_r2", alpha=0.04), 3),
        "first_run_at_full_alpha": (resealed(two, "vrd_detector_fnr", family_size=1), 3),
    }


@pytest.mark.parametrize("name", ["third_run_without_recount", "repeat_run_with_other_alpha", "first_run_at_full_alpha"])
def test_prior_output_that_already_violates_s2_is_rejected(name):
    """BLINDSPOT не продолжает семейство, в котором правило уже нарушено, и не выдаёт к нему вердикт."""
    broken, run_number = s2_broken_priors()[name]
    assert len(s2_problems(broken["records"])) == 1
    issues = validate(broken)
    assert ({issue.code for issue in issues} == {"E_VERDICT_RULE"}) if VALIDATOR_KNOWS_S2 else (issues == [])
    with pytest.raises(InputError) as refusal:
        build_output(next_run_input(load(INSUFFICIENT), 1600, 0, run=run_number),
                     protocol_check=verified_check(9500, 1600, 0, family_size=4, protocol_id="next_run"),
                     protocol_check_ref=REF, prior=broken, prior_ref=SECOND_OUT,
                     as_of="2026-11-20T10:00:00Z", issued_at="2026-11-20T11:00:00Z")
    text = str(refusal.value)
    assert "прежний прогон" in text and ("правило S2" in text or "E_VERDICT_RULE" in text)
    if not VALIDATOR_KNOWS_S2:
        assert "прежний прогон нарушает правило S2" in text      # сработала собственная проверка


def test_own_s2_check_counts_only_statistical_verdicts_of_the_same_claim():
    two = repeat_run(first_run())
    other = deepcopy(two)
    for record in other["records"]:
        if record["id"] == "vrd_detector_fnr":
            record["error_control"].update(method="none", family_size=1)
    assert s2_problems(other["records"]) == []               # нестатистический вердикт в сумму не входит
    pair = build(make_input(9500, 100, 1033, 0, taus=(0.2, 0.3)), verified_check(9500, 1033, 0, family_size=2))
    assert s2_problems(pair["records"]) == []                # у каждого утверждения своя сумма: по 1/2


def test_repeat_run_is_rejected_for_another_population_a_reused_sample_or_a_definite_prior():
    first = first_run()
    with pytest.raises(InputError):                          # те же наблюдения выборки: это не новая выборка
        build_output(load(INSUFFICIENT), protocol_check=verified_check(9500, 300, 0, family_size=2),
                     protocol_check_ref=REF, prior=first, prior_ref=PRIOR_REF)
    other = next_run_input(make_input(9400, 100, 300, 0), 1255, 0)
    with pytest.raises(InputError):                          # другая совокупность
        build_output(other, protocol_check=verified_check(9400, 1255, 0, family_size=2), protocol_check_ref=REF,
                     prior=first, prior_ref=PRIOR_REF)
    changed = next_run_input(load(INSUFFICIENT), 1255, 0)
    for r in changed["records"]:
        if r["type"] == "claim":
            r["formal"]["value"] = 0.3
            r["content_hash"] = content_hash(r)
    with pytest.raises(InputError):                          # другое утверждение
        repeat_run(first, source=changed)
    supported = repeat_run(first)
    again = next_run_input(load(INSUFFICIENT), 1300, 0, run=3)
    with pytest.raises(InputError):                          # после определённого вердикта повторной проверки нет
        build_output(again, protocol_check=verified_check(9500, 1300, 0, family_size=3), protocol_check_ref=REF,
                     prior=supported, prior_ref=PRIOR_REF, **{"as_of": "2026-11-18T10:00:00Z"})
    with pytest.raises(InputError):                          # прежний прогон без пути
        build_output(next_run_input(load(INSUFFICIENT), 1255, 0), prior=first)
    with pytest.raises(InputError):                          # прежний прогон — не выход BLINDSPOT
        build_output(next_run_input(load(INSUFFICIENT), 1255, 0), prior=load(INSUFFICIENT), prior_ref=PRIOR_REF)
    with pytest.raises(InputError):                          # вердикт повторной проверки раньше первого
        repeat_run(first, source=next_run_input(load(INSUFFICIENT), 1255, 0, available_at="2026-11-13T09:00:00Z"),
                   as_of="2026-11-13T09:30:00Z", issued_at="2026-11-13T10:00:00Z")
    with pytest.raises(InputError):                          # другой уровень alpha
        build_output(next_run_input(load(INSUFFICIENT), 1255, 0), alpha=0.1, prior=first, prior_ref=PRIOR_REF, **LATER)


def test_old_claim_convention_would_break_a_revised_handoff():
    """Почему расчёт утверждения — порог, а не граница по выборке: иначе первый вердикт опирался бы на будущие данные."""
    doc = repeat_run(first_run())
    for r in doc["records"]:
        if r["type"] == "claim":
            r["calculation_id"], r["evidence_ids"] = "calc_m_upper_r2", ["ev_audit_r2"]
            r["content_hash"] = content_hash(r)
    assert {issue.code for issue in validate(doc)} == {"E_PIT"}


def test_claim_status_changes_only_with_support_and_the_change_is_attributed_to_w5():
    supported, = verdicts(repeat_run(first_run()))
    assert any("изменена потоком W5, а не поставщиком" in text and "computed" in text for text in supported["limits"])
    assert any("статус утверждения меняет поток" in text and "прямого правила в контракте нет" in text
               for text in supported["assumptions"])
    for doc in (first_run(), build(make_input(9500, 100, 1033, 8), verified_check(9500, 1033, 8))):
        (v,) = verdicts(doc)
        assert v["status"] in ("insufficient_evidence", "refuted")
        assert by_id(doc)["clm_detector_fnr"]["epistemic_status"] == "unverified"
        assert not any("изменена потоком W5" in text for text in v["limits"])


def test_no_output_recommends_extending_the_viewed_sample():
    docs = [first_run(), first_run(family_size=1), repeat_run(first_run(), n=1033),
            repeat_run(first_run(family_size=3), n=1033, family_size=3),
            build(INSUFFICIENT), build(SUPPORTED, verified_check(9500, 300, 0)),
            build(INSUFFICIENT, with_statuses(verified_check(9500, 300, 0), ("verified", "violated", "verified")))]
    seen = 0
    for doc in docs:
        for record in doc["records"]:
            texts = []
            if record["type"] == "verdict" and record["what_would_suffice"]:
                texts.append(record["what_would_suffice"]["description"])
            if record["type"] == "measurement":
                texts += [record["description"], record["cost"]["basis"]]
                assert record["id"] != "msr_audit_extension"
            for text in texts:
                seen += 1
                assert "733" not in text and "расшир" not in text.lower()
                for sentence in text.split(". "):
                    if "дополн" in sentence.lower():
                        assert "нельзя" in sentence or "Не дополнение" in sentence
    assert seen >= 12


def test_cli_repeat_run_with_prior(tmp_path, capsys):
    from mc_blindspot import verify_protocol
    from mc_blindspot.synthetic import det_hex, honest_protocol, make_ids
    ids, root = make_ids(9500), ["--root", str(tmp_path)]
    inputs = {"first": load(INSUFFICIENT), "repeat": next_run_input(load(INSUFFICIENT), 1255, 0)}
    sizes, days = {"first": 300, "repeat": 1255}, {"first": "2026-11-10", "repeat": "2026-11-14"}
    for name in ("first", "repeat"):
        folder = tmp_path / "evidence" / "w5" / "protocol" / name
        files = []
        docs = honest_protocol(name, ids, det_hex("test_verdict", name), sizes[name], 0.05, 2, frozenset(), days[name])
        for file_name, doc in zip(("frame.json", "log.json", "results.json"), docs):
            protocol.write_json(folder / file_name, doc)
            files.append(str(folder / file_name))
        assert verify_protocol.main(["--frame", files[0], "--log", files[1], "--results", files[2], *root]) == 0
        protocol.write_json(tmp_path / f"{name}.in.json", inputs[name])
    out_first, out_repeat = tmp_path / "handoffs" / "w5" / "first.json", tmp_path / "handoffs" / "w5" / "repeat.json"
    check = lambda name: str(tmp_path / "evidence" / "w5" / f"protocol_check_{name}.json")
    assert run.main([str(tmp_path / "first.in.json"), str(out_first), "--protocol-check", check("first"), *root]) == 0
    args = [str(tmp_path / "repeat.in.json"), str(out_repeat), "--protocol-check", check("repeat"),
            "--prior", str(out_first), *root]
    assert run.main(args) == 0
    doc = json.loads(out_repeat.read_text(encoding="utf-8"))
    assert validate(doc) == []
    (v,) = verdicts(doc)
    assert v["status"] == "supported_within_limits" and v["supersedes"] == "vrd_detector_fnr"
    assert pre(v)[FAMILY_COUNTED]["evidence_ref"] == "evidence/w5/protocol_check_first.json"
    assert "handoffs/w5/first.json" in doc["note"] and str(tmp_path) not in out_repeat.read_text(encoding="utf-8")
    first_bytes = out_repeat.read_bytes()
    assert run.main(args) == 0 and out_repeat.read_bytes() == first_bytes
    out_repeat.unlink()
    assert run.main([*args[:-3], str(tmp_path / "missing.json"), *root]) == 2 and not out_repeat.exists()
    assert "ошибка входа" in capsys.readouterr().err

    # «Повторная проверка» по тому же зерну — это дополнение просмотренной выборки, а не новая выборка.
    def protocol_for(name, seed_of, frame_ids):
        folder = tmp_path / "evidence" / "w5" / "protocol" / name
        docs = honest_protocol(name, frame_ids, det_hex("test_verdict", seed_of), 1255, 0.05, 2, frozenset(), "2026-11-14")
        paths = []
        for file_name, doc in zip(("frame.json", "log.json", "results.json"), docs):
            protocol.write_json(folder / file_name, doc)
            paths.append(str(folder / file_name))
        assert verify_protocol.main(["--frame", paths[0], "--log", paths[1], "--results", paths[2], *root]) == 0

    # Правило S2 через командную строку: другой alpha и третий прогон без пересчёта семейства — код 2, файла нет.
    def protocol_with(name, n, alpha, family_size, day):
        folder = tmp_path / "evidence" / "w5" / "protocol" / name
        docs = honest_protocol(name, ids, det_hex("test_verdict", name), n, alpha, family_size, frozenset(), day)
        paths = []
        for file_name, doc in zip(("frame.json", "log.json", "results.json"), docs):
            protocol.write_json(folder / file_name, doc)
            paths.append(str(folder / file_name))
        assert verify_protocol.main(["--frame", paths[0], "--log", paths[1], "--results", paths[2], *root]) == 0

    protocol_with("other_alpha", 1255, 0.1, 2, "2026-11-14")
    assert run.main([str(tmp_path / "repeat.in.json"), str(out_repeat), "--protocol-check", check("other_alpha"),
                     "--prior", str(out_first), *root]) == 2 and not out_repeat.exists()
    assert "правило S2" in capsys.readouterr().err
    protocol_with("small_repeat", 1033, 0.05, 2, "2026-11-14")          # второй прогон семейства, отказ
    protocol.write_json(tmp_path / "small.in.json", next_run_input(load(INSUFFICIENT), 1033, 0))
    out_small = tmp_path / "handoffs" / "w5" / "small.json"
    assert run.main([str(tmp_path / "small.in.json"), str(out_small), "--protocol-check", check("small_repeat"),
                     "--prior", str(out_first), *root]) == 0
    protocol_with("third", 1500, 0.05, 2, "2026-11-17")                  # третий прогон без пересчёта семейства
    protocol.write_json(tmp_path / "third.in.json", next_run_input(load(INSUFFICIENT), 1500, 0, run=3))
    out_third = tmp_path / "handoffs" / "w5" / "third.json"
    assert run.main([str(tmp_path / "third.in.json"), str(out_third), "--protocol-check", check("third"),
                     "--prior", str(out_small), *root]) == 2 and not out_third.exists()
    err = capsys.readouterr().err
    assert "правило S2" in err and "вердикт не выдаётся" in err

    protocol_for("extended", "first", ids)                  # то же зерно, что у первого прогона: первые 300 записей те же
    extended = [str(tmp_path / "repeat.in.json"), str(out_repeat), "--protocol-check", check("extended"),
                "--prior", str(out_first), *root]
    assert run.main(extended) == 2 and not out_repeat.exists()
    assert "то же зерно" in capsys.readouterr().err
    protocol_for("other_list", "other", [*ids[:-1], "rec_other"])   # другой список той же длины
    other = [str(tmp_path / "repeat.in.json"), str(out_repeat), "--protocol-check", check("other_list"),
             "--prior", str(out_first), *root]
    assert run.main(other) == 2 and not out_repeat.exists()
    assert "список записей повторного прогона не совпадает" in capsys.readouterr().err

