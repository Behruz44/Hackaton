"""Тесты проверки прослеживаемости: проходит на отчётах, ловит подложенные числа."""
from __future__ import annotations

import json
import random
import subprocess
import sys

import pytest

from mc_report.assemble import assemble
from mc_report.doc import Num, Para, fmt_number, match_token, render_markdown, rich, walk, Source, Text
from mc_report.report import View, build_report
from mc_report.trace_check import agrees, check, check_dir, identifier_strings, scan_html, scan_markdown

from .helpers import ROOT, SPLIT, STREAMS, VALID, valid

BUNDLE = valid("bundle_valid")


@pytest.fixture(scope="module")
def files() -> dict:
    return build_report(BUNDLE)


def verdict_of(md: str, bundle=BUNDLE, **kw) -> dict:
    return check(md, bundle, **kw)


def kinds(result) -> set[str]:
    return {p["kind"] for p in result["problems"]}


# ---------- проходит на отчётах ----------

@pytest.mark.parametrize("name", VALID)
def test_passes_on_reports_for_valid_bundles(name):
    bundle = valid(name)
    made = build_report(bundle)
    result = check(made["report.md"], bundle, json.loads(made["trace.json"]), made["report.html"])
    assert result["problems"] == [] and result["ok"]
    assert result["numbers"] == result["numbers_with_source"] > 50
    assert result["numbers_without_source"] == 0 and result["value_mismatches"] == 0
    assert result["trace_json"] == {"present": True, "entries": result["numbers"], "consistent": True}
    assert result["html"]["consistent_with_markdown"] and result["html"]["numbers"] == result["numbers"]


@pytest.mark.parametrize("paths, stop", [(["w6.in.json"], "data_unavailable"), (list(SPLIT), None)])
def test_passes_on_reports_for_assembled_bundles(paths, stop):
    bundle = assemble([str(STREAMS / p) for p in paths], stop)[0]
    made = build_report(bundle)
    result = check(made["report.md"], bundle, json.loads(made["trace.json"]), made["report.html"])
    assert result["ok"] and result["numbers_without_source"] == 0 and result["numbers"] > 50


def test_committed_reports_pass_from_disk():
    report = json.loads((ROOT / "evidence/w6/trace_report.json").read_text(encoding="utf-8"))
    assert len(report["reports"]) == 1 + len(VALID)
    total = 0
    for row in report["reports"]:
        result = check_dir(ROOT / row["report"], ROOT / row["bundle"])
        assert result["ok"] and result["numbers_without_source"] == 0
        assert result["numbers"] == row["numbers"]
        total += result["numbers"]
    assert report["totals"]["numbers"] == total and report["totals"]["numbers_without_source"] == 0


def test_every_traced_number_is_listed_in_trace_json(files):
    trace = json.loads(files["trace.json"])
    index = {r["id"]: r for r in BUNDLE["records"]}
    assert trace["counts"]["numbers"] == len(trace["numbers"]) > 0
    for entry in trace["numbers"]:
        assert entry["sources"]
        for s in entry["sources"]:
            r = index[s["id"]]
            assert r["type"] in ("observation", "calculation")
            value = (r["value"] if r["type"] == "observation" else
                     r["output"]["value"] if s["field"] == "output.value" else r["params"][s["field"][7:]])
            assert value == s["value"]


# ---------- ловит подложенное ----------

def test_planted_number_without_source_is_caught(files):
    planted = files["report.md"] + "\nРост цены составил 37 процентов.\n"
    result = verdict_of(planted)
    assert not result["ok"] and result["numbers_without_source"] == 1
    problem = next(p for p in result["problems"] if p["kind"] == "number_without_source")
    assert "37" in problem["detail"] and problem["where"].startswith("report.md:")
    clean = verdict_of(files["report.md"])
    assert result["numbers"] == clean["numbers"] + 1


