"""F7: дело специалиста — сессия настоящих вызовов, экранирование, самодостаточность, детерминизм, отказы."""
from __future__ import annotations

import copy
import json
import re

import pytest

from mc_mvp import blindspot_live, case_file as cf, claims_live, claims_text
from mc_mvp.provenance import ROOT, sha256_file, sha256_obj


@pytest.fixture(scope="module")
def session():
    return cf.demo_session()


@pytest.fixture(scope="module")
def built(session):
    return cf.build(session)


def test_real_session_statuses_cover_f3_f4_f5_f6(session):
    got = {s["fn"]: s["result"]["status"] for s in session}
    assert got["screening_live.run"] == "signal"
    assert got["investigate.run"] in ("ok", "refused")
    assert got["claims_text.parse"] == "parsed" and got["claims_live.check"] == "checked"
    assert got["blindspot_live.plan"] == "plan" and got["econ.note"] == "ok"
    assert session[0]["request"]["input_id"] == "flour_first" and session[0]["result"]["pair"]["pair_id"] == "bread_flour1"
    assert session[1]["request"]["pair_id"] == "bread_flour1"


def test_every_step_carries_function_request_status_numbers_hash_provenance(built, session):
    html, bundle = built
    assert bundle["status"] == "ok" and bundle["step_count"] == len(session) == len(bundle["steps"])
    for step, src in zip(bundle["steps"], session):
        assert step["fn"] == src["fn"] and step["request"] == json.loads(json.dumps(src["request"]))
        assert step["status"] == src["result"]["status"] and step["key_numbers"]
        assert re.fullmatch(r"(sha256:)?[0-9a-f]{64}", step["hash"]) and step["hash_kind"]
        assert re.fullmatch(r"[0-9a-f]{64}", step["result_sha256"]) and step["provenance"]["mvp_version"].startswith("mvp-")
        assert step["provenance"]["core_tag"] == "freeze-core-1.0"
        assert step["title"] in html and step["fn"] in html and step["hash"] in html


def test_key_numbers_are_the_result_fields_they_point_to(built):
    _, bundle = built
    n = 0
    for step in bundle["steps"]:
        for k in step["key_numbers"]:
            cur = step["result"]
            path = k["path"].removeprefix("result.")
            if " (число)" in path:
                continue
            for part in path.split("."):
                cur = cur[part]
            assert cur == k["value"], (step["fn"], k["path"])
            n += 1
    assert n >= 40
    f3 = next(s for s in bundle["steps"] if s["fn"] == "screening_live.run")
    nums = {k["label"]: k["value"] for k in f3["key_numbers"]}
    assert nums["p с поправкой Холма"] == 0.021 and nums["пара"] == "bread_flour1"


def test_hash_prefers_content_hash_then_canonical_sha256():
    r1 = {"status": "ok", "content_hash": "sha256:" + "a" * 64}
    r2 = {"status": "checked", "verdict": {"content_hash": "sha256:" + "b" * 64}}
    r3 = {"status": "ok", "x": 1}
    _, b = cf.build([{"fn": "econ.note", "request": {}, "result": r} for r in (r1, r2, r3)])
    assert [s["hash"] for s in b["steps"]] == ["sha256:" + "a" * 64, "sha256:" + "b" * 64, sha256_obj(r3)]


def test_global_limits_are_the_deduplicated_union_and_disclaimer_is_present(built):
    html, bundle = built
    flat = [x for s in bundle["steps"] for x in s["limits"]]
    assert bundle["limits"] == list(dict.fromkeys(flat)) and len(bundle["limits"]) < len(flat) + 1
    assert len(set(bundle["limits"])) == len(bundle["limits"])
    assert "не правовая квалификация; сигнал — не доказательство нарушения" in html.casefold()
    assert bundle["disclaimer"].casefold().startswith("не правовая квалификация")
    assert html.count(cf.DISCLAIMER) >= 2


def test_limits_repeated_across_steps_appear_once():
    res = {"status": "ok", "limits": ["общее ограничение", "ещё одно"]}
    _, b = cf.build([{"fn": "econ.note", "request": {}, "result": res}, {"fn": "econ.note", "request": {"a": 1}, "result": dict(res)}])
    assert b["limits"] == ["общее ограничение", "ещё одно"]


