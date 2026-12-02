"""Тесты отчёта: строится только из пакета, показывает один исследовательский цикл, не ходит в сеть."""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from html.parser import HTMLParser

import pytest

from mc_report import deliver
from mc_report.assemble import assemble, assemble_docs
from mc_report.report import ReportError, build_report

from .helpers import (ROOT, SPLIT, STREAMS, VALID, load, non_identifiable_handoff, real_data_handoff, record,
                      reseal, valid)

PACKAGE = ROOT / "mc_report"
SOURCES = sorted(p for p in PACKAGE.glob("*.py"))
SECTION = re.compile(r"^## (\d)\. ", re.M)


@pytest.fixture(scope="module")
def reports() -> dict[str, dict]:
    out = {name: build_report(valid(name)) for name in VALID}
    out["assembled_w6_in"] = build_report(assemble([str(STREAMS / "w6.in.json")], "data_unavailable")[0])
    out["assembled_split"] = build_report(assemble([str(STREAMS / n) for n in SPLIT])[0])
    return out


def md(reports, name) -> str:
    return reports[name]["report.md"]


def part(text: str, n: int) -> str:
    """Текст раздела с номером n."""
    start = re.search(rf"^## {n}\. ", text, re.M).start()
    nxt = re.search(rf"^## {n + 1}\. ", text, re.M)
    return text[start:nxt.start() if nxt else len(text)]


# ---------- все пакеты отображаются ----------

@pytest.mark.parametrize("name", [*VALID, "assembled_w6_in", "assembled_split"])
def test_report_is_built_with_all_sections(reports, name):
    files = reports[name]
    assert set(files) == {"report.md", "report.html", "trace.json"}
    assert SECTION.findall(files["report.md"]) == [str(n) for n in range(1, 10)]
    assert json.loads(files["trace.json"])["counts"]["numbers_without_source"] == 0


def test_report_is_deterministic():
    bundle = valid("bundle_with_revision")
    assert build_report(bundle) == build_report(bundle)


def test_committed_outputs_are_current():
    """Файлы в handoffs/w6 и evidence/w6 побайтно совпадают с результатом python -m mc_report.deliver."""
    stale = [rel for rel, text in deliver.produce().items()
             if not (ROOT / rel).is_file() or (ROOT / rel).read_bytes() != text.encode("utf-8")]
    assert stale == []