@pytest.mark.parametrize("planted", [
    "Доля равна 0,37.", "Итого 1 250 наблюдений.", "В 2026 году.", "x300", "CO2", "Рост −5 пунктов.",
    "Раздел 3. Текст абзаца.", "Правило R8.", "Задача AI-15.", "Уровень 1e-5.", "Половина: ٣ записи.",
    "Поток W10.", "Поток w3.", "Правило R8.", "Правило [DQ-1].", "Версия `9.9.9`.",
    "## 37. Рост цены", "## 9. Повтор номера раздела", "### 9.5. Подраздел не по порядку",
])
def test_free_text_numbers_are_caught(files, planted):
    result = verdict_of(files["report.md"] + "\n" + planted + "\n")
    assert not result["ok"] and result["numbers_without_source"] >= 1


@pytest.mark.parametrize("harmless", ["Правило R6 и задача AI-14.", "Условие S1, шум N1.", "Текст без цифр.",
                                      "Передача потока W3 и проверка W7."])
def test_closed_list_labels_are_not_numbers(files, harmless):
    assert verdict_of(files["report.md"] + "\n" + harmless + "\n")["ok"]


def test_number_with_wrong_value_is_caught(files):
    assert "| 25 [calc_price_change_a] процент |" in files["report.md"]
    result = verdict_of(files["report.md"].replace("| 25 [calc_price_change_a] процент |", "| 26 [calc_price_change_a] процент |"))
    assert not result["ok"] and result["value_mismatches"] >= 1 and "value_mismatch" in kinds(result)


@pytest.mark.parametrize("line, kind", [
    ("Значение 5 [calc_missing_record].", "number_without_source"),      # записи нет в пакете
    ("Значение 25 [clm_price_rise].", "number_without_source"),          # источник — не расчёт и не наблюдение
    ("Значение 25 [ev_prices_a].", "number_without_source"),
    ("Значение 0,05 [calc_m_upper:beta].", "number_without_source"),     # такого параметра нет
    ("Значение 0,05 [obs_price_a_oct:value].", "number_without_source"),
    ("Значение 26,6667 [calc_cost_change_a].", "value_mismatch"),        # округление не показано знаком ≈
    ("Значение ≈26,6 [calc_cost_change_a].", "value_mismatch"),          # округлено неверно
    ("Значение ≈27,5 [calc_cost_change_a].", "value_mismatch"),
    ("Значение −25 [calc_price_change_a].", "value_mismatch"),           # знак
    ("Значение 25 [calc_price_change_a; calc_m_star; calc_m_upper].", "value_mismatch"),  # один из источников иной
    ("Значение 25 \\[calc_price_change_a\\].", "number_without_source"),  # экранированные скобки — не тег
    ("Значение 25[calc_price_change_a].", "number_without_source"),
    ("Код `x123` в тексте.", "number_without_source"),                  # код с цифрами не из пакета
    ("Код `37` в тексте.", "number_without_source"),
    ("Дата 2031-01-01 в тексте.", "date_not_in_bundle"),
    ("Время 2026-11-12T08:00:01Z в тексте.", "date_not_in_bundle"),
])
def test_bad_sources_values_codes_and_dates_are_caught(files, line, kind):
    result = verdict_of(files["report.md"] + "\n" + line + "\n")
    assert not result["ok"] and kind in kinds(result), result["problems"]


@pytest.mark.parametrize("line", [
    "Значение ≈26,7 [calc_cost_change_a].", "Значение ≈27 [calc_cost_change_a].", "Значение 25 [calc_price_change_a].",
    "Значение 25,0 [calc_price_change_a].", "Значение 25 [calc_price_change_a; calc_m_star].",
    "Уровень 0,05 [calc_m_upper:alpha; calc_required_n:alpha].", "Код `obs_audit_frame_n0`, версия `0.2.0`.",
    "Дата 2026-09-01, время 2026-11-12T08:00:00Z.", "Диапазон 20000 [obs_price_a_sep]-25000 [obs_price_a_oct].",
])
def test_correct_lines_pass(files, line):
    result = verdict_of(files["report.md"] + "\n" + line + "\n")
    assert result["ok"], result["problems"]


def test_purely_numeric_bundle_string_is_not_an_identifier():
    ids = identifier_strings(BUNDLE) | {"37"}
    from mc_report.trace_check import is_identifier
    assert is_identifier("obs_audit_frame_n0", ids) and is_identifier("0.2.0", ids)
    assert not is_identifier("37", ids) and not is_identifier("x123", ids)


