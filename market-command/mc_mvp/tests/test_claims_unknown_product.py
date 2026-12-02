"""F5/T-F5-5: товар вне каталога — отказ формы с причиной и списком похожих товаров; из текста — разбор не готов.

Отложенная выборка формулировок записана до правки: evidence/mvp/proof/claims_unknown_product_holdout.json.
Запуск записи прогона: python -m mc_mvp.tests.test_claims_unknown_product <метка> (метка: prefix | postfix).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from mc_mvp import VERSION, claims_live as cl, claims_text as ct

ROOT = Path(__file__).resolve().parents[2]
HOLDOUT = ROOT / "evidence/mvp/proof/claims_unknown_product_holdout.json"


def _form_case(doc: dict, case: dict) -> dict:
    out = cl.check({**doc["form_base"], "product": case["product"]})
    sim = out.get("similar_products")
    ok = (out["status"] == "refused" and out["refusal_field"] == "product" and "нет в каталоге" in (out["refusal_reason"] or "")
          and out["verdict"] is None and isinstance(sim, list)
          and (case["expected_similar"] is None or case["expected_similar"] in sim))
    return {"id": case["id"], "ok": bool(ok), "status": out["status"],
            "verdict": (out.get("verdict") or {}).get("status"), "similar_products": sim}


def _text_case(case: dict) -> dict:
    r = ct.parse(case["text"], case["lang"])
    product = r["fields"].get("product")
    if case["expect"] == "not_ready":
        ok = not r["ready_for_check"] and product is None
    else:
        ok = r["ready_for_check"] and product == case["expect"].split(":", 1)[1]
    return {"id": case["id"], "ok": bool(ok), "ready": r["ready_for_check"], "product": product}


def run_holdout() -> dict:
    doc = json.loads(HOLDOUT.read_text(encoding="utf-8"))
    forms = [_form_case(doc, c) for c in doc["form_cases"]]
    texts = [_text_case(c) for c in doc["text_cases"]]
    return {"forms": forms, "texts": texts}


def summary(res: dict) -> dict:
    return {"form_cases": len(res["forms"]), "form_ok": sum(c["ok"] for c in res["forms"]),
            "text_cases": len(res["texts"]), "text_ok": sum(c["ok"] for c in res["texts"]),
            "failed": [c["id"] for k in ("forms", "texts") for c in res[k] if not c["ok"]]}


# ---------- тесты ----------

import hashlib

import pytest


def test_holdout_recorded_before_fix_and_rerun_passes():
    doc = json.loads(HOLDOUT.read_text(encoding="utf-8"))
    assert len(doc["form_cases"]) >= 30 and sum(c["lang"] == "ru" for c in doc["text_cases"]) >= 12 and sum(c["lang"] == "uz" for c in doc["text_cases"]) >= 6
    assert doc["recorded_before_fix"] is True
    pre = json.loads((ROOT / "evidence/mvp/proof/claims_unknown_product_prefix.json").read_text(encoding="utf-8"))
    assert pre["holdout_sha256"] == hashlib.sha256(HOLDOUT.read_bytes()).hexdigest()      # выборка не менялась после прогона
    assert pre["summary"]["form_ok"] == 0 and pre["summary"]["form_cases"] == len(doc["form_cases"])
    assert pre["summary"]["failed"][-1] == "t07"                                          # говяжья тушенка принималась за говядину
    res = run_holdout()
    assert summary(res)["failed"] == [], summary(res)


@pytest.mark.parametrize("unit, direction, magnitude", [("percent", "up", 5), ("percent", "down", 3), ("absolute", "up", 10),
                                                        ("percent", "same", 0), ("сум/кг", "up", 2)])
def test_every_form_shape_with_unknown_product_is_refused(unit, direction, magnitude):
    form = {"product": "Хлеб пшеничный из муки высшего сорта", "period_a": "2026-10", "period_b": "2026-09",
            "direction": direction, "magnitude": magnitude, "unit": unit}
    out = cl.check(form)
    assert out["status"] == "refused" and out["refusal_field"] == "product" and out["verdict"] is None
    assert out["coverage"] is None and out["similar_products"]
    assert out["provenance"]["mvp_version"] == VERSION


def test_known_products_are_not_refused():
    for v in [x["value"] for x in next(f for f in cl.fields()["fields"] if f["id"] == "product")["values"]]:
        out = cl.check({"product": v, "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 5,
                        "unit": "percent"})
        assert out["status"] == "checked", v


def test_text_to_form_chain_unknown_product():
    """Из текста: товар вне каталога разбор не выбирает; если специалист впишет его в форму вручную — отказ формы."""
    r = ct.parse("Цена кофе в октябре 2026 года выросла на 5% по сравнению с сентябрем 2026 года.", "ru")
    assert not r["ready_for_check"] and "product" in r["unparsed"]
    assert any("товар не найден" in n or "нет в каталоге" in n for n in r["confidence_notes"])
    out = cl.check({**r["fields"], "product": "Кофе"})
    assert out["status"] == "refused" and out["refusal_field"] == "product"
    # товар, названный в тексте как отсутствующий в каталоге (хлеб высшего сорта), — тоже не готов к проверке
    r2 = ct.parse("Хлеб из муки высшего сорта подорожал на 4% в октябре 2026 года к сентябрю 2026 года.", "ru")
    assert not r2["ready_for_check"] and any("нет в каталоге" in n for n in r2["confidence_notes"])
    # говяжья тушенка — не говядина
    r3 = ct.parse("Говяжья тушенка подорожала на 7% в октябре 2026 года к сентябрю 2026 года.", "ru")
    assert not r3["ready_for_check"] and r3["fields"].get("product") is None


def test_similar_products_are_hints_not_substitution():
    out = cl.check({"product": "картофель", "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 5,
                    "unit": "percent"})
    assert out["status"] == "refused" and out["similar_products"] == ["Картофель"]      # регистр не угадывается молча


def test_other_refusals_keep_their_shape():
    out = cl.check({"product": "Рис", "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": "много",
                    "unit": "percent"})
    assert out["status"] == "refused" and out["refusal_field"] == "magnitude" and "similar_products" not in out


if __name__ == "__main__":
    label = sys.argv[1]
    res = run_holdout()
    rec = {"kind": "mvp_f5_unknown_product_run", "label": label, "mvp_version": VERSION,
           "holdout_sha256": __import__("hashlib").sha256(HOLDOUT.read_bytes()).hexdigest(),
           "summary": summary(res), "cases": res}
    (ROOT / f"evidence/mvp/proof/claims_unknown_product_{label}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(rec["summary"], ensure_ascii=False))