def test_command_line_writes_three_files(tmp_path):
    out = tmp_path / "report"
    run = subprocess.run([sys.executable, "-m", "mc_report.report", str(ROOT / "handoffs/w6/bundle.json"), "-o", str(out)],
                         cwd=ROOT, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert sorted(p.name for p in out.iterdir()) == ["report.html", "report.md", "trace.json"]
    assert (out / "report.md").read_bytes() == (ROOT / "evidence/w6/report_fixture/report.md").read_bytes()


# ---------- отказы, тревога, пересмотр, поддержанное утверждение ----------

CASES = {
    "bundle_valid": ("non_identifiable", "data_unavailable", "R6", "отказ: по доступным данным не идентифицируется"),
    "bundle_budget_exhausted": ("insufficient_evidence", "budget_exhausted", "R4", "отказ: данных недостаточно"),
    "bundle_noise_limited": ("insufficient_evidence", "noise_limited", "R5", "отказ: данных недостаточно"),
    "bundle_model_rejected": ("model_rejected", "model_rejected", "R1", "тревога: наблюдения противоречат"),
    "bundle_with_revision": ("resolved_within_limits", "protocol_complete", "R2", "вопрос разрешён в пределах ограничений"),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_question_outcome_and_stop_condition_are_shown(reports, name):
    status, stop, rule, phrase = CASES[name]
    first = part(md(reports, name), 1)
    assert f"**Итог цикла:** {phrase}" in first and f"(`{status}`)" in first
    assert f"**Условие остановки:** `{stop}`" in first and f"правило {rule} контрактов" in first


@pytest.mark.parametrize("name", ["bundle_valid", "bundle_budget_exhausted", "bundle_noise_limited"])
def test_refusal_is_presented_as_result_with_next_step(reports, name):
    text = md(reports, name)
    assert "Отказ — это результат исследования, а не ошибка" in part(text, 4)
    nxt = part(text, 5)
    assert "**Какое измерение:** `msr_" in nxt and "**Чья санкция:**" in nxt and "**Сколько записей:**" in nxt
    assert "ошибк" not in nxt


def test_next_step_names_measurement_records_and_sanction(reports):
    request = part(md(reports, "bundle_valid"), 5)
    assert "**Какое измерение:** `msr_firm_margin`" in request and "нужна санкция на запрос данных" in request
    assert "**Какое измерение:** `msr_audit_extension`" in request and "нужна санкция на аудит" in request
    assert "**Сколько записей:** 1033 [calc_required_n] записей" in request
    budget = part(md(reports, "bundle_budget_exhausted"), 5)
    assert "**Какое измерение:** `msr_firm_margin`" in budget and "санкция владельца бюджета" in budget
    noise = part(md(reports, "bundle_noise_limited"), 5)
    assert "**Какое измерение:** `msr_wholesale_cost`" in noise and "Исход неоднозначен" in part(md(reports, "bundle_noise_limited"), 3)


def test_alarm_is_presented_as_result_with_next_step(reports):
    text = md(reports, "bundle_model_rejected")
    assert "Тревога — это результат исследования, а не ошибка" in part(text, 4)
    assert "пересмотреть набор объяснений" in part(text, 5) and "**Чья санкция:**" in part(text, 5)
    assert part(text, 2).count("**исключено** (`eliminated`)") == 4


def test_rule_r7_refusal_asks_for_a_new_measurement():
    text = build_report(assemble_docs([("x", non_identifiable_handoff())], "non_identifiable"))["report.md"]
    assert "правило R7 контрактов" in part(text, 1)
    assert "объявить новое измерение" in part(text, 5)


def test_investigation_in_progress_is_reported_without_verdict():
    text = build_report(assemble([str(STREAMS / "w3.in.base.json")])[0])["report.md"]
    assert "вердикт по вопросу не выдан" in part(text, 1) and "не заявлено" in part(text, 1)
    assert "В пакете нет выбранных измерений" in part(text, 3)
    assert "исследование продолжается" in part(text, 5)


def test_revision_shows_both_verdicts_and_the_live_one_first(reports):
    fourth = part(md(reports, "bundle_with_revision"), 4)
    assert "**Пересмотр вердикта.**" in fourth
    live = fourth.index("### Вердикт по вопросу `vrd_cost_only_v2`")
    old = fourth.index("### Вердикт по вопросу `vrd_cost_only` — отказ")
    assert live < old and "пересмотрен, не действует" in fourth[old:]
    assert "**Ответ:** `conduct_changed` — Изменилось поведение продавцов" in fourth
    assert "Продолжение не требуется" in part(md(reports, "bundle_with_revision"), 5)
    assert "### Измерение `msr_firm_margin`" in part(md(reports, "bundle_with_revision"), 3)


def test_cycle_sections_show_hypotheses_selection_reason_and_alternatives(reports):
    text = md(reports, "bundle_valid")
    second, third = part(text, 2), part(text, 3)
    for hid in ("hyp_cost", "hyp_cost_and_conduct", "hyp_conduct", "hyp_demand"):
        assert f"| `{hid}` |" in second
    assert "ожидалось `flat`, получено `up`" in second
    assert "**Правило выбора:** `max_worst_case_pairs_per_cost`" in third
    assert "**Причина выбора:** единственное доступное измерение" in third
    assert "**Отвергнутые альтернативы:**" in third and "`msr_sales_volume` (" in third and "`msr_firm_margin` (" in third


# ---------- вердикты по утверждениям ----------

def test_claim_verdicts_have_six_axes_preconditions_and_limits(reports):
    sixth = part(md(reports, "bundle_blindspot_supported"), 6)
    proof, blind = sixth.index("### PROOF ENGINE: вердикт `vrd_price_rise`"), sixth.index("### BLINDSPOT: вердикт `vrd_detector_fnr`")
    assert proof < blind
    for block in (sixth[proof:blind], sixth[blind:]):
        for axis in ("source_authenticity", "data_quality", "formula_correctness", "statistical_sufficiency",
                     "coverage_match", "causal_interpretation"):
            assert f"(`{axis}`)" in block
        assert "**Предпосылки гарантии**" in block and "**Ограничения:**" in block and "**СИНТЕТИКА**" in block
    blindspot = sixth[blind:]
    assert "поддержано в пределах ограничений" in blindspot
    for pre in ("frame_committed_before_seed", "sample_matches_committed_draw", "fixed_n_no_interim_looks",
                "reference_procedure_error_free"):
        assert f"(`{pre}`)" in blindspot
    assert "заявлена без проверки (`declared`)" in blindspot
    assert "≈0,0499274 [calc_support_pvalue]" in blindspot and "**Уровень alpha:** 0,05 [" in blindspot
    assert "Предпосылки в вердикте не перечислены" in sixth[proof:blind]


def test_insufficient_blindspot_names_required_sample(reports):
    blind = part(md(reports, "bundle_valid"), 6)
    blind = blind[blind.index("### BLINDSPOT"):]
    assert "отказ: данных недостаточно" in blind
    assert "**Следующий шаг:** измерение `msr_audit_extension`; требуемое число записей: 1033 [calc_required_n]" in blind
    assert "**Заявленное значение:** 0,2 [calc_m_star:tau]" in blind


def test_claimed_number_without_registry_value_is_not_shown():
    doc = load("streams/w6.in.json")
    claim = record(doc, "clm_price_rise")
    claim["formal"]["tolerance"] = 0.07      # поддержано в пределах допуска, но заявлено иное число
    claim["formal"]["value"] = 25.05
    claim["text"] = "Розничная цена выросла на 25,05% к сентябрю."
    reseal(claim)
    text = build_report(assemble_docs([("x", doc)], "data_unavailable"))["report.md"]
    sixth = part(text, 6)
    assert "25,05" not in text
    assert "**Утверждение:** Розничная цена выросла на ⟨число не из реестра⟩% к сентябрю." in sixth
    assert "**Заявленное значение:** число записи утверждения в отчёт не подставляется" in sixth
    assert "| 25 [calc_price_change_a] процент |" in sixth  # значение расчёта показано с источником


# ---------- индекс цен ----------

def test_index_value_unfolds_to_calculation_and_observations(reports):
    seventh = part(md(reports, "bundle_valid"), 7)
    assert "(AI-14)" in seventh.splitlines()[0]
    assert "**Индекс цен** `calc_index_jevons`: ≈114,564 [calc_index_jevons]" in seventh
    tree = seventh[seventh.index("- `calc_index_jevons` — расчёт: индекс Джевонса"):]
    assert "`base` = 100 [calc_index_jevons:base]" in tree
    for oid, value in (("obs_price_a_oct", 25000), ("obs_price_a_sep", 20000), ("obs_price_b_oct", 21000),
                       ("obs_price_b_sep", 20000)):
        line = next(x for x in tree.splitlines() if f"`{oid}` — наблюдение" in x)
        assert line.startswith("  - цена ") and f"{value} [{oid}]" in line
        assert f"`fixtures/raw/{oid}.json`" in tree  # источник наблюдения
    assert "доступно с 2026-11-10T00:00:00Z" in tree and "исходный файл:" in tree


def test_bundle_without_index_says_so(reports):
    seventh = part(md(reports, "assembled_split"), 7)
    assert "В пакете нет расчёта индекса цен" in seventh and "**Мониторинг цен:**" in seventh


# ---------- пометка синтетики ----------

@pytest.mark.parametrize("name", VALID)
def test_synthetic_mark_in_title_every_section_and_every_verdict(reports, name):
    text = md(reports, name)
    lines = text.splitlines()
    assert lines[0].endswith("· **СИНТЕТИКА**")
    assert all(x.endswith("· **СИНТЕТИКА**") for x in lines if x.startswith("## "))
    verdicts = [x for x in lines if re.match(r"### [^`]*ердикт[^`]*`vrd_", x)]
    assert len(verdicts) == sum(r["type"] == "verdict" for r in valid(name)["records"])
    assert all(x.endswith("· **СИНТЕТИКА**") for x in verdicts)
    assert text.count("> **СИНТЕТИКА** Основание вердикта: синтетические данные") == len(verdicts)
    page = reports[name]["report.html"]
    assert page.count('<span class="badge">СИНТЕТИКА</span>') >= 1 + 9 + 2 * len(verdicts)


def test_no_synthetic_mark_for_real_data():
    files = build_report(assemble_docs([("x", real_data_handoff())], "data_unavailable"))
    assert "СИНТЕТИКА" not in files["report.md"] and "СИНТЕТИКА" not in files["report.html"]
    assert "Основание вердикта: реальные данные (`real`)" in files["report.md"]


# ---------- правовые оценки ----------

LEGAL_STEMS = ("нарушил", "нарушен", "незаконн", "противоправ", "виновн", "сговор", "картел", "злоупотреб",
               "недобросовестн", "монопольно высок")


@pytest.mark.parametrize("name", VALID)
def test_report_contains_no_legal_assessment(reports, name):
    text = md(reports, name).lower()
    assert "отчёт не содержит правовых оценок" in text
    # «нарушена» встречается только как название статуса предпосылки, которого в корректных пакетах нет;
    # «следствие не нарушено» — слова записи гипотезы о совместных исходах, правовой оценки в них нет
    text = text.replace("не нарушено", "")
    assert [stem for stem in LEGAL_STEMS if stem in text] == []


# ---------- отчёт только из корректного пакета ----------

def test_invalid_bundle_gives_no_report():
    with pytest.raises(ReportError) as exc:
        build_report(load("invalid/E_JOURNAL_CHAIN__entry_edited_after_the_fact.json"))
    assert "E_JOURNAL_CHAIN" in str(exc.value)
    with pytest.raises(ReportError):
        build_report(load("streams/w6.in.json"))  # передача потока — не пакет


def test_invalid_bundle_from_command_line_writes_nothing(tmp_path):
    out = tmp_path / "report"
    run = subprocess.run([sys.executable, "-m", "mc_report.report",
                          str(ROOT / "fixtures/invalid/E_CALC_MISMATCH__declared_output_wrong.json"), "-o", str(out)],
                         cwd=ROOT, capture_output=True, text=True)
    assert run.returncode == 1 and "ОТЧЁТ НЕ ЗАПИСАН" in run.stderr and not out.exists()


# ---------- режим без сети ----------

ALLOWED_TAGS = {"html", "head", "meta", "title", "style", "body", "h1", "h2", "h3", "p", "ul", "li", "details",
                "summary", "div", "table", "thead", "tbody", "tr", "th", "td", "section", "span", "strong", "code",
                "a", "time", "wbr"}
ALLOWED_ATTRS = {"class", "id", "href", "data-src", "lang", "charset", "name", "content"}


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.attrs, self.links = set(), set(), []

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        for key, value in attrs:
            self.attrs.add(key)
            if key == "href":
                self.links.append(value)


@pytest.mark.parametrize("name", [*VALID, "assembled_w6_in"])
def test_html_is_self_contained(reports, name):
    page = reports[name]["report.html"]
    p = _Tags()
    p.feed(page)
    assert p.tags <= ALLOWED_TAGS            # нет script, link, img, iframe, object, embed, video, audio, source
    assert p.attrs <= ALLOWED_ATTRS          # нет src, srcset, style и обработчиков событий
    assert p.links and all(x.startswith("#") for x in p.links)   # ссылки только внутри документа
    style = page[page.index("<style>"):page.index("</style>")]
    assert "url(" not in style and "@import" not in style and "@font-face" not in style
    assert "http://" not in page and "https://" not in page


def test_html_links_point_to_existing_anchors(reports):
    page = reports["bundle_valid"]["report.html"]
    anchors = set(re.findall(r' id="([^"]+)"', page))
    targets = set(re.findall(r'href="#([^"]+)"', page))
    assert targets and targets <= anchors


ALLOWED_IMPORTS = {"__future__", "argparse", "collections", "dataclasses", "decimal", "hashlib", "html", "json", "math",
                   "pathlib", "re", "sys", "mc_contracts", "mc_report"}
ALLOWED_CONTRACTS = {"mc_contracts.hashing", "mc_contracts.validate"}


def test_code_has_no_network_clock_or_foreign_imports():
    """Сетевых модулей и часов в коде нет: список импортов закрытый, проверяется по дереву разбора."""
    assert len(SOURCES) >= 6
    for path in SOURCES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = ["mc_report" if node.level else node.module]
            else:
                continue
            for name in names:
                assert name.split(".")[0] in ALLOWED_IMPORTS, f"{path.name}: {name}"
                if name.startswith("mc_contracts"):
                    assert name in ALLOWED_CONTRACTS, f"{path.name}: {name}"
        text = path.read_text(encoding="utf-8")
        for needle in ("http://", "https://", "urlopen", "os.environ", "getenv"):
            assert needle not in text, f"{path.name}: {needle}"


# ---------- менее частые состояния пакета ----------

def test_selected_but_not_executed_measurement_is_the_next_step():
    from .helpers import selected_not_executed_handoff
    bundle = assemble_docs([("x", selected_not_executed_handoff())])
    journal = bundle["journal"]
    assert journal[-1]["action"] == "measurement_selected" and journal[-1]["refs"] == ["msr_wholesale_cost"]
    text = build_report(bundle)["report.md"]
    assert "### Измерение `msr_wholesale_cost`" in part(text, 3) and "выбрано (`selected`)" in part(text, 3)
    assert "исследование продолжается" in part(text, 5) and "**Какое измерение:** `msr_wholesale_cost`" in part(text, 5)


def test_depends_on_reading_lists_readings_and_next_step():
    from .helpers import depends_on_reading_handoff
    text = build_report(assemble_docs([("x", depends_on_reading_handoff())], "data_unavailable"))["report.md"]
    sixth = part(text, 6)
    assert "отказ: вывод зависит от прочтения утверждения" in sixth
    assert "**Прочтения утверждения:**" in sixth and "к предыдущему месяцу" in sixth and "прошлого года" in sixth
    assert "**Следующий шаг:** выбрать одно прочтение утверждения" in sixth
    assert "**Утверждение** `clm_price_rise`" in part(text, 5)


def test_refuted_claim_shows_calculation_but_not_the_unverified_claimed_number():
    from .helpers import refuted_handoff
    text = build_report(assemble_docs([("x", refuted_handoff())], "data_unavailable"))["report.md"]
    sixth = part(text, 6)
    block = sixth[sixth.index("### PROOF ENGINE"):sixth.index("### BLINDSPOT")]
    assert "опровергнуто (`refuted`)" in block and "не пройдена (`fail`)" in block
    assert "выросла на ⟨число не из реестра⟩% к сентябрю" in block
    assert "пересчёт даёт 25 [calc_price_change_a], заявлено ⟨число не из реестра⟩" in block
    assert "**Заявленное значение:** число записи утверждения в отчёт не подставляется" in block
    assert "30" not in re.sub(r"\d{4}-\d{2}-\d{2}T[\d:]+Z", "", block)  # заявленное число в отчёт не попало


def test_unusual_but_valid_records_are_rendered_and_traced():
    from .helpers import unusual_records_handoff
    bundle = assemble_docs([("x", unusual_records_handoff())], "data_unavailable")
    files = build_report(bundle)              # внутри — проверка прослеживаемости; нарушение дало бы ReportError
    text = files["report.md"]
    assert "**Вопрос** `q_second`" in part(text, 1) and "### Вердикт по вопросу `vrd_second`" in part(text, 4)
    assert "с \\*разметкой\\* и \\`кодом\\` \\[в скобках\\] \\<b\\>тег\\</b\\> \\#⟨число не из реестра⟩" in text
    assert "| `obs_quality_a` |" in text and "категория высокая (⟨число не из реестра⟩ из ⟨число не из реестра⟩)" in text
    assert "−1250,5 [obs_delta_a] UZS/кг" in text and "неопределённость указана в записи" not in part(text, 9)
    limits = next(x for x in text.splitlines() if "пороги:" in x)
    assert "2,0 [calc_cost_outcome:dead_zone]" in limits                     # число из текста равно параметру расчёта
    assert "и ⟨число не из реестра⟩; диапазон 15000 [obs_cost_a_sep]-19000 [obs_cost_a_oct]" in limits
    assert "`calc_cost_outcome`" in limits and "obs\\_missing\\_⟨число не из реестра⟩" in limits
    assert "⟨дата не из пакета⟩" in limits
    assert "значение параметра не подставляется" in text and "текст с числом" not in text
    trace = json.loads(files["trace.json"])
    hidden = {(h["record"], h["token"]) for h in trace["hidden_text_numbers"]}
    assert ("vrd_second", "−5") in hidden and ("vrd_second", "2031-01-01") in hidden and ("hyp_cost", "2") in hidden


def test_violated_sampling_precondition_is_shown_and_guarantee_not_claimed():
    """Отрицательный контроль W5: предпосылка нарушена, определённый вердикт не выдаётся."""
    from .helpers import as_handoff
    doc = as_handoff(valid("bundle_valid"))
    verdict = record(doc, "vrd_detector_fnr")
    verdict["error_control"]["preconditions"][1]["status"] = "violated"
    reseal(verdict)
    text = build_report(assemble_docs([("x", doc)], "data_unavailable"))["report.md"]
    blind = part(text, 6)
    blind = blind[blind.index("### BLINDSPOT"):]
    assert "(`sample_matches_committed_draw`) | нарушена (`violated`)" in blind
    assert "отказ: данных недостаточно (`insufficient_evidence`)" in blind and "поддержано" not in blind


def test_two_questions_keep_their_own_answers():
    from .helpers import unusual_records_handoff
    text = build_report(assemble_docs([("x", unusual_records_handoff())], "data_unavailable"))["report.md"]
    row = next(x for x in part(text, 2).splitlines() if x.startswith("| `hyp_demand` |"))
    assert "`q_cost_only`: `demand_driven`; `q_second`: `demand_driven`" in row
    assert part(text, 5).count("**Вопрос** `q_") == 2


def test_mixed_data_basis_keeps_the_synthetic_mark():
    from .helpers import as_handoff
    doc = as_handoff(valid("bundle_valid"))
    for oid in ("obs_cost_a_sep", "obs_cost_a_oct"):
        obs = record(doc, oid)
        obs["synthetic"] = False
        reseal(obs)
    question = record(doc, "vrd_cost_only")
    question["data_basis"] = "mixed"
    reseal(question)
    text = build_report(assemble_docs([("x", doc)], "data_unavailable"))["report.md"]
    assert text.splitlines()[0].endswith("· **СИНТЕТИКА**")
    assert "> **СИНТЕТИКА** Основание вердикта: смешанные данные, среди них синтетические (`mixed`)" in part(text, 4)
    rows = [x for x in part(text, 9).splitlines() if x.startswith("| `obs_")]
    real = [x for x in rows if x.endswith("| нет |")]
    assert len(rows) == 10 and len(real) == 2 and all("`wholesale_cost`" in x for x in real)
    assert all(x.endswith("| да |") for x in rows if x not in real)


def test_next_step_section_is_not_collapsed_in_html(reports):
    page = reports["bundle_valid"]["report.html"]
    fifth = page[page.index('id="sec-5"'):page.index('id="sec-6"')]
    assert "<details>" not in fifth and "Чья санкция:" in fifth and "Сколько записей:" in fifth