def test_trace_json_mismatch_is_caught(files):
    trace = json.loads(files["trace.json"])
    shorter = dict(trace, numbers=trace["numbers"][:-1])
    assert "trace_json" in kinds(verdict_of(files["report.md"], trace=shorter))
    wrong = json.loads(files["trace.json"])
    wrong["numbers"][0]["sources"][0]["value"] = 123456
    assert "trace_json" in kinds(verdict_of(files["report.md"], trace=wrong))


def test_html_with_planted_number_or_script_is_caught(files):
    trace = json.loads(files["trace.json"])
    planted = files["report.html"].replace("</body>", "<p>Рост составил 37 процентов.</p></body>")
    assert "html" in kinds(verdict_of(files["report.md"], trace=trace, html_text=planted))
    scripted = files["report.html"].replace("</body>", "<script>var a;</script></body>")
    assert "html" in kinds(verdict_of(files["report.md"], trace=trace, html_text=scripted))
    changed = files["report.html"].replace('data-src="calc_price_change_a">25<', 'data-src="calc_price_change_a">26<', 1)
    assert changed != files["report.html"]
    assert "html" in kinds(verdict_of(files["report.md"], trace=trace, html_text=changed))


# ---------- командная строка ----------

def run(*args):
    return subprocess.run([sys.executable, "-m", "mc_report.trace_check", *args], cwd=ROOT, capture_output=True, text=True)


def test_command_line_pass_fail_and_missing(tmp_path, files):
    bundle = tmp_path / "bundle.json"
    bundle.write_text(json.dumps(BUNDLE, ensure_ascii=False), encoding="utf-8")
    good = tmp_path / "good"
    good.mkdir()
    for name, text in files.items():
        (good / name).write_text(text, encoding="utf-8")
    out = tmp_path / "result.json"
    ok = run(str(good), str(bundle), "--json", str(out))
    assert ok.returncode == 0 and ok.stdout.startswith("PASS")
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["ok"] and saved["numbers_without_source"] == 0

    bad = tmp_path / "bad"
    bad.mkdir()
    for name, text in files.items():
        (bad / name).write_text(text, encoding="utf-8")
    with (bad / "report.md").open("a", encoding="utf-8") as f:
        f.write("\nДоля пропусков составила 12 процентов.\n")
    failed = run(str(bad), str(bundle))
    assert failed.returncode == 1 and "number_without_source report.md:" in failed.stdout and "FAIL" in failed.stdout
    assert "число 12 без идентификатора" in failed.stdout

    assert run(str(tmp_path / "nowhere"), str(bundle)).returncode == 2


# ---------- числа и разбор ----------

@pytest.mark.parametrize("value, shown, approx", [
    (25.0, "25", False), (25, "25", False), (114.564392373896, "114,564", True), (26.666666666666668, "26,6667", True),
    (0.43369499347767165, "0,433695", True), (0.049927372808699716, "0,0499274", True), (1.25, "1,25", False),
    (-6.666666666666667, "−6,66667", True), (-5.0, "−5", False), (0.016, "0,016", False), (0, "0", False),
    (-0.0, "0", False), (1e-07, "0,0000001", False), (123456789, "123456789", False), (1234567.5, "1234568", True),
    (123456.75, "123457", True), (99999.95, "100000", True), (2.5e-10, "0,00000000025", False),
    (0.1 + 0.2, "0,3", True),
])
def test_number_format_and_rounding_mark(value, shown, approx):
    assert fmt_number(value) == (shown, approx)
    assert agrees(shown, approx, value)
    if approx:
        assert not agrees(shown, False, value)  # округлённое число без знака ≈ не принимается


def test_booleans_and_non_numbers_are_not_values():
    for bad in (True, None, "5", float("nan"), float("inf")):
        with pytest.raises(TypeError):
            fmt_number(bad)