# ---------- HTML ----------

def test_html_escapes_script_in_claim_text_and_everywhere():
    evil = "<script>alert(1)</script> Картофель подорожал на 10% в октябре 2026 года к сентябрю 2026 года."
    parsed = claims_text.parse(evil, "ru")
    result = {**claims_live.check(parsed["fields"]), "note": "<img src=x onerror=alert(2)>"}
    session = [{"fn": "claims_text.parse", "request": {"text": evil, "lang": "ru"}, "result": parsed},
               {"fn": "claims_live.check", "request": {**parsed["fields"], "product": "<script>1</script>"}, "result": result},
               {"fn": "econ.note", "request": {"pair_id": "\"><script>x</script>"}, "result": {"status": "ok", "limits": ["<mark>x</mark>"],
                                                                                              "provenance": {"mvp_version": "<blink>", "core_tag": "&", "inputs": {"<marquee>": {"path": "<textarea>", "sha256": "\"onload=1"}}}}}]
    html, bundle = cf.build(session)
    assert bundle["status"] == "ok"
    low = html.lower()
    for tag in ("<script", "<img", "<mark>", "<blink>", "<marquee>", "<textarea>"):
        assert tag not in low, tag
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;img src=x onerror=alert(2)&gt;" not in html or "<img" not in low      # результат шага не выводится как разметка
    assert "&lt;mark&gt;x&lt;/mark&gt;" in html and "&lt;marquee&gt;" in html and "&quot;onload=1" in html
    assert "&lt;textarea&gt;" in html and "&lt;blink&gt;" in html                      # чужие теги — только текст
    # в пакете значения хранятся как есть (JSON), экранирование — только в HTML
    assert bundle["steps"][0]["request"]["text"] == evil


def test_html_is_self_contained_and_printable(built):
    html, _ = built
    low = html.lower()
    for banned in ("<script", "<link", "<img", "<iframe", "<object", "<embed", "@import", "url(", " src=", "<video", "<audio", "<form"):
        assert banned not in low, banned
    assert all(h.startswith("#") for h in re.findall(r'href="([^"]*)"', html))
    assert "@media print" in html and html.startswith("<!DOCTYPE html>") and 'charset="utf-8"' in html
    assert "<title>" in html and html.rstrip().endswith("</html>")


def test_refused_steps_are_rendered_with_their_status():
    real = {"claimed_share": 0.2, "unflagged_records": 9500, "flagged_positive": 100, "data_kind": "real", "family_size": 2, "alpha": 0.05}
    res = blindspot_live.check(real)
    html, b = cf.build([{"fn": "blindspot_live.check", "request": real, "result": res}])
    assert b["steps"][0]["status"] == res["status"] and res["status"] in html
    assert b["steps"][0]["key_numbers"]


# ---------- пакет ----------

def test_bundle_is_deterministic_and_self_hashed(session):
    html1, b1 = cf.build(session)
    html2, b2 = cf.build(copy.deepcopy(session))
    assert html1 == html2 and b1 == b2 and b1["bundle_sha256"] == b2["bundle_sha256"]
    body = {k: v for k, v in b1.items() if k != "bundle_sha256"}
    assert sha256_obj(body) == b1["bundle_sha256"]
    assert json.dumps(b1, sort_keys=True) == json.dumps(b2, sort_keys=True)
    assert b1["builder_sha256"] == sha256_file(ROOT / "mc_mvp/cf.py".replace("cf", "case_file"))


def test_key_order_in_the_session_does_not_change_the_hash(session):
    reordered = [{"result": json.loads(json.dumps(s["result"])), "request": dict(reversed(list(s["request"].items()))), "fn": s["fn"]}
                 for s in session]
    assert cf.build(reordered)[1]["bundle_sha256"] == cf.build(session)[1]["bundle_sha256"]


def test_changing_one_number_changes_the_hash(session):
    other = copy.deepcopy(session)
    other[0]["result"]["p_adjusted"] = 0.5
    assert cf.build(other)[1]["bundle_sha256"] != cf.build(session)[1]["bundle_sha256"]


