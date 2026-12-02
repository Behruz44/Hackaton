"""Тесты волны 3: сигналы переноса издержек, подписи индекса, область утверждения, плашки, страница качества."""
from __future__ import annotations

import copy
import html
import json
import re

import pytest

from mc_contracts.hashing import content_hash
from mc_demo import check, signals
from mc_demo.cases import ROOT
from mc_demo.i18n import LANGS, S, tr
from mc_demo.pipeline import Checked, claim_files
from mc_demo.render import Ctx, Num, Source, line_chart
from mc_demo.serve import respond
from mc_demo.verdicts import covered, scope_panel
from mc_demo.views import SCREENS, DemoView, State

RU = tr("ru")


def view(state, target: str) -> str:
    code, _, body, _ = respond(state, target)
    assert code == 200, (target, code)
    return body


def write_signals(tmp_path, change=None, rehash=True) -> object:
    doc = signals.example()
    if change is not None:
        change(doc)
    if rehash:
        doc["content_hash"] = content_hash(doc)
    path = tmp_path / "signals.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


# ---------- сигналы переноса издержек ----------

def test_format_example_is_labelled_and_its_hash_matches(state, sources):
    if not (state.signals and state.signals[0].example):
        pytest.skip("в репозитории есть файл сигналов потока скрининга: пример формата не показывается")
    assert [f.rel for f in state.signals] == [signals.EXAMPLE] and state.signals[0].example and state.signals[0].hash_ok
    stored = json.loads((ROOT / signals.EXAMPLE).read_text(encoding="utf-8"))
    assert stored == signals.example() and stored["content_hash"] == content_hash(stored)
    for lang in LANGS:
        t = tr(lang)
        body = view(state, f"/view/signals?lang={lang}")
        block = body[body.index(html.escape(t("sig_title"))):]
        for key in ("sig_caption", "plaque_example", "example_note", "sig_hash_ok", "sig_cpt_up", "sig_cpt_down",
                    "sig_asym", "sig_p_adj", "sig_up", "sig_down", "sig_explain", "sig_limits", "sig_needed"):
            assert html.escape(t(key)) in block, (lang, key)
        assert html.escape(t("sig_viewed")) not in block and html.escape(t("sig_hash_bad")) not in block
        assert block.count('<details class="sig">') == len(stored["signals"])
        assert html.escape(t("sig_to_case")) not in block      # из примера формата к реальному разбору не ведёт
        assert check.check_fragment(body, check.bundles_for(state, "signals", {}), sources)["problems"] == []
    for path in ("signals.0.cpt_up", "signals.0.cpt_down", "signals.0.asymmetry", "signals.0.p_adjusted",
                 "signals.0.n_input_up", "signals.0.n_input_down", "signals.0.explanation.by_lag.0.b_up",
                 "signals.0.explanation.episodes.0.input_change", "family.alpha", "family.size"):
        assert f'data-src="json:sig0:{path}"' in body, path


def test_stream_signal_file_when_present_is_shown_as_real_with_checked_hash(state, sources):
    files = [f for f in state.signals if not f.example]
    if not files:
        pytest.skip("файла сигналов потока скрининга в репозитории пока нет")
    for f in files:
        assert f.error is None and f.hash_ok
    for lang in LANGS:
        t = tr(lang)
        body = view(state, f"/view/signals?lang={lang}")
        assert html.escape(t("sig_caption")) in body and html.escape(t("plaque_example")) not in body
        assert html.escape(t("sig_hash_ok")) in body and html.escape(t("sig_hash_bad")) not in body
        if any(f.doc["source"].get("viewed_before_declaration") is True for f in files):
            assert html.escape(t("sig_viewed")) in body
        if any(f.doc.get("synthetic") is False for f in files):
            assert html.escape(t("real_badge")) in body
        assert check.check_fragment(body, check.bundles_for(state, "signals", {}), sources)["problems"] == []