def test_text_number_matching_rules():
    cands = [Source("calc_a", "output.value", 114.564392373896), Source("calc_b", "params.alpha", 0.05),
             Source("obs_k", "value", 0), Source("obs_n", "value", 300), Source("calc_n", "output.value", 300)]
    assert match_token("114,56", cands) == Num("114,56", True, (cands[0],))
    assert match_token("0,05", cands) == Num("0,05", False, (cands[1],))
    assert match_token("0.05", cands) == Num("0,05", False, (cands[1],))
    assert match_token("300", cands) == Num("300", False, (cands[3], cands[4]))   # все равные источники
    assert match_token("0", cands) is None        # однозначное целое не сопоставляется
    assert match_token("115", cands) == Num("115", True, (cands[0],))
    assert match_token("11", cands) is None       # меньше трёх значащих цифр — только точное равенство
    assert match_token("0300", cands) is None     # ведущие нули
    assert match_token("301", cands) is None


def test_sign_and_escape_parsing():
    scan = scan_markdown("x-3 [obs_a] и (−2 [obs_b]) и 5 [obs_c]-7 [obs_d] и ≈−6,5 [calc_e] и \\]-4 [obs_f] и `c`-8 [obs_g]")
    assert [(n["shown"], n["approx"]) for n in scan["traced"]] == [
        ("3", False), ("−2", False), ("5", False), ("7", False), ("−6,5", True), ("4", False), ("8", False)]
    assert scan["untraced"] == []
    scan = scan_markdown("## 1. Раздел\n### 1.1. Подраздел\n### 1.2. Ещё\n## 2. Раздел\nтекст 3. не заголовок\n| 4 | таблица |")
    assert scan["section_numbers"] == 4 and [u["text"] for u in scan["untraced"]] == ["3", "4"]
    # номер не по порядку — это число в заголовке, а не номер раздела
    scan = scan_markdown("## 1. Раздел\n## 37. Рост цены\n### 2.1. Чужой раздел\n## 2. Раздел\n### 2.2. Пропуск")
    assert scan["section_numbers"] == 2 and [u["text"] for u in scan["untraced"]] == ["37", "2.1", "2.2"]


def test_text_fragment_with_digit_cannot_be_constructed():
    with pytest.raises(ValueError):
        Text("рост на 37 процентов")
    with pytest.raises(ValueError):
        Para([Text("в 2026 году")])


FRAGMENTS = ["выборка ", " меньше требуемых ", " при k = ", " (alpha ", ")", "; ", " [примечание] ", " `код` ", " | ",
             " * ", "_", " -", "−", " ≈", "%", " < ", " > ", " # ", "\\", "&#", " obs_audit_frame_n0 ",
             " calc_required_n", " obs_missing_9 ", " 2026-10-31 ", " 2031-05-05 ", " x", "n=", "~", " v0.2.0 "]
NUMBERS = ["300", "1033", "0", "0,05", "0.05", "25", "9500", "92", "0,4337", "0,433695", "37", "12,5", "1 250", "007",
           "100", "2026", "0,2", "1"]


def test_random_record_texts_never_leak_untraced_numbers():
    """Случайные тексты записей: после rich() в отчёте нет ни одного числа без источника, а знаки и скобки
    исходного текста не ломают разбор."""
    rng = random.Random(20261119)
    view = View(BUNDLE)
    owner = view.recs["vrd_detector_fnr"]
    cands = view.candidates([owner])
    for _ in range(400):
        text = "".join(rng.choice(FRAGMENTS) + rng.choice(NUMBERS) for _ in range(rng.randint(1, 8))) + rng.choice(FRAGMENTS)
        blocks = [Para([Text("Примечание: "), *rich(text, cands, view.ids, view.dates, owner["id"], "note")])]
        md = render_markdown(blocks)
        result = check(md, BUNDLE)
        assert result["ok"], (text, md, result["problems"])
        nums = [s for s in walk(blocks) if isinstance(s, Num)]
        assert [(n.shown, n.approx) for n in nums] == [(t["shown"], t["approx"]) for t in scan_markdown(md)["traced"]], (text, md)


def test_html_text_injected_through_styles_or_attributes_is_caught(files):
    trace = json.loads(files["trace.json"])
    styled = files["report.html"].replace("</style>", "h1::after { content: 'рост 37%'; }</style>")
    assert "html" in kinds(verdict_of(files["report.md"], trace=trace, html_text=styled))
    titled = files["report.html"].replace("<h1>", '<h1 title="рост 37 процентов">', 1)
    assert titled != files["report.html"]
    assert "html" in kinds(verdict_of(files["report.md"], trace=trace, html_text=titled))
    numbered = files["report.html"].replace("</body>", '<h2><span class="secnum">37.</span> Рост</h2></body>')
    assert "html" in kinds(verdict_of(files["report.md"], trace=trace, html_text=numbered))


