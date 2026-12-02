"""F5: текст утверждения (RU/UZ) -> поля формы; фрагменты-источники; доля верных разборов; сквозной parse -> check."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mc_mvp import claims_live as cl
from mc_mvp import claims_text as ct
from mc_mvp.provenance import ROOT

CASES = ct.load_cases()
HOLDOUT = ct.load_cases(ct.HOLDOUT_PATH)
HOLDOUT2 = ct.load_cases(ct.HOLDOUT2_PATH)
RU = [c for c in CASES if c["lang"] == "ru"]
UZ = [c for c in CASES if c["lang"] == "uz"]
CATALOG = {p["value"] for p in next(x for x in cl.fields()["fields"] if x["id"] == "product")["values"]}


def test_corpus_size_and_share_are_recorded():
    assert len(RU) >= 40 and len(UZ) >= 20
    rec = json.loads((ROOT / ct.EVAL_PATH).read_text(encoding="utf-8"))
    cur = ct.build_eval()
    assert rec == cur, "evidence/mvp/proof/claims_text_eval.json устарел: python -m mc_mvp.claims_text"
    assert rec["dev"]["total"]["cases"] == len(CASES) and rec["dev"]["by_lang"]["ru"]["cases"] == len(RU)
    assert rec["dev"]["total"]["share_exact"] is not None and rec["holdout"]["total"]["cases"] == len(HOLDOUT) >= 10


def test_exact_share_on_the_development_set_and_the_holdout():
    for cases in (CASES, HOLDOUT, HOLDOUT2):
        got = ct.evaluate(cases)
        assert got["total"]["share_exact"] >= 0.9 and got["failures"] == []
    assert sum(c["lang"] == "ru" for c in HOLDOUT2) >= 10 and sum(c["lang"] == "uz" for c in HOLDOUT2) >= 6


@pytest.mark.parametrize("case", CASES + HOLDOUT + HOLDOUT2, ids=lambda c: c["text"][:40])
def test_each_case_matches_expected_fields_and_unparsed(case):
    out = ct.parse(case["text"], case["lang"])
    assert out["fields"] == case["fields"], out["confidence_notes"]
    assert sorted(out["unparsed"]) == sorted(case["unparsed"])
    assert out["ready_for_check"] == (not case["unparsed"])


@pytest.mark.parametrize("case", CASES + HOLDOUT + HOLDOUT2, ids=lambda c: c["text"][:40])
def test_every_field_shows_its_source_fragment(case):
    out = ct.parse(case["text"], case["lang"])
    assert set(out["spans"]) == set(out["fields"])
    for name, sp in out["spans"].items():
        assert case["text"][sp["start"]:sp["end"]] == sp["text"] and sp["text"].strip(), name
    spans = out["spans"]
    if "product" in spans:
        assert any(ch.isalpha() for ch in spans["product"]["text"])
    if "magnitude" in spans and out["fields"].get("direction") != "same":
        digits = spans["magnitude"]["text"].replace(" ", "").replace(",", ".")
        assert float(digits) == out["fields"]["magnitude"]


def test_nothing_is_guessed_for_ambiguous_or_missing_input():
    cases = {
        "Мука подорожала на 3% в октябре 2026 года к сентябрю 2026 года.": ("product", "сорт"),
        "Мясо подорожало на 6% в октябре 2026 года к сентябрю 2026 года.": ("product", "мясо"),
        "Говядина и баранина подорожали на 5% в октябре 2026 года к сентябрю 2026 года.": ("product", "несколько товаров"),
        "Лук подорожал на 20% в октябре 2026 года к сентябрю.": ("period_b", "год"),
        "Картофель не подорожал в октябре 2026 года к сентябрю 2026 года.": ("direction", "отрицание"),
        "Рис вырос в цене в 2 раза за год.": ("magnitude", "раз"),
        "Гречка подорожала на 5% в октябре 2026 года к сентябрю 2026 года.": ("product", "каталог"),
        "Хлеб из муки высшего сорта подорожал на 0,15% в октябре 2026 года к сентябрю 2026 года.": ("product", "нет в каталоге"),
    }
    for text, (field, why) in cases.items():
        out = ct.parse(text, "ru")
        assert field not in out["fields"] and field in out["unparsed"], text
        assert any(why in n for n in out["confidence_notes"]), (text, out["confidence_notes"])
    out = ct.parse("Цена выросла.", "ru")
    assert out["fields"] == {"direction": "up"} and set(out["unparsed"]) == {"product", "period_a", "period_b", "magnitude", "unit"}
    assert ct.parse("Ничего про цены.", "ru")["status"] == "unparsed"


def test_qualifier_only_with_an_explicit_marker():
    assert "qualifier" not in ct.parse("Картофель подорожал на 10% в октябре 2026 года к сентябрю 2026 года.", "ru")["fields"]
    assert ct.parse("Картофель подорожал более чем на 10% в октябре 2026 года к сентябрю 2026 года.", "ru")["fields"]["qualifier"] == "at_least"
    assert ct.parse("Kartoshka narxi 10 foizdan kam oshdi.", "uz")["fields"].get("qualifier") == "at_most"


def test_uzbek_apostrophe_variants_are_equivalent():
    base = "2026-yil oktyabrida mol goʻshti narxi 2025-yil oktyabriga nisbatan 12 foizga oshdi."
    for variant in (base, base.replace("ʻ", "'"), base.replace("ʻ", "ʼ"), base.replace("ʻ", "’")):
        assert ct.parse(variant, "uz")["fields"]["product"] == "Говядина"


def test_refusals_are_not_exceptions():
    for text, lang in (("", "ru"), (None, "ru"), (123, "uz"), ("x" * 2001, "ru"), ("Картофель подорожал", "en")):
        out = ct.parse(text, lang)
        assert out["status"] == "refused" and out["refusal_reason"] and out["ready_for_check"] is False


def test_parse_is_deterministic_and_pure_rules():
    text = "Картофель подорожал на 15% за год."
    assert ct.parse(text, "ru") == ct.parse(text, "ru")
    src = Path(ct.__file__).read_text(encoding="utf-8")
    for banned in ("import socket", "urllib", "requests", "http.client", "openai", "anthropic", "subprocess"):
        assert banned not in src


def test_parsed_fields_are_valid_inputs_for_the_form():
    allowed = {x["id"]: x for x in cl.fields()["fields"]}
    for case in CASES + HOLDOUT + HOLDOUT2:
        out = ct.parse(case["text"], case["lang"])
        assert set(out["fields"]) <= set(cl.FIELD_IDS)
        for k, v in out["fields"].items():
            if allowed[k]["type"] == "choice" and k != "region":
                if k == "product":
                    assert v in CATALOG
                else:
                    assert v in {x["value"] for x in allowed[k]["values"]}


# ---------- сквозной тест parse -> check ----------

E2E = [
    ("ru", "Картофель подорожал более чем на 10% в октябре 2026 года к сентябрю 2026 года.", "refuted"),
    ("ru", "Хлеб пшеничный из муки 1-го сорта подорожал на 0,15% в октябре 2026 года к сентябрю 2026 года.", "supported_within_limits"),
    ("ru", "Цена арбуза в марте 2026 года упала на 4% по сравнению с февралем 2026 года.", "non_identifiable"),
    ("ru", "Яйца в октябре 2026 года подорожали на 673,7 сума к сентябрю 2026 года.", "supported_within_limits"),
    ("uz", "Tuxum narxi 2026-yil oktyabrida 2026-yil sentyabriga nisbatan 673,7 soʻmga oshdi.", "supported_within_limits"),
    ("uz", "Guruch narxi 2026-yil oktyabrida 2025-yil oktyabriga nisbatan 5 foizga arzonlashdi.", None),
]


@pytest.mark.parametrize("lang,text,expected", E2E, ids=lambda x: str(x)[:30])
def test_end_to_end_parse_then_check(lang, text, expected):
    parsed = ct.parse(text, lang)
    assert parsed["ready_for_check"], parsed["confidence_notes"]
    out = cl.check(parsed["fields"])
    assert out["status"] == "checked", out["refusal_reason"]
    if expected:
        assert out["verdict"]["status"] == expected
    assert out["provenance"]["params"]["form"]["product"] == parsed["fields"]["product"]


def test_end_to_end_matches_the_recorded_verdict_of_the_same_claim():
    recorded = {r["subject"]["id"]: r["status"] for r in json.loads((ROOT / "handoffs/w4/real_claims_1329.json").read_text(encoding="utf-8"))["records"]
                if r["type"] == "verdict"}
    pairs = [("Картофель подорожал более чем на 10% в октябре 2026 года к сентябрю 2026 года.", "clm_real1329_potato_mom"),
             ("Цена арбуза в марте 2026 года упала на 4% по сравнению с февралем 2026 года.", "clm_real1329_melon_gap")]
    for text, cid in pairs:
        assert cl.check(ct.parse(text, "ru")["fields"])["verdict"]["status"] == recorded[cid]


def test_partial_parse_goes_to_check_as_a_refusal_naming_the_empty_field():
    parsed = ct.parse("Картофель подорожал на 15% за год.", "ru")
    assert parsed["status"] == "partial" and not parsed["ready_for_check"]
    out = cl.check(parsed["fields"])
    assert out["status"] == "refused" and out["refusal_field"] in parsed["unparsed"]


def test_every_ready_case_goes_through_check_without_error():
    n = 0
    for case in CASES + HOLDOUT + HOLDOUT2:
        parsed = ct.parse(case["text"], case["lang"])
        if parsed["ready_for_check"]:
            n += 1
            out = cl.check(parsed["fields"])
            assert out["status"] in ("checked", "refused") and (out["status"] == "checked" or out["refusal_reason"])
    assert n >= 25


# ---------- T-PROOF-3: диапазоны периодов ----------

DIRECTOR = [
    ("ru", "Хлеб подорожал на 15% с января 2025 года по январь 2026 года"),
    ("ru", "С января 2025 года по январь 2026 года хлеб подорожал на 15%"),
    ("ru", "Хлеб подорожал на 15% за год к январю 2026 года"),
    ("uz", "Kartoshka narxi 2025-yil yanvardan 2026-yil yanvargacha 10 foizga oshdi"),
]


@pytest.mark.parametrize("lang,text", DIRECTOR, ids=lambda x: x[:25] if len(x) > 3 else x)
def test_director_range_forms_parse_fully_and_match_the_manual_form(lang, text):
    parsed = ct.parse(text, lang)
    assert parsed["status"] == "parsed" and parsed["unparsed"] == [], parsed["confidence_notes"]
    assert parsed["fields"]["period_a"] == "2026-01" and parsed["fields"]["period_b"] == "2025-01"
    assert any("A — " in n and ("конец" in n or "сдвигом" in n) for n in parsed["confidence_notes"])
    product = parsed["fields"]["product"]
    manual = {"product": product, "period_a": "2026-01", "period_b": "2025-01", "direction": "up",
              "magnitude": 15 if lang == "ru" else 10, "unit": "percent"}
    got, ref = cl.check(parsed["fields"]), cl.check(manual)
    assert got["status"] == "checked" and got["verdict"] == ref["verdict"] and got["recomputed"] == ref["recomputed"]
    assert got["coverage"] == ref["coverage"]


def test_range_end_is_the_current_period_so_growth_has_the_right_sign():
    out = cl.check(ct.parse("Хлеб подорожал на 15% с января 2025 года по январь 2026 года", "ru")["fields"])
    assert out["recomputed"]["value"] > 0                # конец к началу: рост; наоборот был бы минус
    back = cl.check({"product": "Хлеб пшеничный из муки 1-го сорта", "period_a": "2025-01", "period_b": "2026-01",
                     "direction": "up", "magnitude": 15, "unit": "percent"})
    assert back["recomputed"]["value"] < 0


def test_year_less_range_with_a_verb_changed_by_director_decision_t_proof_4():
    out = ct.parse("Капуста подорожала на 14% с сентября по октябрь 2026 года.", "ru")
    assert out["fields"]["period_a"] == "2026-10" and out["fields"]["period_b"] == "2026-09" and "period_a_to" not in out["fields"]


@pytest.mark.parametrize("text,lang", [
    ("Лимоны подорожали на 14% с января 2025 года по настоящее время.", "ru"),
    ("Морковь подорожала на 12% с января 2026 года по январь 2025 года.", "ru"),
    ("Капуста подорожала на 7% за два года к октябрю 2026 года.", "ru"),
    ("Sut narxi 2025-yil yanvaridan hozirgacha 5 foizga oshdi.", "uz"),
    ("Pomidor narxi yanvardan martgacha 12 foizga oshdi.", "uz"),
])
def test_broken_or_unsupported_ranges_stay_unparsed_with_a_reason(text, lang):
    out = ct.parse(text, lang)
    assert {"period_a", "period_b"} <= set(out["unparsed"]) and "period_a" not in out["fields"]
    assert any("периоды" in n or "год" in n for n in out["confidence_notes"])


# ---------- T-PROOF-4: матрица точности (W7-D1), падеж «маем» (W7-D4), диапазон без года у начала ----------

RU_BASE = "Картофель подорожал {q} 10% в октябре 2026 года к сентябрю 2026 года."
RU_LEAST = ["не менее чем на", "не менее на", "не меньше чем на", "не меньше на", "как минимум на", "по меньшей мере на",
            "минимум на", "более чем на", "свыше", "больше чем на"]
RU_MOST = ["менее чем на", "меньше чем на", "не более чем на", "не более на", "не больше чем на", "не больше на",
           "максимум на", "не выше"]
UZ_BASE = "Kartoshka narxi 2026-yil oktyabrida 2026-yil sentyabriga nisbatan {q} oshdi."
UZ_LEAST = ["kamida 10 foizga", "10 foizdan kam emas", "10 foizdan kam boʻlmagan miqdorda", "10 foizdan ortiq"]
UZ_MOST = ["koʻpi bilan 10 foizga", "10 foizdan oshmagan miqdorda", "10 foizdan ortiq emas", "10 foizdan koʻp emas",
           "10 foizdan kam"]


@pytest.mark.parametrize("phrase", RU_LEAST)
def test_qualifier_matrix_ru_at_least(phrase):
    out = ct.parse(RU_BASE.format(q=phrase), "ru")
    assert out["fields"].get("qualifier") == "at_least" and out["fields"]["direction"] == "up", out["spans"]
    assert out["fields"]["magnitude"] == 10 and out["ready_for_check"]


@pytest.mark.parametrize("phrase", RU_MOST)
def test_qualifier_matrix_ru_at_most(phrase):
    out = ct.parse(RU_BASE.format(q=phrase), "ru")
    assert out["fields"].get("qualifier") == "at_most" and out["fields"]["direction"] == "up", out["spans"]
    assert out["fields"]["magnitude"] == 10 and out["ready_for_check"]


@pytest.mark.parametrize("phrase", UZ_LEAST)
def test_qualifier_matrix_uz_at_least(phrase):
    out = ct.parse(UZ_BASE.format(q=phrase), "uz")
    assert out["fields"].get("qualifier") == "at_least" and out["fields"].get("direction") == "up", (out["fields"], out["confidence_notes"])


@pytest.mark.parametrize("phrase", UZ_MOST)
def test_qualifier_matrix_uz_at_most(phrase):
    out = ct.parse(UZ_BASE.format(q=phrase), "uz")
    assert out["fields"].get("qualifier") == "at_most" and out["fields"].get("direction") == "up", (out["fields"], out["confidence_notes"])


def test_qualifier_span_covers_the_whole_phrase_including_the_negation():
    out = ct.parse(RU_BASE.format(q="не менее чем на"), "ru")
    assert out["spans"]["qualifier"]["text"].startswith("не менее")
    d1 = "Цена на яйца в сентябре 2026 года не менее чем на 4% выше, чем в сентябре 2025 года."
    assert ct.parse(d1, "ru")["fields"]["qualifier"] == "at_least"
    assert ct.parse("Яйца подорожали не менее чем на 4% к сентябрю 2025 года.", "ru")["fields"]["qualifier"] == "at_least"


def test_d1_end_to_end_verdict_follows_at_least():
    d1 = "Цена на яйца в сентябре 2026 года не менее чем на 4% выше, чем в сентябре 2025 года."
    got = cl.check(ct.parse(d1, "ru")["fields"])
    manual = cl.check({"product": "Яйца (10 штук)", "period_a": "2026-09", "period_b": "2025-09", "direction": "up",
                       "magnitude": 4, "unit": "percent", "qualifier": "at_least"})
    assert got["verdict"] == manual["verdict"] and got["claim"]["formal"]["operator"] == "ge"


@pytest.mark.parametrize("form", ["по сравнению с маем 2026 года", "в мае 2026 года", "к маю 2026 года", "относительно мая 2026 года"])
def test_may_in_every_case_form(form):
    text = {"по сравнению с маем 2026 года": "Цена огурцов в июне 2026 года выросла на 1200 сум за кг по сравнению с маем 2026 года.",
            "в мае 2026 года": "В мае 2026 года цена огурцов выросла на 5% к апрелю 2026 года.",
            "к маю 2026 года": "Цена огурцов в июне 2026 года выросла на 5% к маю 2026 года.",
            "относительно мая 2026 года": "Цена огурцов в июне 2026 года выросла на 5% относительно мая 2026 года."}[form]
    out = ct.parse(text, "ru")
    assert out["status"] == "parsed", (out["fields"], out["confidence_notes"])
    assert "2026-05" in (out["fields"]["period_a"], out["fields"]["period_b"])


def test_year_less_start_range_with_change_verb_and_magnitude_is_a_change_between_the_ends():
    out = ct.parse("Капуста подорожала на 14% с января по март 2026 года.", "ru")
    assert out["fields"]["period_a"] == "2026-03" and out["fields"]["period_b"] == "2026-01" and "period_a_to" not in out["fields"]
    assert out["status"] == "parsed" and any("год начала взят из конца" in n for n in out["confidence_notes"])
    assert cl.check(out["fields"])["status"] == "checked"
    uz = ct.parse("Kapusta narxi 2026-yil yanvardan martgacha 14 foizga oshdi.", "uz")
    # T-F5-7: в узбекской форме один год на диапазон относится к обоим концам (раньше период оставался пустым)
    assert (uz["fields"]["period_a"], uz["fields"]["period_b"]) == ("2026-03", "2026-01")


def test_range_without_change_verb_keeps_the_old_behaviour():
    out = ct.parse("Цена капусты с января по март 2026 года составляла 5000 сумов.", "ru")
    assert out["fields"]["period_a"] == "2026-01" and out["fields"]["period_a_to"] == "2026-03" and "period_b" not in out["fields"]
    out2 = ct.parse("За октябрь–ноябрь 2026 года капуста подорожала на 5%.", "ru")
    assert out2["fields"]["period_a_to"] == "2026-11" and "period_b" not in out2["fields"]


def test_year_less_range_in_reverse_month_order_is_not_guessed():
    out = ct.parse("Капуста подорожала на 14% с ноября по февраль 2026 года.", "ru")
    assert "period_a" not in out["fields"] and {"period_a", "period_b"} <= set(out["unparsed"])
    assert any("ноября" in n and "февраль" in n for n in out["confidence_notes"])


# --- тексты W7: тот же разбор, что ожидание W7 (кроме T05/U04: W7 признал ошибку ожидания) ---

W7 = json.loads((ROOT / "evidence/w7/mvp/expectations/f5_text.json").read_text(encoding="utf-8"))["cases"]
W7_USED = [c for c in W7 if c["id"] not in ("T05", "U04")]


def test_w7_cases_present():
    assert len(W7) == 20 and len(W7_USED) == 18


@pytest.mark.parametrize("case", W7_USED, ids=lambda c: c["id"])
def test_w7_text_cases_match_w7_expectations(case):
    out = ct.parse(case["text"], case["lang"])
    assert out["fields"] == case["fields"], (out["fields"], out["confidence_notes"])
    assert sorted(out["unparsed"]) == sorted(case["unparsed"])