def test_real_signal_file_gets_viewed_caption_real_plaque_and_link_to_the_case(tmp_path):
    def change(doc):
        doc["synthetic"] = False
        doc["source"] = {"name": "siat.stat.uz, набор 1329", "ref": "handoffs/w1/x.json", "sha256": None,
                         "viewed_before_declaration": True}
        doc["signals"][0]["pair_id"] = "bread_flour1"

    st = State(signals_path=write_signals(tmp_path, change))
    f = st.signals[0]
    assert not f.example and f.hash_ok and f.error is None
    src = check.Sources(st)
    for lang in LANGS:
        t = tr(lang)
        body = view(st, f"/view/signals?lang={lang}")
        block = body[body.index(html.escape(t("sig_title"))):]
        assert html.escape(t("sig_viewed")) in block and html.escape(t("sig_caption")) in block
        assert html.escape(t("real_badge")) in block and html.escape(t("plaque_example")) not in block
        assert "pair=bread_flour1" in block and html.escape(t("sig_to_case")) in block
        assert "Хлеб пшеничный из муки 1-го сорта" in block     # название объявленной пары из real_pairs.json
        assert check.check_fragment(body, check.bundles_for(st, "signals", {}), src)["problems"] == []
    case = view(st, "/view/investigation?pair=bread_flour1")
    signal = case[case.index(html.escape(RU("real_signal_title"))):case.index(html.escape(RU("real_hyps_title")))]
    assert RU("sig_caption") in signal and html.escape(RU("sig_viewed")) in signal
    assert 'data-src="json:sig0:signals.0.asymmetry"' in signal
    assert check.check_fragment(case, check.bundles_for(st, "investigation", {"pair": "bread_flour1"}), src)["problems"] == []
    other = view(st, "/view/investigation?pair=milk_feed")
    assert 'json:sig0:' not in other                             # сигнала по другой паре в файле нет — блока нет


def test_changed_file_shows_hash_mismatch(tmp_path):
    def change(doc):
        doc["signals"][0]["asymmetry"] = 0.99      # правка после расчёта хеша

    st = State(signals_path=write_signals(tmp_path, change, rehash=False))
    f = st.signals[0]
    assert not f.hash_ok and f.recorded_hash != f.computed_hash
    body = view(st, "/view/signals")
    assert html.escape(RU("sig_hash_bad")) in body and html.escape(RU("sig_hash_ok")) not in body
    assert f.recorded_hash in body and f.computed_hash in body
    assert check.check_fragment(body, check.bundles_for(st, "signals", {}), check.Sources(st))["problems"] == []


def test_insufficient_data_and_unreadable_files_are_shown_as_such(tmp_path):
    st = State(signals_path=write_signals(tmp_path))
    body = view(st, "/view/signals")
    row = re.search(r'<tr class="sg-insufficient_data">.*?</tr>', body, re.S).group(0)
    assert row.count("—") == 4 and RU("sig_insufficient_data") in row       # CPT, асимметрия и p пусты
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema": "mc_screen.signal/0.1", "signals": [{"pair_id": "a", "status": "guilty"}]}),
                   encoding="utf-8")
    broken = State(signals_path=bad)
    assert broken.signals[0].error
    body = view(broken, "/view/signals")
    assert RU("sig_error") in body and RU("sig_caption") in body and "<details class=\"sig\">" not in body
    missing = State(signals_path=tmp_path / "absent.json")
    assert missing.signals[0].error and RU("sig_error") in view(missing, "/view/signals")


def test_discovery_prefers_stream_handoffs_over_the_example(tmp_path):
    (tmp_path / "demo" / "sample").mkdir(parents=True)
    (tmp_path / "demo" / "sample" / "signals_example.json").write_text(json.dumps(signals.example()), encoding="utf-8")
    assert [(rel, ex) for _, rel, ex in signals.discover(tmp_path)] == [(signals.EXAMPLE, True)]
    (tmp_path / "handoffs" / "w9").mkdir(parents=True)
    (tmp_path / "handoffs" / "w9" / "b_real.json").write_text(json.dumps(signals.example()), encoding="utf-8")
    (tmp_path / "handoffs" / "w9" / "a_other.json").write_text(json.dumps({"schema": "other/0.1"}), encoding="utf-8")
    (tmp_path / "handoffs" / "w9" / "broken.json").write_text("{", encoding="utf-8")
    assert [(rel, ex) for _, rel, ex in signals.discover(tmp_path)] == [("handoffs/w9/b_real.json", False)]
    explicit = tmp_path / "x.json"
    assert signals.discover(tmp_path, explicit) == [(explicit, "x.json", False)]