def test_project_labels_and_bundle_versions_in_record_texts_are_not_hidden():
    """Обозначения закрытого списка и версия, равная полю пакета, в тексте записи не числа; остальное скрывается."""
    view = View(BUNDLE)
    owner = view.recs["vrd_cost_only"]
    text = "шум учтён (N1), остановка по R6; контракт 0.2.0, но не 9.9.9; правило [DQ-1] и mc_core.select_v1; поток W3"
    spans_ = rich(text, view.candidates([owner]), view.ids, view.dates, owner["id"], "note")
    md = render_markdown([Para([Text("Примечание: "), *spans_])])
    assert "(N1), остановка по R6; контракт `0.2.0`, но не ⟨число не из реестра⟩.⟨число не из реестра⟩.⟨число не из реестра⟩" in md
    assert "\\[DQ-⟨число не из реестра⟩\\]" in md and "select\\_v⟨число не из реестра⟩; поток W3" in md
    assert check(md, BUNDLE)["ok"]


def test_html_scan_accepts_numbers_and_dates_inside_inline_svg():
    """Число — любой элемент класса num с источником (text и circle в SVG), дата — time или класс dt."""
    page = ('<svg><text class="num tick" data-src="obs_a">≈12,5</text><text class="dt">2026-01</text>'
            '<circle class="num pt" data-src="calc_b:alpha" r="4"><title>0,05</title></circle>'
            '<polyline points="1,2 3,4"/></svg><button class="num" data-src="obs_c;calc_d">7</button><time>2026-02-01</time>')
    scan = scan_html(page)
    assert [(n["shown"], n["approx"], n["sources"]) for n in scan["traced"]] == [
        ("12,5", True, ["obs_a"]), ("0,05", False, ["calc_b:alpha"]), ("7", False, ["obs_c", "calc_d"])]
    assert scan["dates"] == ["2026-01", "2026-02-01"] and scan["untraced"] == [] and scan["bad"] == []
    assert scan_html('<svg><text>12</text><title>3</title></svg>')["untraced"] == ["12", "3"]
    assert scan_html('<svg><text class="dt">x</text></svg><p title="рост 5">a</p>')["untraced"] == ["title='рост 5'"]


def test_observation_months_and_period_labels_are_readable_but_other_months_are_not():
    """T3: месяц читается, только если на него приходится период наблюдения пакета; T5: t0 и t1 — обозначения."""
    from mc_report.doc import Date, Label, Masked
    from mc_report.trace_check import date_strings
    bundle = {"case": {"created_at": "2026-11-25T19:10:00Z"}, "records": [
        {"type": "observation", "observed_period": {"start": "2022-10-01", "end": "2022-10-31"}},
        {"type": "observation", "observed_period": {"start": "2021-10-01", "end": "2021-10-31"}}]}
    dates = date_strings(bundle)
    assert {"2022-10", "2021-10", "2022-10-01", "2026-11-25T19:10:00Z"} <= dates and "2026-11" not in dates
    spans = rich("Изменение цены, 2022-10 к 2021-10, между t0 и t1; не 2023-05, не t2 и не 2022-10-07.", [], set(), dates,
                 "msr_x", "description")
    kinds = [(type(x).__name__, getattr(x, "s", getattr(x, "token", None))) for x in spans if not isinstance(x, Text)]
    assert kinds == [("Date", "2022-10"), ("Date", "2021-10"), ("Label", "t0"), ("Label", "t1"),
                     ("Masked", "2023-05"), ("Masked", "2"), ("Masked", "2022-10-07")]
    assert [x.kind for x in spans if isinstance(x, Masked)] == ["date", "number", "date"]
    scan = scan_markdown("Изменение, 2022-10 к 2021-10, между t0 и t1, но не 2023-05 и не t2.")
    assert [d["text"] for d in scan["dates"]] == ["2022-10", "2021-10", "2023-05"] and scan["labels"] == 2
    assert [u["text"] for u in scan["untraced"]] == ["2"]
