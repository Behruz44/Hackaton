"""Пересчёт оценки W2. Данные: eval_open/ (чистая комната) или data/devset/ (общий репозиторий);
сырые выходы ядра — eval_open/core_outputs/ или каталог из переменной MC_VERIFY_CORE_OUTPUTS."""
import importlib.util
import json
import os
from pathlib import Path

import pytest

from mc_verify import eval_recalc as E

from .conftest import ROOT


def _data():
    for d in (ROOT / "eval_open", ROOT / "data" / "devset"):
        if (d / "truth").is_dir() and (d / "inputs").is_dir():
            return d
    pytest.skip("нет учебного набора: ни eval_open/, ни data/devset/ с inputs/ и truth/")


def _outputs(data):
    env = os.environ.get("MC_VERIFY_CORE_OUTPUTS")
    for d in ([Path(env)] if env else []) + [data / "core_outputs"]:
        if d.is_dir() and any(d.glob("*.json")):
            return d
    pytest.skip("нет сырых выходов ядра: задайте MC_VERIFY_CORE_OUTPUTS=<каталог> (в общем репозитории они не хранятся)")


@pytest.fixture(scope="module")
def sets():
    E.use_model("0.3.0")
    return E.hypothesis_outcome_sets()[0]


def test_sign_with_doubt():
    assert E.sign_with_doubt(1.0, 1.0) == {"up", "flat"}
    assert E.sign_with_doubt(-1.0 + 1e-12, 1.0) == {"down", "flat"}
    assert E.sign_with_doubt(0.0, 1.0) == {"flat"}
    assert E.sign_with_doubt(1.5, 1.0) == {"up"}


def test_grid_sets_basic(sets):
    assert len(E.HYPOTHESES) == 27
    assert sets["hyp_none"] == {m: ["flat"] for m in E.MEAS}
    assert sets["hyp_conduct_up"]["msr_margin_share"] == ["up"]
    assert sets["hyp_conduct_down"]["msr_margin_share"] == ["down"]
    assert sets["hyp_cost_up"]["msr_upstream_cost"] == ["up"]
    assert sets["hyp_cost_down"]["msr_upstream_cost"] == ["down"]


def test_outcome_vector_summary(sets):
    v = E.outcome_vector_summary(sets)
    assert v["vectors"] == 81
    assert v["by_result"] == {"conduct_changed": 40, "conduct_unchanged": 1, "refusal": 34, "contradiction": 6}
    assert v["hypotheses_never_resolved_count"] == 12
    assert all(x["msr_upstream_cost"] == "flat" and x["msr_sales_volume"] == "flat" for x in v["contradiction_vectors"])


def test_formulas_match_declared_model_if_available():
    cand = [ROOT / "eval_open" / "model" / "declared.py", ROOT / "mc_model" / "declared.py"]
    path = next((p for p in cand if p.exists()), None)
    if path is None:
        pytest.skip("declared.py объявленной модели не найден")
    spec = importlib.util.spec_from_file_location("w7_declared_model", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    version = getattr(mod, "VERSION", "0.3.0")
    E.use_model(version)
    assert mod.RANGES == E.RANGES and mod.SHOCK_RANGES == E.SHOCK_RANGES and mod.HYPOTHESES == E.HYPOTHESES
    shocks = ({}, {"cost": 0.1}, {"conduct": 0.3, "demand": 0.2}) if version == "0.2.0" else (
        {}, {"cost_up": 0.1}, {"conduct_up": 0.3, "demand_down": 0.2}, {"cost_down": 0.2, "conduct_down": 0.1})
    for fam, p0 in (("fam_linear_conduct", {"a": 100.0, "b": 1.0, "c": 30.0, "theta": 0.2}),
                    ("fam_ces", {"A": 1000.0, "eps": 2.0, "c": 30.0, "theta": 0.2})):
        for sh in shocks:
            obs = mod.observables(fam, p0, sh)
            e0, e1 = E.equilibrium(fam, p0), E.equilibrium(fam, E.shocked(fam, p0, sh))
            for k, (v0, v1) in obs.items():
                assert v0 == pytest.approx(e0[k], rel=1e-12) and v1 == pytest.approx(e1[k], rel=1e-12)


def test_oracle_on_truth_subset(sets):
    data = _data()
    ids = sorted(p.stem for p in (data / "truth").glob("*.json"))[:40]
    outputs = _outputs(data)
    report = data / "w2_dev_evaluation.json"
    r = E.run(data, outputs, report, use_blackbox=False, sets=sets, ids=set(ids))
    assert len(r["rows"]) == 40
    assert not r["change_differences"]
    assert not r["implication_differences"]
    assert all(set(x["differences"]) <= {"resolvable_ignoring_budget"} for x in r["oracle_differences"]), r["oracle_differences"][:3]
    if report.exists():
        assert not r["class_differences"], r["class_differences"][:3]


def test_eval_evidence_written():
    p = ROOT / "evidence" / "w7" / "eval_recalc.json"
    if not p.exists():
        pytest.skip("пересчёт ещё не запускался")
    s = json.loads(p.read_text(encoding="utf-8"))["summary"]
    assert s["scenarios"] == s["b_classes_matched"] + s["b_classes_differ"]
    assert s["d_oracle_sample"]["size"] >= 40