def test_unknown_field_shapes_in_explanation_do_not_break_the_screen(tmp_path):
    def change(doc):
        s = doc["signals"][0]
        s["explanation"]["by_lag"] = [{"k": 0, "weird.key": 1.5, "nested": {"a": 1}, "flag": True, "text": "лаг 0"}, "мусор"]
        s["explanation"]["episodes"] = "не список"
        s["details"] = {"window": "2021-02…2026-10", "n_boot": 2000, "deep": [1, 2]}
        s["limits"] = ["ограничение с числом 13 из 58", 7]

    st = State(signals_path=write_signals(tmp_path, change))
    body = view(st, "/view/signals")
    assert 'data-src="json:sig0:signals.0.explanation.by_lag.0.k"' in body and "weird.key" not in body
    assert 'data-src="json:sig0:signals.0.details.n_boot"' in body and RU("sig_nested") in body
    assert "ограничение с числом 13 из 58" in body
    assert check.check_fragment(body, check.bundles_for(st, "signals", {}), check.Sources(st))["problems"] == []


# ---------- индекс ----------

def test_index_caption_stands_at_the_chart_the_table_and_the_origin_of_every_index_value(state):
    m = state.monitor
    for lang in LANGS:
        cap = html.escape(tr(lang)("idx_caption"))
        body = view(state, f"/view/monitor?lang={lang}")
        index = body
        assert f'<figcaption class="cap">{cap}</figcaption>' in index and f'<caption class="cap">{cap}</caption>' in index
        row = m.index[-1]
        assert cap in view(state, f"/origin?set=w1&id={row['calc']}&lang={lang}")
        first_input = m.records[row["calc"]]["inputs"][0]
        assert cap not in view(state, f"/origin?set=w1&id={first_input}&lang={lang}")   # цена — не индекс


def test_axis_label_is_not_clipped():
    ctx = Ctx("ru")
    periods = ["2022-01", "2022-02"]
    points = {per: Num(shown, True, (Source(f"obs_{i}", "value", value),))
              for i, (per, shown, value) in enumerate(zip(periods, ("64,0537123", "161,129456"), (64.0537123, 161.129456)))}
    svg = line_chart(ctx, periods, [("ряд", points)], "график")
    for x, text in re.findall(r'<text class="num tick" x="([\d.]+)"[^>]*>([^<]+)</text>', svg):
        assert float(x) - len(text) * 8.4 >= 0, (x, text)       # подпись заканчивается у оси и целиком помещается слева
    left = float(re.search(r'<line class="axis" x1="([\d.]+)"', svg).group(1))
    assert left > 78                                            # поле расширено под длинную подпись


# ---------- область утверждения ----------

def scoped(state, scope):
    bundle = copy.deepcopy(state.static.bundle)
    claim = next(r for r in bundle["records"] if r["id"] == "clm_price_rise")
    claim["formal"]["scope"] = scope
    v = DemoView(bundle)
    return scope_panel(Ctx("ru", v), claim, next(x for x in v.live if x["subject"]["id"] == "clm_price_rise"))


def test_scope_panel_compares_what_is_claimed_with_what_the_data_cover(state):
    body = view(state, "/view/proof")
    assert RU("scope_title") in body and (RU("scope_claimed") in body or RU("scope_none") in body)
    if state.claims:   # реальные утверждения W4 найдены: их пакеты стоят первыми, у каждого — таблица области
        assert RU("claims_real_title") in body and RU("claims_real_none") not in body
        assert body.index(RU("claims_real_title")) < body.index(RU("scope_title"))
        assert all(c.ok for c in state.claims) and body.count(RU("scope_same")) >= 1
    else:
        assert RU("claims_real_none") in body and claim_files(ROOT) == []
    v = DemoView(state.static.bundle)
    obs = [v.recs[x] for x in v.closure(v.seeds(v.recs["vrd_price_rise"])) if v.recs[x]["type"] == "observation"]
    months = sorted({(o["observed_period"]["start"], o["observed_period"]["end"]) for o in obs})
    assert len(months) == 2
    good = {"variable": obs[0]["variable"], "product": obs[0]["entity"]["product"], "regions": [obs[0]["entity"]["region"]],
            "period": {"start": months[1][0], "end": months[1][1]}, "base_period": {"start": months[0][0], "end": months[0][1]}}
    panel = scoped(state, good)
    assert panel.count(f"<strong>{RU('yes')}</strong>") == 7 and RU("cov_full") in panel and "ax-fail" not in panel
    for key in ("scope_claimed", "scope_data", "scope_base", "scope_coverage", "scope_human"):
        assert RU(key) in panel
    wide = dict(good, period={"start": months[0][0], "end": months[1][1]}, base_period=None)   # заявлено два месяца без базы
    assert RU("cov_full") in scoped(state, wide)
    wrong = dict(good, regions=["region_z"], variable="wholesale_price")
    panel = scoped(state, wrong)
    assert panel.count("ax-fail") >= 3 and RU("cov_partial") in panel       # чужой регион: покрытия нет


