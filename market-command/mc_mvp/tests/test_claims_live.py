"""F5: форма -> PROOF ENGINE. Регрессия на 12 записанных реальных утверждениях, проверки формы, отказы, происхождение."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from mc_mvp import claims_live as cl
from mc_mvp.provenance import ROOT

RECORDED = json.loads((ROOT / "handoffs/w4/real_claims_1329.json").read_text(encoding="utf-8"))
RECORDS = RECORDED["records"]
CLAIMS = [r for r in RECORDS if r["type"] == "claim"]
VERDICTS = {r["subject"]["id"]: r for r in RECORDS if r["type"] == "verdict"}
CALCS = {r["id"]: r for r in RECORDS if r["type"] == "calculation"}
BREAD = "Хлеб пшеничный из муки 1-го сорта"
OK = {"product": BREAD, "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 0.15, "unit": "percent",
      "tolerance": 0.01}


def to_form(rec: dict) -> dict:
    """Записанное утверждение -> поля формы (формальная запись и область читаются из записи, не из текста)."""
    f, s = rec["formal"], rec["formal"]["scope"]
    form = {"product": s["product"], "region": s["regions"][0], "period_a": s["period"]["start"][:7],
            "period_a_to": s["period"]["end"][:7], "period_b": s["base_period"]["start"][:7],
            "period_b_to": s["base_period"]["end"][:7], "unit": "percent" if f["unit"] == "процент" else f["unit"],
            "tolerance": f["tolerance"]}
    v = f["value"]
    if f["operator"] == "eq":
        form.update(direction="up" if v > 0 else "down", magnitude=abs(v), qualifier="about")
    elif f["operator"] == "ge":
        form.update(direction="up", magnitude=v, qualifier="at_least")
    else:                                               # le: «снизилась не менее чем на |v|»
        form.update(direction="down", magnitude=abs(v), qualifier="at_least")
    return form


def cm_core(note: str) -> str:
    """Охват без правил CM-6/CM-7: они считают наблюдения набора вне области, а выборка набора у формы шире записанной."""
    return re.split(r"; \[CM-[67]\]", note)[0]


OUT_OF_CATALOG = {"clm_real1329_bread_top_product"}


def test_twelve_recorded_claims_exist():
    assert len(CLAIMS) == 12


@pytest.mark.parametrize("rec", CLAIMS, ids=[c["id"].removeprefix("clm_real1329_") for c in CLAIMS])
def test_regression_same_verdict_and_coverage_as_recorded(rec):
    rv = VERDICTS[rec["id"]]
    out = cl.check(to_form(rec))
    if rec["id"] in OUT_OF_CATALOG:
        # mvp-0.2.0 (W2 F5-4): товар вне каталога — отказ формы с причиной; записанное ядром non_identifiable остаётся
        # в поставке W4, форма его не воспроизводит
        assert rv["status"] == "non_identifiable"
        assert out["status"] == "refused" and out["refusal_field"] == "product" and out["verdict"] is None
        return
    assert out["status"] == "checked", out["refusal_reason"]
    v = out["verdict"]
    assert v["status"] == rv["status"]
    assert {a: x["result"] for a, x in v["axes"].items()} == {a: x["result"] for a, x in rv["axes"].items()}
    assert cm_core(v["axes"]["coverage_match"]["note"]) == cm_core(rv["axes"]["coverage_match"]["note"])
    assert v["data_basis"] == rv["data_basis"]
    if rv["calculation_ids"]:
        assert out["recomputed"]["value"] == CALCS[rv["calculation_ids"][0]]["output"]["value"]
        assert out["recomputed"]["unit"] == CALCS[rv["calculation_ids"][0]]["output"]["unit"]
    else:
        assert out["recomputed"] is None
    # запись утверждения из формы совпадает с записанной по смыслу
    f, rf = out["claim"]["formal"], rec["formal"]
    assert (f["metric"], f["unit"], f["operator"], f["value"], f["tolerance"]) == \
           (rf["metric"], rf["unit"], rf["operator"], rf["value"], rf["tolerance"])
    assert out["claim"]["claim_type"] == rec["claim_type"]


def test_regression_mix_of_verdicts_is_kept():
    from collections import Counter
    got = Counter(cl.check(to_form(r))["verdict"]["status"] for r in CLAIMS if r["id"] not in OUT_OF_CATALOG)
    assert got == Counter(VERDICTS[r["id"]]["status"] for r in CLAIMS if r["id"] not in OUT_OF_CATALOG)
    assert got["supported_within_limits"] >= 2 and got["refuted"] >= 2 and got["non_identifiable"] >= 1


def test_coverage_and_missing_for_a_gap():
    rec = next(c for c in CLAIMS if c["id"].endswith("sugar_period"))
    out = cl.check(to_form(rec))
    assert out["verdict"]["status"] == "non_identifiable" and not out["coverage"]["complete"]
    assert out["coverage"]["period_a"]["gaps"] == ["2026-11-01..2026-11-30"]
    assert any("2026-11-01..2026-11-30" in m for m in out["missing"])
    assert out["verdict"]["blocking_reason"]


def test_unknown_product_is_refused_with_reason_and_similar():
    """W2 F5-4: товар вне каталога — отказ формы с причиной, а не non_identifiable."""
    out = cl.check({**OK, "product": "Хлеб пшеничный из муки высшего сорта"})
    assert out["status"] == "refused" and out["refusal_field"] == "product" and out["verdict"] is None
    assert "нет в каталоге" in out["refusal_reason"] and "Хлеб пшеничный из муки 1-го сорта" in out["refusal_reason"]
    assert out["similar_products"][0] == "Хлеб пшеничный из муки 1-го сорта"
    far = cl.check({**OK, "product": "Кофе"})
    assert far["status"] == "refused" and far["similar_products"] == [] and "похожих названий в каталоге нет" in far["refusal_reason"]


def test_default_tolerance_is_half_of_last_named_digit():
    out = cl.check({k: v for k, v in OK.items() if k != "tolerance"})
    assert out["claim"]["formal"]["tolerance"] == 0.005
    assert cl.check({**{k: v for k, v in OK.items() if k != "tolerance"}, "magnitude": "10", "direction": "up"}
                    )["claim"]["formal"]["tolerance"] == 0.5


def test_at_most_enforces_direction_through_interval():
    out = cl.check({**OK, "qualifier": "at_most", "magnitude": 5, "tolerance": 0})
    assert out["claim"]["formal"]["operator"] == "in" and out["claim"]["formal"]["interval"] == [0.0, 5.0]
    assert out["status"] == "checked"
    down = cl.check({**OK, "direction": "down", "qualifier": "at_most", "magnitude": 5, "tolerance": 0})
    assert down["claim"]["formal"]["interval"] == [-5.0, 0.0]


def test_same_direction():
    out = cl.check({**OK, "direction": "same", "magnitude": 0, "tolerance": 0.5})
    assert out["status"] == "checked" and out["claim"]["formal"]["value"] == 0.0


def test_absolute_unit_maps_to_the_product_price_unit():
    eggs = cl.check({"product": "Яйца (10 штук)", "period_a": "2026-10", "period_b": "2026-09", "direction": "up",
                     "magnitude": 673.7, "unit": "absolute", "tolerance": 0.5})
    assert eggs["verdict"]["status"] == "supported_within_limits" and eggs["recomputed"]["unit"] == "сум/10 шт"
    wrong = cl.check({"product": "Яйца (10 штук)", "period_a": "2026-10", "period_b": "2026-09", "direction": "up",
                      "magnitude": 1, "unit": "сум/кг"})
    assert wrong["status"] == "refused" and wrong["refusal_field"] == "unit"


@pytest.mark.parametrize("patch,field", [
    ({"product": ""}, "product"), ({"period_a": "2026-13"}, "period_a"), ({"period_a": "26-10"}, "period_a"),
    ({"period_a": "2019-10", "period_b": "2019-09"}, "period_a"),
    ({"period_a": "2027-01", "period_a_to": "2027-02"}, "period_a"),
    ({"period_a_to": "2026-08"}, "period_a_to"), ({"period_a": "2025-01", "period_a_to": "2026-10"}, "period_a_to"),
    ({"period_b": "2026-10"}, "period_b"), ({"period_b": "2026-09", "period_b_to": "2026-10"}, "period_b"),
    ({"direction": "sideways"}, "direction"), ({"qualifier": "roughly"}, "qualifier"),
    ({"magnitude": -1}, "magnitude"), ({"magnitude": 1001}, "magnitude"), ({"magnitude": "abc"}, "magnitude"),
    ({"magnitude": float("nan")}, "magnitude"), ({"magnitude": True}, "magnitude"), ({"magnitude": None}, "magnitude"),
    ({"direction": "down", "magnitude": 150}, "magnitude"),
    ({"direction": "same", "magnitude": 3}, "magnitude"), ({"direction": "same", "qualifier": "at_least", "magnitude": 0}, "qualifier"),
    ({"tolerance": 11}, "tolerance"), ({"tolerance": -0.1}, "tolerance"),
    ({"unit": "кг"}, "unit"), ({"unit": ""}, "unit"), ({"extra": 1}, "extra"),
])
def test_out_of_range_is_a_refusal_with_a_reason(patch, field):
    out = cl.check({**OK, **patch})
    assert out["status"] == "refused" and out["refusal_field"] == field and out["refusal_reason"]
    assert out["verdict"] is None and out["provenance"]["core_tag"] == "freeze-core-1.0"


def test_missing_required_fields_and_wrong_type_do_not_raise():
    for bad in (None, [], "x", {}, {"product": BREAD}):
        out = cl.check(bad)
        assert out["status"] == "refused" and out["refusal_reason"]
    assert cl.check({**OK, "period_a": None})["status"] == "refused"


def test_output_has_verdict_coverage_missing_provenance():
    out = cl.check(OK)
    assert {"status", "verdict", "coverage", "missing", "provenance", "recomputed", "claim", "disclaimer"} <= set(out)
    assert out["verdict"]["not_a_legal_finding"] is True and out["verdict"]["limits"]
    prov = out["provenance"]
    assert prov["mvp_version"].startswith("mvp-") and prov["core_tag"] == "freeze-core-1.0"
    assert prov["inputs"]["observations"]["sha256"] == "75c4561eeee9d11392eb63fb91ebc7b2a094f79c50eeece9dcc9fdd6d1ba7937"
    assert len(prov["inputs"]["core_freeze"]["sha256"]) == 64
    assert prov["params"]["form"]["verdict_content_hash"] == out["verdict"]["content_hash"]
    json.dumps(out, ensure_ascii=False)


def test_check_is_deterministic_and_does_not_mutate_input():
    form = dict(OK)
    a, b = cl.check(form), cl.check(form)
    assert form == OK and json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_numeric_strings_from_get_parameters():
    out = cl.check({**OK, "magnitude": "0,15", "tolerance": "0.01"})
    assert out["status"] == "checked" and out["verdict"]["status"] == "supported_within_limits"


def test_fields_describe_every_form_field_from_the_snapshot():
    f = cl.fields()
    ids = [x["id"] for x in f["fields"]]
    assert tuple(ids) == cl.FIELD_IDS
    products = next(x for x in f["fields"] if x["id"] == "product")["values"]
    assert len(products) == 42 and all(p["unit"] and p["first_month"] <= p["last_month"] for p in products)
    assert f["snapshot"]["first_month"] == "2021-01" and f["snapshot"]["last_month"] == "2026-10"
    json.dumps(f, ensure_ascii=False)


def test_every_field_value_listed_in_fields_is_accepted_by_check():
    f = cl.fields()
    for name in [p["value"] for p in next(x for x in f["fields"] if x["id"] == "product")["values"]]:
        out = cl.check({**OK, "product": name})
        assert out["status"] == "checked", (name, out["refusal_reason"])


def test_frozen_core_untouched():
    import subprocess, sys
    r = subprocess.run([sys.executable, "scripts/seal.py", "verify", "core_freeze_1_0"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0 and "без изменений" in r.stdout


def test_fields_have_ru_and_uz_hints_and_the_uz_review_mark():
    f = cl.fields()
    assert f["uz_reviewed_by_native"] is False and "не вычитан" in f["uz_note"]
    for x in f["fields"]:
        assert all(x[k].strip() for k in ("label_ru", "hint_ru", "label_uz", "hint_uz")), x["id"]
        for v in x.get("values", []):
            if x["id"] in ("direction", "unit", "qualifier"):
                assert v["label_ru"].strip() and v["label_uz"].strip()
    assert f["disclaimer_uz"].strip()
    uz = " ".join(x["label_uz"] + x["hint_uz"] for x in f["fields"])
    assert "ʻ" not in uz.replace("oʻ", "").replace("gʻ", "").replace("Oʻ", "").replace("Gʻ", "")   # ʻ только в oʻ/gʻ
    assert "'" not in uz and "ў" not in uz and "қ" not in uz                                          # ни ASCII-апострофа, ни кириллицы
    assert cl.check(OK)["verdict"]["label_uz"].strip()


def test_three_examples_with_known_verdicts_reproduce_the_recorded_ones():
    ex = cl.fields()["examples"]
    assert [e["expected_verdict"] for e in ex] == ["supported_within_limits", "refuted", "non_identifiable"]
    for e in ex:
        assert e["source_claim_id"] in VERDICTS and VERDICTS[e["source_claim_id"]]["status"] == e["expected_verdict"]
        out = cl.check(e["form"])
        assert out["status"] == "checked" and out["verdict"]["status"] == e["expected_verdict"], e["id"]
        assert all(e[k].strip() for k in ("title_ru", "title_uz", "explain_ru", "explain_uz"))
        rec = next(c for c in CLAIMS if c["id"] == e["source_claim_id"])
        ref = cl.check(to_form(rec))
        assert out["verdict"]["axes"] == ref["verdict"]["axes"] and out["recomputed"] == ref["recomputed"]
