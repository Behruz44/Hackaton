"""F5/T-F5-6 (W7-D14): уточнение вида или фасовки рядом со словом каталога не заменяется товаром каталога молча.

Отложенная выборка записана до правки: evidence/mvp/proof/claims_text_modifier_holdout.json.
Запись прогона: python -m mc_mvp.tests.test_claims_text_modifiers <prefix|postfix>.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from mc_mvp import VERSION, claims_live as cl, claims_text as ct

ROOT = Path(__file__).resolve().parents[2]
HOLDOUT = ROOT / "evidence/mvp/proof/claims_text_modifier_holdout.json"


def run_case(case: dict) -> dict:
    r = ct.parse(case["text"], case["lang"])
    product = r["fields"].get("product")
    if case["expect"] == "not_ready":
        ok = product is None and not r["ready_for_check"]
    else:
        ok = product == case["expect"].split(":", 1)[1] and r["ready_for_check"]
    return {"id": case["id"], "ok": bool(ok), "product": product, "ready": r["ready_for_check"]}


def run_holdout() -> dict:
    doc = json.loads(HOLDOUT.read_text(encoding="utf-8"))
    return {"cases": [run_case(c) for c in doc["cases"]]}


def summary(res: dict) -> dict:
    mod = [c for c in res["cases"] if not c["id"].startswith("c")]
    ctl = [c for c in res["cases"] if c["id"].startswith("c")]
    return {"modified": len(mod), "modified_ok": sum(c["ok"] for c in mod), "controls": len(ctl),
            "controls_ok": sum(c["ok"] for c in ctl), "failed": [c["id"] for c in res["cases"] if not c["ok"]]}


# ---------- тесты ----------

import pytest


def test_holdout_recorded_before_fix_and_rerun_passes():
    doc = json.loads(HOLDOUT.read_text(encoding="utf-8"))
    assert doc["recorded_before_fix"] is True
    assert sum(c["lang"] == "ru" for c in doc["cases"] if c["id"][0] == "r") >= 20
    assert sum(c["lang"] == "uz" for c in doc["cases"] if c["id"][0] == "u") >= 8
    pre = json.loads((ROOT / "evidence/mvp/proof/claims_text_modifier_prefix.json").read_text(encoding="utf-8"))
    assert pre["holdout_sha256"] == hashlib.sha256(HOLDOUT.read_bytes()).hexdigest()      # выборка не менялась после прогона
    assert pre["summary"]["modified_ok"] == 3 and pre["summary"]["controls_ok"] == pre["summary"]["controls"]
    res = summary(run_holdout())
    assert res["failed"] == [] and res["modified_ok"] == res["modified"] and res["controls_ok"] == res["controls"]


@pytest.mark.parametrize("text, lang, word", [
    ("В октябре 2026 яйца (20 штук) подорожал на 10% по сравнению с сентябрем 2026.", "ru", "штук"),
    ("В октябре 2026 молоко козье (1 литр) подорожал на 10% по сравнению с сентябрем 2026.", "ru", "козье"),
    ("В октябре 2026 говядина мраморная подорожал на 10% по сравнению с сентябрем 2026.", "ru", "мраморная"),
    ("В октябре 2026 картофель фри подорожал на 10% по сравнению с сентябрем 2026.", "ru", "фри"),
    ("В октябре 2026 хлеб ржаной подорожал на 10% по сравнению с сентябрем 2026.", "ru", "ржаной"),
    ("В октябре 2026 рис длиннозёрный подорожал на 10% по сравнению с сентябрем 2026.", "ru", "длиннозёрный"),
    ("2026-yil oktyabrda nonushta narxi 2026-yil sentyabrga nisbatan 10% oshdi.", "uz", "nonushta"),
    ("2026-yil oktyabrda tuxum (20 dona) narxi 2026-yil sentyabrga nisbatan 10% oshdi.", "uz", "20 dona"),
])
def test_w7_d14_cases_do_not_substitute_catalog_product(text, lang, word):
    r = ct.parse(text, lang)
    assert "product" not in r["fields"] and r["ready_for_check"] is False and "product" in r["unparsed"]
    note = " ".join(r["confidence_notes"])
    if lang == "uz" and word == "nonushta":              # слово каталога в «nonushta» не находится; с T-F5-8 место товара
        assert "товар не выбран" in note and "нет в каталоге" in note and r["product_named"] is True   # «X narxi» распознано
        return
    assert "товар не выбран" in note and "не совпадает с каталогом" in note, note
    assert word in note.lower()


def test_catalog_name_words_and_normal_surroundings_are_not_modifiers():
    for text, prod in [("Цена на лук репчатый выросла на 5% в октябре 2026 года по сравнению с сентябрем 2026 года.", "Лук репчатый"),
                       ("Масло подсолнечное (1 литр) подорожало на 5% в октябре 2026 года к сентябрю 2026 года.",
                        "Масло подсолнечное (1 литр)"),
                       ("Рис заметно подорожал на 5% в октябре 2026 года к сентябрю 2026 года.", "Рис"),
                       ("Подорожание картофеля составило 9% в октябре 2026 года к сентябрю 2026 года.", "Картофель")]:
        r = ct.parse(text, "ru")
        assert r["fields"].get("product") == prod and r["ready_for_check"] is True, (text, r["confidence_notes"])


def test_uz_case_suffixes_are_kept():
    for word, prod in [("Kartoshkaning", "Картофель"), ("Guruchning", "Рис"), ("Pomidorlar", "Помидоры"), ("Tuxumning", "Яйца (10 штук)")]:
        r = ct.parse(f"{word} narxi 2026-yil oktyabrda 2026-yil sentyabrga nisbatan 4% oshdi.", "uz")
        assert r["fields"].get("product") == prod, word


def test_d16_long_product_name_is_cut_in_refusal():
    out = cl.check({"product": "х" * 5000, "period_a": "2026-10", "period_b": "2026-09", "direction": "up", "magnitude": 5,
                    "unit": "percent"})
    assert out["status"] == "refused" and out["refusal_field"] == "product"
    assert len(out["refusal_reason"]) < 600 and "…" in out["refusal_reason"] and "х" * 201 not in out["refusal_reason"]


if __name__ == "__main__":
    label = sys.argv[1]
    res = run_holdout()
    rec = {"kind": "mvp_f5_text_modifier_run", "label": label, "mvp_version": VERSION,
           "holdout_sha256": hashlib.sha256(HOLDOUT.read_bytes()).hexdigest(), "summary": summary(res), "cases": res["cases"]}
    (ROOT / f"evidence/mvp/proof/claims_text_modifier_{label}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(rec["summary"], ensure_ascii=False))