def test_coverage_needs_every_day_of_the_period():
    from datetime import date
    month = {"start": "2026-10-01", "end": "2026-10-31"}
    full = [(date(2026, 10, 1), date(2026, 10, 31))]
    halves = [(date(2026, 10, 1), date(2026, 10, 15)), (date(2026, 10, 16), date(2026, 10, 31))]
    weeks = [(date(2026, 10, 1), date(2026, 10, 7)), (date(2026, 10, 8), date(2026, 10, 14))]
    gap = [(date(2026, 10, 1), date(2026, 10, 14)), (date(2026, 10, 16), date(2026, 10, 31))]
    outside = [(date(2026, 9, 1), date(2026, 10, 31))]          # наблюдение шире периода в него не «лежит»
    assert covered(month, full) and covered(month, halves)
    assert not covered(month, weeks) and not covered(month, gap) and not covered(month, outside) and not covered(month, [])


# ---------- плашки и страница качества ----------

@pytest.mark.parametrize("lang", LANGS)
def test_every_screen_carries_a_real_or_synthetic_plaque(state, lang):
    t = tr(lang)
    real, synthetic, example = (html.escape(t(k)) for k in ("real_badge", "synthetic", "plaque_example"))
    seen = {s: view(state, f"/view/{s}?lang={lang}") for s in SCREENS}
    assert real in seen["monitor"] and example not in seen["monitor"]
    if state.signals and state.signals[0].example:      # файла потока скрининга нет: на экране пример формата
        assert example in seen["signals"]
    else:                                                # файл есть: плашка по его отметке synthetic
        assert example not in seen["signals"] and (real in seen["signals"] or synthetic in seen["signals"])
    assert real in seen["investigation"] and synthetic not in seen["investigation"]
    assert synthetic in view(state, f"/view/investigation?case=conduct&lang={lang}")
    for screen in ("proof", "blindspot", "limits"):
        assert synthetic in seen[screen], screen
    assert real in seen["journal"] and synthetic in seen["journal"]      # два пакета: реальное окно и синтетический
    for screen, body in seen.items():
        assert f'<span class="badge real">{real}</span>' in body or f'<span class="badge syn">{synthetic}</span>' in body


def test_quality_numbers_come_only_from_the_evaluation_file(state):
    body = view(state, "/view/limits")
    quality = body[body.index(html.escape(RU("lim_quality"))):body.index(html.escape(RU("mod_title")))]
    sources = re.findall(r'data-src="([^"]+)"', quality)
    assert len(sources) > 50 and all(x.startswith("json:w2:") for x in sources)
    assert quality.count(html.escape(RU("q_plaque"))) >= 4          # у плашки и у каждой таблицы
    assert body.index(html.escape(RU("lim_quality"))) < body.index(html.escape(RU("lim_not")))
    assert state.quality["rel"] in quality.replace("<wbr>", "") and "sha256:" + state.quality["sha256"] in quality


def test_new_stop_condition_has_text_in_every_language():
    stops = json.loads((ROOT / "mc_contracts" / "contracts.schema.json").read_text(encoding="utf-8")) \
        if (ROOT / "mc_contracts" / "contracts.schema.json").is_file() else None
    declared = ["protocol_complete", "budget_exhausted", "noise_limited", "data_unavailable", "non_identifiable",
                "model_rejected", "proxy_limited"]
    if stops is not None:
        found = stops["$defs"]["journal_entry"]["properties"]["stop_condition"]["enum"]
        assert set(x for x in found if x) <= set(declared)      # новое условие остановки в схеме — тест напомнит о тексте
    for stop in declared:
        assert all(S["stop_" + stop]), stop