def test_build_does_not_mutate_the_session_and_has_no_time(session):
    before = json.dumps(session, sort_keys=True, ensure_ascii=False)
    _, b = cf.build(session)
    assert json.dumps(session, sort_keys=True, ensure_ascii=False) == before
    own = {k: v for k, v in b.items() if k != "steps"}                    # время сборки — не поле дела; поля результатов функций не трогаем
    assert not re.search(r'"(generated_at|built_at|created_at|timestamp)"', json.dumps(own))
    assert all(set(st) == {"index", "fn", "title", "request", "status", "key_numbers", "hash", "hash_kind", "result_sha256",
                           "provenance", "limits", "result"} for st in b["steps"])


# ---------- отказы ----------

@pytest.mark.parametrize("bad,why", [
    ([{"fn": "weather.get", "request": {}, "result": {}}], "неизвестная функция"),
    ([{"fn": "", "request": {}, "result": {}}], "неизвестная функция"),
    ([{"request": {}, "result": {}}], "неизвестная функция"),
    ([{"fn": "econ.note", "request": [], "result": {}}], "словарями"),
    ([{"fn": "econ.note", "request": {}, "result": "x"}], "словарями"),
    (["econ.note"], "словарь"),
    ([], "непустой"), (None, "непустой"), ("x", "непустой"), ({}, "непустой"),
    ([{"fn": "econ.note", "request": {}, "result": {"x": float("nan")}}], "нечислов"),
    ([{"fn": "econ.note", "request": {}, "result": {"x": object()}}], "не сериализуется"),
])
def test_bad_session_is_a_refusal_not_an_exception(bad, why):
    html, bundle = cf.build(bad)
    assert html == "" and bundle["status"] == "refused" and why in bundle["refusal_reason"]


def test_refusal_names_the_step_and_does_not_hide_good_steps():
    good = {"fn": "econ.note", "request": {}, "result": {"status": "ok"}}
    html, bundle = cf.build([good, good, {"fn": "nope", "request": {}, "result": {}}])
    assert bundle["step_index"] == 2 and "шаг 2" in bundle["refusal_reason"] and html == ""


def test_too_many_steps_refused():
    good = {"fn": "econ.note", "request": {}, "result": {"status": "ok"}}
    assert cf.build([good] * (cf.MAX_STEPS + 1))[1]["status"] == "refused"
    assert cf.build([good] * cf.MAX_STEPS)[1]["status"] == "ok"


def test_every_known_function_is_accepted_with_minimal_result():
    for fn in cf.FUNCTIONS:
        html, b = cf.build([{"fn": fn, "request": {}, "result": {"status": "ok"}}])
        assert b["status"] == "ok" and html


# ---------- W7-D12: функция неподходящего типа — отказ, не исключение ----------

@pytest.mark.parametrize("fn", [["econ.note"], {"a": 1}, ("econ.note",), 5, 1.5, True, None, b"econ.note", {"econ.note"}])
def test_non_string_fn_is_a_refusal_with_step_index(fn):
    html, bundle = cf.build([{"fn": fn, "request": {}, "result": {}}])
    assert html == "" and bundle["status"] == "refused" and bundle["step_index"] == 0
    assert "неизвестная функция" in bundle["refusal_reason"]
    html2, bundle2 = cf.build([{"fn": "econ.note", "request": {}, "result": {"status": "ok"}}, {"fn": fn, "request": {}, "result": {}}])
    assert html2 == "" and bundle2["step_index"] == 1 and "шаг 1" in bundle2["refusal_reason"]


# ---------- W7-D13: вход «наблюдения» без хеша показан как «не читался» ----------

def test_case_shows_unread_input_as_not_read_not_as_an_empty_cell():
    from mc_mvp import investigate
    res = investigate.run("no_such_pair", "2021-10", "2022-10", [])
    html, bundle = cf.build([{"fn": "investigate.run", "request": {"pair_id": "no_such_pair"}, "result": res}])
    assert bundle["status"] == "ok"
    assert "<td>не читался: отказ раньше, чем функция открыла наблюдения</td>" in html    # пояснение в отдельной колонке
    prov = bundle["steps"][0]["provenance"]["inputs"]["observations"]
    assert prov["sha256"] is None and prov["read"] is False
