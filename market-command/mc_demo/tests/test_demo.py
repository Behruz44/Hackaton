"""Тесты рабочего места: сервер, белый список, живой пересчёт, сверка чисел экранов, отсутствие внешних адресов."""
from __future__ import annotations

import ast
import base64
import hashlib
import html
import json
import os
import re
import socket
import sys
from pathlib import Path

import pytest

from mc_demo import check
from mc_demo.cases import ROOT, Case, CaseError, Rejected, dump_input, load_cases
from mc_demo.i18n import LANGS, ROLES_UZ, S, tr
from mc_demo.monitor import Monitor, MonitorError
from mc_demo.offline import interfaces
from mc_demo.offline import run as offline_run
from mc_demo.pipeline import run_variant
from mc_demo.serve import HOST, main, make_server, respond
from mc_demo.views import SCREENS, State
from mc_report.report import INPUT_ROLES, View

RU = tr("ru")
PACKAGE = ROOT / "mc_demo"


def view(state, target: str) -> str:
    code, _, body, _ = respond(state, target)
    assert code == 200, (target, code)
    return body


# ---------- словарь интерфейса ----------

def test_dictionary_is_complete_in_both_languages_and_has_no_digits():
    result = check.check_i18n()
    assert result["incomplete_or_with_digits"] == []
    assert result["languages"] == ["ru", "uz"] and result["keys"] == len(S)
    for function, roles in INPUT_ROLES.items():   # роли входов расчётов переведены
        assert all(r in ROLES_UZ for r in roles), function


def test_every_screen_has_a_title_in_the_dictionary():
    assert all(f"nav_{s}" in S for s in SCREENS)


# ---------- случаи и белый список ----------

def test_case_input_file_equals_generated_base_input(state):
    for case in state.cases.values():
        assert (case.folder / "input.json").read_text(encoding="utf-8") == dump_input(case.base_input())


def test_selection_fills_base_values_and_rejects_everything_else(state):
    case = state.cases["conduct"]
    base = case.selection({})
    assert base == {k: v[0] for k, v in case.controls().items()}
    assert case.selection({"budget": "small"})["budget"] == "small"
    for bad in ({"budget": "999"}, {"budget": ""}, {"path": "/etc/passwd"}, {"av.msr_retail_price": "unavailable"},
                {"obs": "{\"upstream_cost\": [1, 2]}"}, {"noise": "none; rm -rf"}):
        with pytest.raises(Rejected):
            case.selection(bad)


def test_requests_outside_whitelist_are_rejected(state):
    result = check.check_whitelist(state)
    assert result["unexpected"] == []
    assert result["rejected_with_400"] >= 12 and result["not_found_with_404"] >= 5


