"""Генератор: воспроизводимость по зерну, квоты слоёв, шум, пропуски, валидность входов, противоречия."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from mc_contracts.validate import validate
from mc_devsim import generate as g
from mc_devsim import oracle
from mc_model.declared import HYPOTHESES, MEASUREMENTS, RANGES, SHOCK_RANGES, valid

from .conftest import TEST_N


def tree(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*.json")):
        h.update(p.relative_to(folder).as_posix().encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def truths(devset: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((devset / "truth").glob("*.json"))]


def test_reproducible_by_seed(tmp_path):
    g.generate(5, 40, tmp_path / "a")
    g.generate(5, 40, tmp_path / "b")
    g.generate(6, 40, tmp_path / "c")
    assert tree(tmp_path / "a") == tree(tmp_path / "b")
    assert tree(tmp_path / "a") != tree(tmp_path / "c")


def test_scenario_does_not_depend_on_set_size():
    # мир сценария определяется зерном и номером, а не размером набора
    a = g.generate_one(5, 3, "in_family:with_down", 1)
    b = g.generate_one(5, 3, "in_family:with_down", 1)
    assert a == b


def test_exact_quotas():
    # 600: up_only 0.20 → 120; none и real_profile 0.10 → 60; обе ячейки вне модели 0.075 → 45;
    # противоречие 0.15 → 90; остаток 180 — with_down.
    # Шум внутри ячейки (0.40/0.30/0.30, остаток — уровню 0): 180 → 72/54/54; 120 → 48/36/36; 60 → 24/18/18;
    # 45 → round(13.5) = 14 (банковское округление Python), 14, остаток 17; 90 → 36/27/27.
    plan = g.assignments(20261125, 600)
    c = Counter(plan)
    assert Counter(s for s, _ in plan) == {"in_family:with_down": 180, "in_family:up_only": 120,
                                           "in_family:none": 60, "in_family:real_profile": 60,
                                           "out_of_model:out_of_range": 45, "out_of_model:params_out_of_range": 45,
                                           "contradiction:planted": 90}
    assert [c[("in_family:with_down", k)] for k in (0, 1, 2)] == [72, 54, 54]
    assert [c[("in_family:up_only", k)] for k in (0, 1, 2)] == [48, 36, 36]
    assert [c[("in_family:real_profile", k)] for k in (0, 1, 2)] == [24, 18, 18]
    assert [c[("out_of_model:params_out_of_range", k)] for k in (0, 1, 2)] == [17, 14, 14]
    assert [c[("contradiction:planted", k)] for k in (0, 1, 2)] == [36, 27, 27]


def test_inputs_pass_validator_and_carry_no_hypotheses(devset):
    for p in sorted((devset / "inputs").glob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        assert validate(doc) == [], p.name          # валидатор 0.3.0 (поле indicator входит в схему)
        proxies = [r["id"] for r in doc["records"] if r["type"] == "measurement" and r.get("indicator") == "proxy"]
        assert proxies in ([], ["msr_upstream_cost"])
        assert not [r for r in doc["records"] if r["type"] == "hypothesis"]
        assert doc["case"]["questions"][0]["id"] == "q_conduct"


def test_truth_format(devset):
    ts = truths(devset)
    assert len(ts) == TEST_N
    for t in ts:
        for k in ("scenario_id", "in_declared_family", "family", "shocks", "true_answer", "noise_level",
                  "stratum", "oracle"):
            assert k in t
        assert set(t["oracle"]) >= {"resolvable", "answer_if_resolvable"}
        assert tuple(sorted(t["shocks"])) == tuple(sorted(HYPOTHESES[t["hypothesis"]]))
        if t["substratum"] == "none":
            assert t["shocks"] == {} and t["true_answer"] == "conduct_unchanged" and t["in_declared_family"]
            assert t["stratum"] == "in_family" and not t["alarm_expected"]
        if t["stratum"] != "out_of_model":
            fam = t["family"]
            assert all(RANGES[fam][k][0] <= v <= RANGES[fam][k][1] for k, v in t["params_t0"].items())
            assert all(SHOCK_RANGES[s][0] <= v <= SHOCK_RANGES[s][1] for s, v in t["shocks"].items())
        else:
            assert not t["in_declared_family"] and t["alarm_expected"]
            if t["substratum"] == "out_of_range":
                assert t["shocks"] and all(not SHOCK_RANGES[s][0] <= v <= SHOCK_RANGES[s][1]
                                           for s, v in t["shocks"].items())
            else:
                fam = t["family"]
                assert any(not RANGES[fam][k][0] <= v <= RANGES[fam][k][1] for k, v in t["params_t0"].items())
        assert valid(t["family"], t["params_t0"], t["shocks"])       # в наборе только миры внутри области функций
        sub = {"up_only": all(x.endswith("_up") for x in t["shocks"]) and t["shocks"],
               "with_down": any(x.endswith("_down") for x in t["shocks"]),
               "none": t["shocks"] == {}}
        if t["substratum"] in sub:
            assert sub[t["substratum"]], t["scenario_id"]


def test_noise_levels(devset):
    for t in truths(devset):
        if t["noise_level"] == 0:
            assert all(v == 0 for v in t["noise_halfwidth"].values())
            assert all(v == 0 for v in t["noise_applied"].values())
        if t["noise_level"] == 1:
            assert all(abs(t["noise_applied"][m]) < t["noise_halfwidth"][m] for m in t["noise_applied"])
            assert t["outside_declared_halfwidth"] == []
    lvl2 = [t for t in truths(devset) if t["noise_level"] == 2]
    outside = sum(len(t["outside_declared_halfwidth"]) for t in lvl2)
    assert 0 < outside < 0.2 * 4 * len(lvl2)    # изредка выходит за объявленную полуширину


def test_missing_data_become_unavailable(devset):
    seen = 0
    for t in truths(devset):
        planted = (t["planted_contradiction"] or {}).get("changes", {})
        if t["stratum"] == "contradiction" or t["substratum"] == "real_profile":
            continue
        for m in t["missing"]:
            if m not in planted:
                assert t["availability"][m] == "unavailable"
                seen += 1
    assert seen > 0


def test_substrata_present(devset):
    subs = Counter((t["stratum"], t["substratum"]) for t in truths(devset))
    assert subs[("in_family", "none")] == round(TEST_N * 0.10)
    assert subs[("in_family", "real_profile")] == round(TEST_N * 0.10)
    assert subs[("out_of_model", "params_out_of_range")] == subs[("out_of_model", "out_of_range")] == round(TEST_N * 0.075)


def test_real_profile_availability_and_oracle(devset):
    """Профиль реальных данных: цена и издержки открыты, объём и маржа по запросу; по ручному разбору
    (test_oracle.test_real_profile_never_resolvable) такой сценарий никогда не разрешим."""
    n = 0
    for t in truths(devset):
        if t["substratum"] != "real_profile":
            continue
        n += 1
        assert t["availability"] == g.REAL_PROFILE and t["missing"] == []
        assert not t["oracle"]["resolvable"]
    assert n > 0


def test_resolvable_implies_attainable(devset):
    for t in truths(devset):
        if t["oracle"]["resolvable"]:
            assert t["oracle"]["attainable_full_information"]


def test_none_world_is_flat_and_resolved_only_by_flat_evidence(devset):
    """hyp_none: t1 = t0, все изменения равны нулю, исходы flat; согласуется hyp_none."""
    for t in truths(devset):
        if t["substratum"] != "none":
            continue
        assert all(v == 0 for v in t["true_change"].values())
        assert all(v == ["flat"] for v in t["outcomes_clean"].values())
        assert "hyp_none" in t["oracle"]["consistent_all_public"]


def test_in_family_clean_truth_is_consistent(devset):
    """Без шума и подмены истинная гипотеза согласуется со всеми открытыми измерениями."""
    for t in truths(devset):
        if t["stratum"] != "in_family":
            continue
        assert t["hypothesis"] in oracle.consistent({m: set(v) for m, v in t["outcomes_clean"].items()})
        assert not t["oracle"]["alarm_detectable"]
        assert not t["oracle"]["misleading"]
        if t["oracle"]["resolvable"]:
            assert t["oracle"]["answer_if_resolvable"] == t["true_answer"]
        if t["noise_level"] in (0, 1):
            assert t["hypothesis"] in oracle.consistent(
                {m: set(v) for m, v in t["outcomes_declared_noise"].items()})


def test_planted_contradiction_contradicts_every_hypothesis(devset):
    n = 0
    for t in truths(devset):
        if t["stratum"] != "contradiction":
            continue
        n += 1
        pc = t["planted_contradiction"]
        assert all(v == "available_public" for v in t["availability"].values())
        assert t["budget"] in (15.0, None)
        assert all(t["noise_halfwidth"][m] <= oracle.MSR[m]["dead_zone"] for m in oracle.MSR)
        assert set(pc["changes"]) == set(pc["measurements"])
        assert oracle.consistent({m: set(v) for m, v in t["outcomes_declared_noise"].items()}) == []
        assert t["oracle"]["alarm_detectable"] and not t["oracle"]["resolvable"]
        assert t["alarm_expected"]
    assert n == round(TEST_N * 0.15)


def test_observations_only_for_public_measurements(devset):
    for p in sorted((devset / "inputs").glob("*.json"))[:50]:
        doc = json.loads(p.read_text(encoding="utf-8"))
        pub = {r["variable"] for r in doc["records"] if r["type"] == "measurement"
               and r["availability"] == "available_public"}
        assert {r["variable"] for r in doc["records"] if r["type"] == "observation"} == pub
        assert len([r for r in doc["records"] if r["type"] == "measurement"]) == len(MEASUREMENTS)