def test_case_description_with_digits_is_refused(tmp_path):
    src = ROOT / "demo" / "cases" / "conduct" / "case.json"
    doc = json.loads(src.read_text(encoding="utf-8"))
    doc["title"]["ru"] = "Цена выросла на 25 процентов"
    folder = tmp_path / "bad"
    folder.mkdir()
    (folder / "case.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(CaseError):
        Case(folder)


# ---------- живой пересчёт ----------

def test_every_single_change_gives_a_bundle_passing_both_checkers(state):
    for case in state.cases.values():
        for sel in check.single_changes(case):
            r = run_variant(case, case.selection(sel))
            assert r.ok, (sel, r.stage, r.error, r.contracts[:2], r.verify[:2])


def test_every_combination_gives_a_bundle_passing_both_checkers(state):
    """Все сочетания значений из списков случая. MC_DEMO_SAMPLE=N оставляет каждый N-й вариант (быстрый прогон)."""
    step = max(int(os.environ.get("MC_DEMO_SAMPLE", "1")), 1)
    result = check.check_variants(state, step)
    for case_id, r in result.items():
        assert r["failures"] == [], (case_id, r["failures"][:2])
        assert r["passed_both_checkers"] == r["variants_checked"] >= r["variants_total"] // step
        total = sum(len(w) for w in state.real.windows.values()) if case_id == "real" \
            else len(check.all_selections(state.cases[case_id]))
        assert step > 1 or r["variants_checked"] == r["variants_total"] == total
    assert set(result) == {"real", *state.cases} and result["real"]["variants_total"] == 334


# сочетание, при котором ни при каком исходе оставшихся измерений ответ не определён (R7)
UNATTAINABLE = {"av.msr_upstream_cost": "requires_request", "obs": "volume_margin_flat"}


def test_declared_variants_reach_result_refusals_and_alarm(state):
    case = state.cases["conduct"]
    seen = {}
    for sel in [*check.single_changes(case), UNATTAINABLE]:
        v = View(run_variant(case, case.selection(sel)).bundle)
        seen[(v.live[0]["status"], v.stop)] = sel
    assert ("non_identifiable", "non_identifiable") in seen      # ответ недостижим: правило R7 редакции 0.3.0
    assert ("resolved_within_limits", "protocol_complete") in seen
    assert ("insufficient_evidence", "budget_exhausted") in seen
    assert ("insufficient_evidence", "noise_limited") in seen
    assert ("non_identifiable", "data_unavailable") in seen
    assert ("model_rejected", "model_rejected") in seen


def test_changed_input_changes_the_verdict_on_screen(state):
    base = view(state, "/view/investigation?case=conduct")
    request = view(state, "/view/investigation?case=conduct&av.msr_sales_volume=requires_request")
    unattainable = view(state, "/view/investigation?case=conduct&av.msr_upstream_cost=requires_request&obs=volume_margin_flat")
    alarm = view(state, "/view/investigation?case=conduct&obs=volume_margin_flat")
    ok_line = f"{RU('verified')}: {RU('ok')}"
    assert RU("v_resolved_within_limits") in base and ok_line in base and RU("synthetic") in base
    assert RU("v_non_identifiable_data_unavailable") in request and ok_line in request
    assert RU("v_non_identifiable_non_identifiable") in unattainable and ok_line in unattainable
    assert RU("v_model_rejected") in alarm and ok_line in alarm
    # два отказа «не идентифицируется» названы по-разному; проект запроса есть только там, где есть что запросить
    assert RU("v_non_identifiable_non_identifiable") not in request
    assert RU("req_title") in request and RU("next_unattainable") not in request
    assert RU("next_unattainable") in unattainable and RU("req_title") not in unattainable
    assert RU("req_title") not in base and RU("req_title") not in alarm


def test_core_is_called_for_every_request(state, monkeypatch):
    """Ответы не записаны заранее: каждый запрос экрана доходит до ядра."""
    import mc_demo.pipeline as pipeline
    calls = []
    real = pipeline.run_case
    monkeypatch.setattr(pipeline, "run_case", lambda doc, **kw: calls.append(doc["case"]["budget"]) or real(doc, **kw))
    view(state, "/view/investigation?case=conduct&budget=small")
    view(state, "/view/investigation?case=conduct&budget=small")
    assert len(calls) == 2 and all(c["amount"] == 2.0 for c in calls)


def test_checker_refusal_is_shown_as_refusal(state, monkeypatch):
    import mc_demo.pipeline as pipeline
    monkeypatch.setattr(pipeline, "_check", lambda bundle: (["нарушение контракта"], []))
    body = view(state, "/view/investigation")
    assert f"{RU('verified')}: {RU('refused')}" in body and "нарушение контракта" in body


def test_core_failure_is_shown_without_bundle(state, monkeypatch):
    import mc_demo.pipeline as pipeline

    def broken(doc, **kw):
        raise ValueError("вход отклонён, код 17")

    monkeypatch.setattr(pipeline, "run_case", broken)
    body = view(state, "/view/investigation")
    assert RU("pipeline_failed") in body and RU("stage_core") in body
    assert "17" not in re.sub(r"<[^>]+>", "", body)   # цифры сообщения без источника не показываются


# ---------- реальные случаи ----------

def windows_by_stop(state) -> dict[str, dict]:
    """Самое свежее окно первой пары для каждого условия остановки."""
    real, found = state.real, {}
    pair = next(iter(real.windows))
    for t1 in reversed(real.windows[pair]):
        stop = View(run_variant(real, {"pair": pair, "t1": t1}).bundle).stop
        found.setdefault(stop, {"pair": pair, "t1": t1})
    return found


def test_default_investigation_is_the_latest_window_of_the_first_real_pair(state):
    real = state.real
    first = next(iter(real.windows))
    assert state.default_case == "real" and real.selection({}) == {"pair": first, "t1": real.windows[first][-1]}
    assert list(real.windows) == [p["id"] for p in real.config["pairs"]]      # объявленный порядок, без отбора
    assert sum(len(w) for w in real.windows.values()) == 334
    body = view(state, "/view/investigation")
    assert f'data-v="{first}" data-drop="t1"' in body and RU("real_all_windows") in body
    assert body.count('data-param="t1"') == len(real.windows[first])


def test_real_case_notes_come_first_and_screen_order_is_signal_hypotheses_limits_needs(state):
    cfg = state.real.config
    for lang in LANGS:
        body = view(state, f"/view/investigation?lang={lang}")
        t = tr(lang)
        notes = body.index('class="panel realnotes"')
        order = [body.index(f"</span><h2>{html.escape(t(k))}") for k in
                 ("real_signal_title", "real_hyps_title", "real_limits_title", "real_needs_title")]
        assert notes < order[0] and order == sorted(order)
        assert html.escape(t("real_badge")) in body[notes:order[0]] and html.escape(t("synthetic")) not in body
        for key in ("proxy_note", "noise_note", "honest_note", "source"):
            assert html.escape(cfg[key]) in body, key      # дословно из real_pairs.json
        for key in ("real_proxy", "real_noise", "real_honest", "real_no_cause", "real_method"):
            assert html.escape(t(key)) in body[notes:order[0]], key
        for key in ("w7_overlap", "w7_nominal", "w7_base", "w7_mapping", "real_signal_note", "real_no_conclusion"):
            assert html.escape(t(key)) in body, key        # замечания независимой проверки стоят на экране
        assert 'class="hero ' not in body                  # крупного итога-вывода на реальных данных нет


def test_no_definite_conclusion_wording_on_any_real_window_sample(state):
    """Решение владельца: определённый вывод на реальных данных не показывается ни в каком окне выборки."""
    banned = [RU("v_resolved_within_limits"), RU("v_supported_within_limits"), RU("kind_result")]
    for pair, months in state.real.windows.items():
        for t1 in (months[0], months[len(months) // 2], months[-1]):
            body = view(state, f"/view/investigation?pair={pair}&t1={t1}")
            answers = [a["text"] for q in run_variant(state.real, {"pair": pair, "t1": t1}).bundle["case"]["questions"]
                       for a in q["answers"]]
            head = body[:body.index(html.escape(RU("real_hyps_title")))]
            assert not any(x in body for x in banned), (pair, t1)
            assert not any(html.escape(x) in head for x in answers), (pair, t1)   # ответы названы только у гипотез


def mutated_real(state, change):
    """Пакет реального окна, изменённый так, как его запишет ядро по контрактам новой редакции."""
    import copy
    from mc_demo.pipeline import Checked
    sel = state.real.selection({})
    bundle = copy.deepcopy(run_variant(state.real, sel).bundle)
    change(bundle)
    return sel, Checked(bundle)


def render_real(state, sel, checked, lang="ru"):
    from mc_demo.render import Ctx
    from mc_demo.verdicts import real_main
    from mc_demo.views import DemoView
    pair = state.real.pairs[sel["pair"]]
    ctx = Ctx(lang, DemoView(checked.bundle, names=(pair["product"], pair["input"])))
    return real_main(state, ctx, state.real, sel, checked)


def test_proxy_limited_is_explained_in_both_languages(state):
    def change(bundle):
        for r in bundle["records"]:
            if r["type"] == "measurement" and r["variable"] == "upstream_cost":
                r["indicator"] = "proxy"
            if r["type"] == "verdict":
                r.update(status="insufficient_evidence", answer=None, measurements_that_would_identify=[],
                         what_would_suffice={"description": "нужны прямые измерения", "measurement_ids": ["msr_upstream_cost"],
                                             "required_n": None, "required_n_calculation_id": None})
        for j in bundle["journal"]:
            if j["action"] == "stopped":
                j["stop_condition"] = "proxy_limited"

    sel, checked = mutated_real(state, change)
    for lang in LANGS:
        t = tr(lang)
        body = render_real(state, sel, checked, lang)
        for key in ("stop_proxy_limited", "need_proxy", "proxy_mark", "need_upstream_cost", "real_no_conclusion"):
            assert html.escape(t(key)) in body, (lang, key)
        assert "proxy_<wbr>limited" in body and html.escape(t("next_unattainable")) not in body


def test_definite_answer_in_a_real_record_is_not_shown_as_a_conclusion(state):
    def change(bundle):
        for r in bundle["records"]:
            if r["type"] == "verdict":
                r.update(status="resolved_within_limits", answer="conduct_changed", what_would_suffice=None,
                         measurements_that_would_identify=[], blocking_reason=None)
        for j in bundle["journal"]:
            if j["action"] == "stopped":
                j["stop_condition"] = "protocol_complete"

    sel, checked = mutated_real(state, change)
    body = render_real(state, sel, checked)
    assert html.escape(RU("real_withheld")) in body
    assert RU("v_resolved_within_limits") not in body and "conduct_<wbr>changed" not in body.split(RU("real_hyps_title"))[0]
    limits = body[body.index(html.escape(RU("real_limits_title"))):body.index(html.escape(RU("real_needs_title")))]
    assert "Поведение продавцов изменилось" not in limits and RU("step_verdict") not in body


def test_real_windows_end_in_proxy_or_noise_limits_and_needs_list_is_the_verdict_list(state, sources):
    found = windows_by_stop(state)
    assert {"proxy_limited", "noise_limited"} <= set(found)          # определённого ответа на реальных окнах нет
    assert not {"protocol_complete"} & set(found)

    def page(sel):
        return view(state, "/view/investigation?" + "&".join(f"{k}={v}" for k, v in sel.items()))
    for stop in ("proxy_limited", "noise_limited"):
        body, sel = page(found[stop]), found[stop]
        assert RU("stop_" + stop) in body and RU("need_proxy") in body and RU("real_needs_note") in body
        bundle = run_variant(state.real, sel).bundle
        verdict = View(bundle).live[0]
        assert verdict["status"] == "insufficient_evidence" and verdict["answer"] is None
        needs = body[body.index(html.escape(RU("real_needs_title"))):]
        for mid in verdict["what_would_suffice"]["measurement_ids"]:   # список нужных данных — в точности из записи вердикта
            assert mid.replace("_", "_<wbr>") in needs
            variable = next(r["variable"] for r in bundle["records"] if r["id"] == mid)
            assert html.escape(RU("need_" + variable)) in needs
        assert html.escape(RU("need_proxy_row")) in needs             # заместитель не выдаётся за открытые данные
        assert check.check_fragment(body, check.bundles_for(state, "investigation", sel), sources)["problems"] == []


def test_months_and_period_labels_in_measurement_descriptions_are_readable(state):
    real = view(state, "/view/investigation")
    t1 = state.real.selection({})["t1"]
    assert f"<time>{t1}</time>" in real and f"<time>{int(t1[:4]) - 1}{t1[4:]}</time>" in real
    synthetic = view(state, "/view/investigation?case=conduct")
    assert '<span class="lbl">t0</span>' in synthetic and '<span class="lbl">t1</span>' in synthetic
    for body in (real, synthetic):   # обозначения периодов и месяцы в описаниях измерений больше не скрываются
        assert 't<span class="mask">' not in body and '<span class="mask">⟨дата' not in body
    assert '<code class="lit">Хлеб пшеничный из муки 1-го сорта</code>' in real


def test_windows_summary_is_shown_only_when_the_file_exists(state, monkeypatch):
    real = state.real
    body = view(state, "/view/investigation")
    if real.windows_source is None:
        assert RU("win_title") not in body
        return
    doc = real.windows_source["doc"]
    assert RU("win_title") in body and f'data-src="json:windows:windows"' in body
    assert len(set(re.findall(r'data-src="(json:windows:by_status\.\d+\.windows)"', body))) == len(doc["by_status"])
    assert doc["windows"] == sum(len(w) for w in real.windows.values())
    monkeypatch.setattr(real, "windows_source", None)
    assert RU("win_title") not in view(state, "/view/investigation")


def test_checker_notices_a_source_file_changed_after_the_server_read_it(state, sources, monkeypatch):
    """Сервер читает файлы при запуске. Если файл потом переписали, хеш на экране устарел — проверка это видит."""
    src = state.real.windows_source
    if src is None:
        pytest.skip("сводки по окнам нет")
    stale = "ab" * 32   # не нули: строка из нулей — начальный хеш цепочки журнала, она есть в любом пакете
    monkeypatch.setitem(src, "sha256", stale)
    body = view(state, "/view/investigation")
    problems = check.check_fragment(body, check.bundles_for(state, "investigation", {}), sources)["problems"]
    assert any("код не из известных строк" in x and stale in x for x in problems)


def test_limits_screen_says_how_often_an_answer_is_reachable(state):
    body = view(state, "/view/limits")
    from mc_demo.views import MODEL_FILE
    model = json.loads((ROOT / MODEL_FILE).read_text(encoding="utf-8"))   # числа — из файла, а не из теста
    summary = model["structure"]["summary"]
    for path, value in (("structure.summary.combinations", summary["combinations"]),
                        ("structure.summary.determinate", summary["determinate"]),
                        ("structure.summary.by_answer.conduct_changed", summary["by_answer"]["conduct_changed"]),
                        ("structure.summary.by_answer.conduct_unchanged", summary["by_answer"]["conduct_unchanged"]),
                        ("model.hypotheses", model["model"]["hypotheses"])):
        assert re.search(rf'data-src="json:w3:{re.escape(path)}" data-o="[a-z]\d+">{value}<', body), path
    assert RU("mod_title") in body and html.escape(RU("mod_note")) in body


# ---------- числа экранов и источники ----------

@pytest.mark.parametrize("screen", SCREENS)
@pytest.mark.parametrize("lang", LANGS)
def test_numbers_on_screen_match_their_sources(state, sources, screen, lang):
    body = view(state, f"/view/{screen}?lang={lang}")
    result = check.check_fragment(body, check.bundles_for(state, screen, {"lang": lang}),
                                  check.sources_for(state, screen, {"lang": lang}, sources))
    assert result["problems"] == []
    assert result["numbers"] > 0 or screen == "journal"
    assert 'class="origins"' in body or screen == "journal"


def test_every_number_has_an_origin_block(state):
    """У числа либо блок «откуда» во фрагменте, либо имя набора записей, блок которого сервер отдаёт по запросу."""
    for screen in SCREENS:
        body = view(state, f"/view/{screen}")
        keys = {k for group in re.findall(r'data-o="([^"]*)"', body) for k in group.split(";")}
        blocks = set(re.findall(r'<div class="origin" id="([a-z]\w*\d+)">', body))
        assert keys <= blocks and "" not in keys, screen
        numbers = len(re.findall(r'class="num[ "]', body))
        assert numbers == len(re.findall(r'data-o="', body)) + len(re.findall(r'data-lazy="w1"', body)), screen


def test_index_number_leads_to_the_calculation_record_and_its_inputs(state, sources):
    m = state.monitor
    row = m.index[-1]
    body = view(state, "/view/monitor")
    assert f'data-src="{row["calc"]}" data-lazy="w1"' in body
    origin = view(state, f"/origin?set=w1&id={row['calc']}")
    record = m.records[row["calc"]]
    assert "jevons_<wbr>index" in origin and record["content_hash"] in origin
    assert all(x.replace("_", "_<wbr>") in origin for x in record["inputs"][:6]) and origin.count("<li>") == len(record["inputs"])
    assert check.check_fragment(origin, [m.handoff], sources)["problems"] == []
    first = view(state, f"/origin?set=w1&id={record['inputs'][0]}&lang=uz")
    assert "sha256:870ecff6" in first and check.check_fragment(first, [m.handoff], sources)["problems"] == []


def test_checker_detects_a_changed_number_a_stray_digit_and_unknown_strings(state, sources):
    body = view(state, "/view/proof")
    bundles = check.bundles_for(state, "proof", {})
    assert state.static.bundle in bundles
    assert check.check_fragment(body, bundles, sources)["problems"] == []
    shown = re.search(r'data-src="calc_price_rise" data-o="[^"]*">([^<]+)<', body)
    assert shown is not None
    changed = body.replace(shown.group(0), shown.group(0).replace(">" + shown.group(1), ">26"), 1)
    assert any("не то значение" in x for x in check.check_fragment(changed, bundles, sources)["problems"])
    assert any("без источника" in x for x in check.check_fragment(body + "<p>рост на 12 процентов</p>", bundles,
                                                                 sources)["problems"])
    assert any("код" in x for x in check.check_fragment(body + "<code>obs_made_up</code>", bundles, sources)["problems"])
    assert any("дата" in x for x in check.check_fragment(body + "<time>2031-01-01</time>", bundles, sources)["problems"])
    missing = body.replace('data-src="calc_price_rise"', 'data-src="calc_absent"', 1)
    assert check.check_fragment(missing, bundles, sources)["problems"]


def test_file_and_json_sources_are_resolved_from_disk(state, sources):
    cell = state.monitor.index[0]["value"]
    assert sources.value(cell.tag) == (cell.value, None)
    assert sources.value("csv:index:1:3")[1] and sources.value("csv:index:999:3")[1]
    assert sources.value("csv:secrets:2:3")[1] and sources.value("csv:index:2:99")[1]
    assert sources.value("csv:index:2:1")[1]   # период — не число
    # ожидаемое значение читается из файла оценщика: число чужого потока в тесте не зашивается
    quality = json.loads((ROOT / "evidence/w2/open_large_core_0_4_0.json").read_text(encoding="utf-8"))
    assert sources.value("json:w2:report.overall.coverage.numerator") == (
        quality["report"]["overall"]["coverage"]["numerator"], None)
    assert sources.value("json:w2:report.overall.absent")[1] and sources.value("json:other:alpha")[1]
    assert sources.value("json:case-conduct:controls.budget.0.amount") == (15.0, None)
    assert sources.value("json:audit:counts.series") == (42, None)
    from mc_demo.views import MODEL_FILE
    model = json.loads((ROOT / MODEL_FILE).read_text(encoding="utf-8"))   # число — из файла, а не из теста
    assert sources.value("json:w3:structure.summary.determinate") == (model["structure"]["summary"]["determinate"], None)
    assert sources.value("json:pairs:noise_halfwidth_percent") == (1.0, None)


def test_limits_screen_opens_with_the_closed_final_evaluation_and_its_fail(state, sources):
    """Первый блок экрана — закрытая финальная оценка: итог и критерии из файла решения W2, строки «сообщается
    всегда» — из отчёта; открытые наборы ниже и подписаны «до заморозки». Числа теста берутся из файлов."""
    from mc_demo.views import FINAL_DECISION_FILE, FINAL_REPORT_FILE
    decision = json.loads((ROOT / FINAL_DECISION_FILE).read_text(encoding="utf-8"))
    report = json.loads((ROOT / FINAL_REPORT_FILE).read_text(encoding="utf-8"))
    for lang in LANGS:
        t = tr(lang)
        body = view(state, f"/view/limits?lang={lang}")
        final = body[:body.index(html.escape(t("lim_quality")))]
        # design: the page header (title and lead) comes first, then the fragment opens with the final evaluation
        head, frag = final.split('<div class="frag" data-screen="limits"', 1)
        assert head.startswith('<header class="ph">')
        assert html.escape(t("fin_title")) in frag
        assert f'<div class="hero alarm">' in final and f'<div class="status">{decision["overall_protocol"]}</div>' in final
        assert decision["overall_protocol"] == "FAIL"   # если файл изменится, тест скажет об этом, а не экран
        for i, c in enumerate(decision["criteria"]):
            assert html.escape(t("fc_" + c["id"])) in final
            assert f'data-src="json:w2d:criteria.{i}.threshold"' in final
            assert f'<strong>{c["result"]}</strong>' in final
        failed = [i for i, c in enumerate(decision["criteria"]) if c["result"] == "FAIL"]
        assert final.count('<tr class="fin-fail">') == len(failed) == len(decision["failed"])
        for key in ("noise=0", "noise=1", "noise=2", "overall"):
            path = f"report_strict.{key}.refusal_at_resolvable_noise_free.share"
            assert f'data-src="json:w2r:{path}.numerator"' in final, key
            assert sources.value(f"json:w2r:{path}.numerator")[0] == report["report_strict"][key][
                "refusal_at_resolvable_noise_free"]["share"]["numerator"]
        for flag in ("true", "false"):
            assert f'data-src="json:w2r:report_strict.overall.missed_alarm_by_alarm_detectable.{flag}.denominator"' in final
        assert f'<time>{report["date"][8:10]}.{report["date"][5:7]}.{report["date"][:4]}</time>' in final
        sources_in_final = re.findall(r'data-src="([^"]+)"', final)
        assert sources_in_final and all(x.startswith(("json:w2d:", "json:w2r:")) for x in sources_in_final)
        assert body.index(html.escape(t("fin_title"))) < body.index(html.escape(t("q_plaque")))
    i = next(i for i, c in enumerate(decision["criteria"]) if c["id"] == "core_out_of_family_missed_alarm")
    claims = view(state, "/view/limits")
    claims = claims[claims.index(html.escape(RU("lim_not"))):]
    claims = claims[:claims.index("</ul>")]
    assert f'data-src="json:w2d:criteria.{i}.values.0.numerator" data-o="n0">' \
           f'{decision["criteria"][i]["values"][0]["numerator"]}<' in claims
    assert RU("q_plaque") == "Открытые наборы, до заморозки."


def test_quality_numbers_come_with_numerator_denominator_and_bound(state):
    body = view(state, "/view/limits")
    for field in ("numerator", "denominator", "value", "upper_95"):
        assert f'data-src="json:w2:report.overall.wrong_among_determinate.{field}"' in body
    assert RU("q_note") in body and RU("lim_guilt") in body and RU("lim_synthetic") in body


def test_journal_screen_says_the_journal_is_reconstructed(state):
    body = view(state, "/view/journal?case=conduct")
    assert RU("jr_restored") in body
    live = run_variant(state.cases["conduct"], state.cases["conduct"].selection({})).bundle
    for bundle in (live, state.static.bundle):
        assert all(j["entry_hash"] in body for j in bundle["journal"])


def test_claim_screens_show_both_runs_and_preconditions(state):
    blind = view(state, "/view/blindspot")
    proof = view(state, "/view/proof")
    assert "vrd_detector_fnr_r2" in blind.replace("<wbr>", "") and RU("run_earlier") in blind
    assert RU("v_supported_within_limits") in blind and RU("v_insufficient_evidence") in blind
    assert RU("preconditions") in blind and RU("ps_declared") in blind and RU("limits") in blind
    assert "vrd_price_rise" in proof.replace("<wbr>", "") and RU("v_supported_within_limits") in proof


# ---------- мониторинг ----------

def test_real_source_mark_and_index_limits_are_on_the_monitoring_screen(state):
    m = state.monitor
    assert m.kind == "statcom" and state.monitor_fallback is None
    for lang in LANGS:
        body = view(state, f"/view/monitor?lang={lang}")
        t = tr(lang)
        assert t("synthetic") not in body and html.escape(t("real_badge")) in body and html.escape(t("mon_publisher")) in body
        assert "siat.stat.uz, набор 1329" in body and "<time>2026-11-25T18:20:00Z</time>" in body
        assert "sha256:870ecff6c7efc86d8687b37c651cbb4a41fb6b3d11fb2ad40eececf7111e251e" in body
        for key in ("idx_not_cpi", "idx_no_weights", "idx_stores_only", "idx_republic_avg", "idx_feed"):
            assert html.escape(t(key)) in body
        assert all("sha256:" + m.files[k]["sha256"] in body for k in ("index", "prices", "audit"))


def test_audit_block_shows_only_facts_of_the_audit_file(state):
    body = view(state, "/view/monitor")
    audit = json.loads((ROOT / "evidence" / "w1" / "data_audit_1329.json").read_text(encoding="utf-8"))
    expected = {"counts.series": 42, "counts.points": 2797, "counts.grid_cells": 2940, "counts.absent_cells": 143,
                "alphabets.cyrillic_letter_in_period_keys.count": 12, "counts.jumps": 274}
    for path, value in expected.items():
        x = audit
        for part in path.split("."):
            x = x[part]
        assert x == value   # если аудит пересчитают, тест напомнит свериться с экраном
        assert re.search(rf'data-src="json:audit:{re.escape(path)}" data-o="[a-z]\d+">{value}<', body), path
    assert len(audit["units"]["by_unit"]) == 3
    assert len(set(re.findall(r'data-src="(json:audit:units\.by_unit\.\d+\.series)"', body))) == 3
    assert RU("aud_title") in body


def test_synthetic_sample_is_the_fallback_with_a_mark(state, monkeypatch):
    import mc_demo.views as views
    from mc_demo.monitor import SAMPLE_DIR
    sample = State(data_dir=SAMPLE_DIR)
    for lang in LANGS:
        body = respond(sample, f"/view/monitor?lang={lang}")[2]
        t = tr(lang)
        assert html.escape(t("mon_synthetic")) in body and body.count(html.escape(t("synthetic"))) >= 3
        assert html.escape(t("real_badge")) not in body and html.escape(t("idx_caption")) not in body
        assert all("sha256:" + f["sha256"] in body for k, f in sample.monitor.files.items() if k in ("index", "prices"))
    monkeypatch.setattr(views, "REAL_DIR", ROOT / "demo" / "no_such_folder")
    fallen = State()
    body = respond(fallen, "/view/monitor")[2]
    assert fallen.monitor.kind == "synthetic" and fallen.monitor_fallback
    assert RU("mon_fallback") in body and RU("mon_synthetic") in body and RU("real_badge") not in body
    assert check.check_fragment(body, [], check.Sources(fallen))["problems"] == []


def test_index_header_is_read_tolerantly_and_bad_header_is_named(tmp_path):
    sample = ROOT / "demo" / "sample"
    rows = (sample / "index.csv").read_text(encoding="utf-8").splitlines()
    for header in ("Период,Корзина,Значение индекса,Число товаров", "PERIOD,Basket,Index Value,N_Items",
                   "davr,savat,indeks,tovarlar soni"):
        folder = tmp_path / str(abs(hash(header)))
        folder.mkdir()
        (folder / "index.csv").write_text("\n".join([header] + rows[1:]) + "\n", encoding="utf-8")
        (folder / "prices.csv").write_bytes((sample / "prices.csv").read_bytes())
        m = Monitor(folder)
        assert len(m.index) == len(rows) - 1 and m.index[0]["items"] is not None
        assert m.kind == "undeclared"          # происхождение не объявлено: показывается как синтетика
        body = respond(State(data_dir=folder), "/view/monitor")[2]
        assert RU("mon_undeclared") in body and RU("synthetic") in body
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "index.csv").write_text("when,what,how_much\n2026-01,A,100\n", encoding="utf-8")
    (bad / "prices.csv").write_bytes((sample / "prices.csv").read_bytes())
    with pytest.raises(MonitorError, match="index.csv"):
        Monitor(bad)
    body = respond(State(data_dir=bad), "/view/monitor")[2]
    assert RU("mon_error") in body


def test_statcom_snapshot_is_named_with_hash(tmp_path):
    sample = ROOT / "demo" / "sample"
    for name in ("index.csv", "prices.csv"):
        (tmp_path / name).write_bytes((sample / name).read_bytes())
    (tmp_path / "source.json").write_text(json.dumps({"kind": "statcom", "snapshot": "stat_2026_11_20"}), encoding="utf-8")
    st = State(data_dir=tmp_path)
    body = respond(st, "/view/monitor")[2]
    assert RU("mon_statcom") in body and "stat_2026_11_20" in body and RU("mon_synthetic") not in body
    assert "sha256:" + st.monitor.files["index"]["sha256"] in body
    assert check.check_fragment(body, [], check.Sources(st))["problems"] == []


# ---------- страница и сервер ----------

def test_pages_and_fragments_have_no_external_addresses(state, sources):
    result = check.check_page(state, sources)
    assert result["pages"] == len(SCREENS) * len(LANGS)
    assert result["external_addresses"] == [] and result["problems"] == [] and result["banned_text"] == []
    for planted in ('<link rel="stylesheet" href="x.css">', '<img src="a.png">', "@import 'a.css'", "url(a.woff)",
                    '<script src="a.js"></script>', "https:" + "//cdn.example/x.js", "fetch('//cdn.example/x')"):
        assert check.external_addresses("<p>" + planted + "</p>"), planted


def test_policy_header_allows_only_the_inline_style_and_script(state):
    code, _, body, policy = respond(state, "/?screen=investigation&lang=uz&case=conduct&budget=small&theme=dark")
    assert code == 200 and "default-src 'none'" in policy and "connect-src 'self'" in policy
    assert "unsafe-inline" not in policy and "unsafe-eval" not in policy
    scripts = re.findall(r"(?s)<script>(.*?)</script>", body)
    styles = re.findall(r"(?s)<style>(.*?)</style>", body)
    assert len(scripts) == 1 and len(styles) == 1
    for text in (scripts[0], styles[0]):
        digest = base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")
        assert f"'sha256-{digest}'" in policy
    assert 'lang="uz"' in body and 'data-theme="dark"' in body
    assert re.search(r'<option data-v="small" selected>', body)


def test_server_starts_on_loopback_and_answers(state):
    result = check.check_http(state)
    assert result["unexpected"] == [], result["observed"]
    assert result["observed"]["bound_address"] == "127.0.0.1" == HOST


def test_server_has_no_option_to_listen_elsewhere(capsys):
    with pytest.raises(SystemExit):
        main(["--host", "0.0.0.0"])
    capsys.readouterr()
    server = make_server.__globals__["ThreadingHTTPServer"]
    assert server is not None and HOST == "127.0.0.1"


def test_everything_works_when_only_loopback_connections_are_possible(state, sources, monkeypatch):
    """Соединения не с 127.0.0.1 запрещены на время теста; сервер, экраны и проверка не замечают разницы."""
    real_connect = socket.socket.connect
    attempts = []

    def guarded(self, address):
        if not (isinstance(address, tuple) and address[0] == "127.0.0.1"):
            attempts.append(address)
            raise OSError("сеть недоступна")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    assert check.check_http(state)["unexpected"] == []
    for screen in SCREENS:
        body = view(state, f"/view/{screen}")
        assert check.check_fragment(body, check.bundles_for(state, screen, {}),
                                    check.sources_for(state, screen, {}, sources))["problems"] == []
    assert attempts == []


def test_offline_proof_refuses_to_run_outside_isolation():
    if interfaces() == ["lo"]:
        pytest.skip("тест запущен внутри изолированного сетевого пространства")
    result = offline_run(None, None)
    assert result["result"] == "NOT RUN"
    if sys.platform.startswith("linux"):   # имя петлевого интерфейса lo есть только на Linux
        assert "lo" in result["interfaces"]


# ---------- зависимости и тексты ----------

def test_package_imports_only_standard_library_and_project_packages():
    allowed = set(sys.stdlib_module_names) | {"mc_demo", "mc_report", "mc_core", "mc_contracts", "mc_verify",
                                              "mc_model", "mc_mvp", "pytest"}  # mc_mvp — слой MVP этого же проекта
    allowed.add("mc_ai")  # AI layer of this project (M3 screen); mc_demo/__init__ itself does not import it
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            for name in names:
                assert name.split(".")[0] in allowed, (path.name, name)


def test_no_generated_with_line_in_demo_texts():
    banned = "Generated with " + "Claude Code"
    for folder in (PACKAGE, ROOT / "demo"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in (".py", ".md", ".json", ".csv", ".html"):
                assert banned not in path.read_text(encoding="utf-8"), path


def test_demo_readme_names_the_launch_command_and_the_fallback():
    text = (ROOT / "demo" / "README.md").read_text(encoding="utf-8")
    assert "python -m mc_demo.serve --port 8765" in text
    assert "mc_report.report" in text and "demo/cases" in text
