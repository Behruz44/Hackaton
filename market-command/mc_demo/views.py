"""Экраны рабочего места: состояние сервера, общие блоки, «Мониторинг», «Журнал», «Границы» и разбор запроса.

Экраны с вердиктами («Расследование», «Проверка утверждения», «Слепая зона») — в mc_demo.verdicts.
Каждый экран — HTML-фрагмент, собранный из строчных элементов: число появляется только вместе с источником.
"""
from __future__ import annotations

import hashlib
import html
import importlib
import json
import math
import re
from pathlib import Path
from urllib.parse import urlencode

from mc_ai.screen import DEFAULT_INBOX, Inbox
from mc_model.declared import VERSION as MODEL_VERSION
from mc_mvp import workbench as workbench_logic
from mc_report.doc import CODE_OK, rich_digits
from mc_report.report import PARAM_OK, View, is_number, role_of

from . import signals as signal_files
from .cases import CASES_DIR, ROOT, Rejected, load_cases
from .i18n import LANGS, ROLES_UZ, tr
from .monitor import REAL_DIR, SAMPLE_DIR, Monitor, MonitorError
from .pipeline import Checked, load_claims, load_static, run_variant
from .real import REAL_ID, RealCases, RealError
from .render import (
    DIGITS,
    MAX_SERIES,
    Badge,
    Code,
    Ctx,
    Date,
    Lit,
    Small,
    Source,
    Tid,
    hero_flag,
    inline,
    kv,
    line_chart,
    name,
    number,
    p,
    plaque,
    section,
    spans,
    strong,
    table,
    ul,
)

SCREENS = ("home", "workbench", "monitor", "signals", "investigation", "proof", "blindspot", "journal", "limits")
QUALITY_FILE = "evidence/w2/open_large_core_0_4_0.json"  # W0 при интеграции волны 3: оценка ядра 0.4.0, прежний файл относился к ядру 0.3.0
MODEL_FILE = "evidence/integration/model_structure.json"   # структура модели по совместным исходам (из оракула W2); W0 при интеграции волны 3
# закрытая финальная оценка 28.11 (ядро freeze-core-1.0, протокол 1.0.1): решение по критериям и агрегаты report_strict
FINAL_DECISION_FILE = "evidence/w2/final_decision_1_0.json"
FINAL_REPORT_FILE = "evidence/w2/final_report_1_0.json"
FINAL_RESULTS = ("PASS", "FAIL")
FINAL_NOISE = ("noise=0", "noise=1", "noise=2")   # уровни шума финального набора: ключи слоёв report_strict
QUALITY_GROUPS = (("overall", "str_overall"), ("stratum=in_family", "str_in_family"),
                  ("stratum=out_of_model", "str_out_of_model"), ("stratum=contradiction", "str_contradiction"))
QUALITY_METRICS = ("coverage", "wrong_among_determinate", "wrong_among_all", "unnecessary_refusal_among_resolvable",
                   "missed_alarm_among_determinate_alarm_strata", "false_alarm_among_in_family",
                   "core_failure_among_all")


class DemoView(View):
    """Пакет для показа. Полное название товара из записей, в котором есть цифры («мука 1-го сорта»),
    показывается строкой данных целиком, а не разбирается на числа; проверка ищет такую строку в записях."""

    def __init__(self, bundle: dict, names=()):
        super().__init__(bundle)
        found = {self.case["market_object"]["product"]} | set(names)
        found |= {o["entity"]["product"] for o in self.of("observation")}
        found |= {o["source"]["name"] for o in self.of("observation")}
        self.names = sorted((x for x in found if isinstance(x, str) and DIGITS & set(x)), key=len, reverse=True)

    def text(self, value, owner, fld, also=()) -> list:
        value = str(value)
        for x in self.names:
            i = value.find(x)
            if i >= 0:
                return (self.text(value[:i], owner, fld, also) + [Lit(x)]
                        + self.text(value[i + len(x):], owner, fld, also))
        return super().text(value, owner, fld, also) if value else []


def _source(root: Path, rel: str) -> dict | None:
    """JSON-файл доказательств: содержимое, путь и хеш. Нечитаемый файл не мешает запуску."""
    path = root / rel
    if not path.is_file():
        return None
    raw = path.read_bytes()
    try:
        doc = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return {"rel": rel, "sha256": hashlib.sha256(raw).hexdigest(), "doc": doc} if isinstance(doc, dict) else None


class State:
    """Всё, что сервер читает при запуске: случаи, данные мониторинга, пакет из передач и файлы с оценками."""

    def __init__(self, data_dir: Path | None = None, cases_dir: Path | None = None, root: Path = ROOT,
                 signals_path: Path | None = None, claims_paths: tuple = (), journal_path: Path | None = None,
                 ai_docs: Path | None = None, ai_live: bool = False):
        self.root = root
        # AI document input (mc_ai): the operator's inbox folder and the live-mode flag, both from the command line
        self.ai_inbox = Inbox(ai_docs if ai_docs is not None else DEFAULT_INBOX)
        self.ai_live = bool(ai_live)
        # F9: самопроверка при старте (замороженное ядро, данные, версии, модули) и журнал запусков функций
        self.selfcheck = workbench_logic.selfcheck(root)
        self.journal = workbench_logic.Journal(journal_path) if journal_path is not None else None
        # F7: шаги текущей работы — строки журнала после запуска сервера; результаты шагов и отметки «в деле» —
        # в памяти этого процесса (mc_demo.workbench.CaseSession), каждая сверяется со строкой журнала по хешу
        self.journal_start = self.journal.count() if self.journal is not None else 0
        self.case_session = None
        self.signals_path = signals_path
        self.signals = signal_files.load(root, signals_path)
        self.cases = load_cases(cases_dir or CASES_DIR)
        self.real, self.real_error = None, None
        try:
            self.real = RealCases(root)
        except RealError as exc:
            self.real_error = str(exc)
        self.default_case = REAL_ID if self.real is not None else next(iter(self.cases))
        self.monitor, self.monitor_error, self.monitor_fallback = None, None, None
        folders = [data_dir] if data_dir is not None else [REAL_DIR, SAMPLE_DIR]   # образец — запасной режим
        for folder in folders:
            try:
                self.monitor = Monitor(folder, root)
                break
            except (MonitorError, OSError, ValueError, KeyError, TypeError) as exc:
                self.monitor_error = str(exc)
        if self.monitor is not None and self.monitor_error and data_dir is None:
            self.monitor_fallback = self.monitor_error
        self.static = load_static(root)
        self.claims_paths = tuple(claims_paths)
        self.claims = load_claims(root, self.claims_paths)   # реальные утверждения W4; пока их нет — список пуст
        self.quality = _source(root, QUALITY_FILE)
        self.model = _source(root, MODEL_FILE)
        self.final_decision = _source(root, FINAL_DECISION_FILE)
        self.final_report = _source(root, FINAL_REPORT_FILE)

    def params(self) -> dict[str, list[str]]:
        """Белый список: имя параметра запроса -> допустимые значения. Параметры случая зависят от случая."""
        out = {"lang": list(LANGS), "case": ([REAL_ID] if self.real is not None else []) + list(self.cases)}
        if self.monitor is not None:
            out["product"] = list(self.monitor.products)
        return out

    def case(self, case_id: str):
        if case_id == REAL_ID and self.real is not None:
            return self.real
        if case_id in self.cases:
            return self.cases[case_id]
        raise Rejected("case: значение вне объявленного списка")


# ---------- общие блоки ----------

def code(s) -> list:
    """Идентификатор вне пакета: код, если строка годится, иначе строка данных."""
    s = str(s)
    return [Code(s)] if CODE_OK.fullmatch(s) else [Lit(s)]


def fn_name(ctx: Ctx, function: str) -> str:
    key = "fn_" + function
    try:
        return ctx.t(key)
    except KeyError:
        return ctx.t("fn_other")


def label(ctx: Ctx, prefix: str, value: str, fallback: str | None = None) -> str:
    """Перевод значения перечисления; неизвестное значение показывается запасной строкой, код — рядом."""
    try:
        return ctx.t(prefix + value)
    except KeyError:
        return ctx.t(fallback) if fallback else ""


def enum(ctx: Ctx, prefix: str, value: str, fallback: str | None = None) -> list:
    """Значение перечисления: перевод и код записи в скобках."""
    text = label(ctx, prefix, value, fallback)
    return spans(text, " (", ctx.v.ident(value), ")") if text else ctx.v.ident(value)


def value(ctx: Ctx, rid: str) -> list:
    """Значение наблюдения или расчёта с единицей измерения."""
    v = ctx.v
    r = v.recs.get(rid)
    if r is None or r["type"] not in ("observation", "calculation"):
        return spans(ctx.t("o_missing"))
    if r["type"] == "observation":
        if not is_number(r["value"]):
            return v.text(r["category"], r, "category")
        return spans(number(Source(rid, "value", r["value"])), " ", v.text(r["unit"], r, "unit"))
    return spans(number(Source(rid, "output.value", r["output"]["value"])), " ",
                 v.text(r["output"]["unit"], r, "output.unit"))


def params(ctx: Ctx, c: dict) -> list:
    v, items = ctx.v, []
    for k in sorted(c["params"]):
        x = c["params"][k]
        if is_number(x) and PARAM_OK.fullmatch(k):
            items.append(spans(v.ident(k), " = ", number(Source(c["id"], f"params.{k}", x))))
    out: list = []
    for i, item in enumerate(items):
        out += spans(", " if i else None, item)
    return out


def role(ctx: Ctx, function: str, i: int) -> str:
    ru = role_of(function, i)
    return ru if ctx.lang == "ru" else ROLES_UZ.get(ru, ctx.t("o_input"))


def record_origin(ctx: Ctx, rid: str) -> str:
    """Блок «откуда» для числа из пакета: запись, расчёт из реестра, входы, параметры, хеш."""
    v, t = ctx.v, ctx.t
    r = v.recs.get(rid) if v is not None else None
    if r is None or r["type"] not in ("observation", "calculation"):
        return p(ctx, code(rid), " — ", t("o_missing"))
    if r["type"] == "observation":
        per, src, raw = r["observed_period"], r["source"], r.get("raw_ref")
        return kv(ctx, [
            (t("record"), spans(v.ident(rid), " — ", t("observation"), " ",
                                Badge(t("synthetic")) if r["synthetic"] else None)),
            (t("value"), value(ctx, rid)),
            (t("variable"), v.ident(r["variable"], r, "variable")),
            (t("region"), v.ident(r["entity"]["region"], r, "entity.region")),
            (t("period"), spans(v.date(per["start"]), " — ", v.date(per["end"]))),
            (t("o_source"), spans(v.text(src["name"], r, "source.name"), " · ", code(src["ref"]))),
            (t("o_available"), v.date(r["available_at"])),
            (t("o_retrieved"), v.date(r["retrieved_at"])),
            (t("o_raw"), spans(code(raw["locator"]), " · ", code(raw["sha256"])) if raw else None),
            (t("hash"), v.ident(r["content_hash"])),
        ])
    fn = r["function"]["name"]
    inputs = [spans(role(ctx, fn, i), ": ", v.ident(x), " — ", value(ctx, x)) for i, x in enumerate(r["inputs"])]
    return kv(ctx, [
        (t("record"), spans(v.ident(rid), " — ", t("o_registry"))),
        (t("value"), value(ctx, rid)),
        (t("calc"), spans(fn_name(ctx, fn), " (", v.ident(fn, r, "function.name"), "), ", t("o_version"), " ",
                          v.ident(r["function"]["version"], r, "function.version"))),
        (t("params"), params(ctx, r)),
        (t("o_as_of"), v.date(r["as_of"])),
        (t("hash"), v.ident(r["content_hash"])),
    ]) + (f'<p class="sub">{html.escape(t("inputs"))}</p>' + ul(ctx, inputs) if inputs else "")


def json_number(ctx: Ctx, key: str, source: dict, path: str, decimals: int | None = None):
    """Число из JSON-файла: источник json:<ключ файла>:<путь>; блок «откуда» называет файл, хеш и путь."""
    x = source["doc"]
    for part in path.split("."):
        x = x[int(part)] if isinstance(x, list) else x[part]
    if not is_number(x):
        return None
    tag = f"json:{key}:{path}"

    def build(c: Ctx) -> str:
        return kv(c, [
            (c.t("record"), spans(Code(tag), " — ", c.t("o_json"))),
            (c.t("value"), [number(ext)]),
            (c.t("file"), code(source["rel"])),
            (c.t("hash"), code("sha256:" + source["sha256"])),
            (c.t("path"), code(path)),
        ])

    ext = ctx.ext(tag, x, build)
    return number(ext, decimals)


def check_line(ctx: Ctx, checked: Checked) -> str:
    """Строка «проверено двумя независимыми реализациями: OK/отказ» с результатом каждой проверки."""
    t = ctx.t

    def mark(problems) -> str:
        return t("ok") if not problems else t("refused")

    cls = "ok" if checked.ok else "bad"
    head = (f'<p class="check {cls}"><strong>{html.escape(t("verified"))}: {mark(not checked.ok)}</strong> '
            f'<span class="parts">{html.escape(t("chk_contracts"))} <code>mc_contracts.validate</code> — '
            f'{mark(checked.contracts)}; {html.escape(t("chk_verify"))} <code>mc_verify.check</code> — '
            f'{mark(checked.verify)}</span></p>')
    problems = [rich_digits(x, "check", "finding") for x in (checked.contracts + checked.verify)[:8]]
    return head + (ul(ctx, problems, "problems") if problems else "")


def failure(ctx: Ctx, checked: Checked) -> str:
    """Пакет не получен: этап и причина; цифры сообщения скрываются, потому что источника в записях у них нет."""
    t = ctx.t
    stage = label(ctx, "stage_", checked.stage or "", None) or ""
    body = p(ctx, strong(stage), ": ", rich_digits(checked.error or "", "pipeline", "error"))
    return section(ctx, t("pipeline_failed"), body, "alarm")


def synthetic_banner(ctx: Ctx, view: View) -> str:
    """Плашка пакета: синтетические или реальные данные."""
    return plaque(ctx, "synthetic", ctx.t("syn_bundle")) if view.synthetic else plaque(ctx, "real", ctx.t("real_bundle"))


# ---------- «Мониторинг» ----------

TABLE_PERIODS = 12   # в таблицах — последние периоды; все значения остаются на графике, точки нажимаются
NOT_CPI = ("idx_not_cpi", "idx_no_weights", "idx_stores_only", "idx_republic_avg", "idx_feed")


def monitor_banner(ctx: Ctx, m: Monitor, fallback: str | None = None) -> str:
    """Пометка происхождения: всегда на экране. Для данных Статкомитета — источник, снимок и хеш из записей W1."""
    t = ctx.t
    files = []
    for key in ("index", "prices"):
        f = m.files.get(key)
        if f:
            files += spans(" · ", code(f["name"]), " ", code("sha256:" + f["sha256"]))
    first = next((r for r in m.records.values() if r["type"] == "observation"), None) if m.kind == "statcom" else None
    if first is not None:
        raw = first.get("raw_ref") or {}
        head = f'<span class="badge real">{html.escape(t("real_badge"))}</span> ' + inline(ctx, spans(
            t("mon_publisher"), ", ", name(first["source"]["name"]), "; ", t("mon_snapshot"), " ",
            ctx.v.date(first["retrieved_at"])))
        if raw.get("sha256"):   # design: the raw file hash joins the file hashes in the technical line
            files = spans(t("mon_raw"), " ", code(raw["sha256"]), *files)
        cls = "real"
    elif m.kind == "statcom":
        head = html.escape(t("mon_statcom")) + " " + inline(ctx, name(m.snapshot or ""))
        cls = "real"
    else:
        key = "mon_synthetic" if m.kind == "synthetic" else "mon_undeclared"
        head = f'<span class="badge syn">{html.escape(t("synthetic"))}</span> {html.escape(t(key))}'
        cls = "syn"
    extra = f'<span class="files">{inline(ctx, spans(" ", t("mon_fallback"), ": ", rich_digits(fallback, "monitor", "error")))}</span>' \
        if fallback else ""
    return f'<p class="origin-note {cls}">{head}<span class="files techline">{inline(ctx, files)}</span>{extra}</p>'


def cell_number(ctx: Ctx, m: Monitor, cell, facts: list):
    """Число из плоского файла; блок «откуда» называет файл, его хеш, строку и столбец."""
    f = m.files[cell.file]

    def build(c: Ctx) -> str:
        return kv(c, [
            (c.t("record"), spans(Code(cell.tag), " — ", c.t("o_cell"))),
            (c.t("value"), [number(ext)]),
            *[(c.t(k), val) for k, val in facts],
            (c.t("file"), code(f["name"])),
            (c.t("hash"), code("sha256:" + f["sha256"])),
            (c.t("column"), code(cell.column)),
        ])

    ext = ctx.ext(cell.tag, cell.value, build)
    return number(ext)


def index_number(ctx: Ctx, m: Monitor, row: dict, title: str):
    """Значение индекса: запись расчёта из передачи W1, если она есть, иначе ячейка файла."""
    if row["calc"] and row["calc"] in m.records:
        return number(Source(row["calc"], "output.value", m.records[row["calc"]]["output"]["value"]))
    return cell_number(ctx, m, row["value"], [("period", [Date(row["period"])]), ("basket", name(title))])


def pivot(ctx: Ctx, periods: list[str], series: list[tuple[str, dict]], caption: str = "") -> str:
    header = [ctx.t("period")] + [name(title) for title, _ in series]
    shown = list(reversed(periods))[:TABLE_PERIODS]
    rows = [[[Date(per)]] + [[pts[per]] if per in pts else spans(ctx.t("no_value")) for _, pts in series]
            for per in shown]
    note = p(ctx, ctx.t("table_recent"), cls="note") if len(periods) > len(shown) else ""
    return ("<div>" + table(ctx, header, rows, numeric=range(1, len(series) + 1), cls="data", caption=caption) + note
            + "</div>")


def audit_block(ctx: Ctx, m: Monitor) -> str:
    """Аудит данных: только факты из файла аудита W1, у каждого числа — путь в файле."""
    t, a, f = ctx.t, m.audit, m.files["audit"]
    src = {"doc": a, "rel": f["name"], "sha256": f["sha256"]}

    def n(path: str):
        try:
            return json_number(ctx, "audit", src, path)
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    def row(key: str, *parts):
        return (t(key), spans(*parts)) if all(x is not None for x in parts) else None

    grid = a.get("grid", {}) if isinstance(a, dict) else {}
    cyr = a.get("alphabets", {}).get("cyrillic_letter_in_period_keys", {})
    keys = cyr.get("keys") if isinstance(cyr.get("keys"), list) else []
    units = a.get("units", {}).get("by_unit", [])
    unit_items = []
    for i, u in enumerate(units if isinstance(units, list) else []):
        k = n(f"units.by_unit.{i}.series")
        if isinstance(u, dict) and isinstance(u.get("unit"), str) and k is not None:
            unit_items.append(spans(name(u["unit"]), " — ", k))
    definition = a.get("thresholds", {}).get("definitions", {}).get("jump")
    rows = [
        row("aud_series", n("counts.series")),
        row("aud_points", n("counts.points"), " ", t("aud_of"), " ", n("counts.grid_cells")),
        row("aud_grid", n("grid.periods"), "; ", [Date(str(grid.get("first", "")))], " — ", [Date(str(grid.get("last", "")))])
        if grid.get("first") and grid.get("last") else None,
        row("aud_absent", n("counts.absent_cells"), ": ", t("aud_leading"), " ", n("counts.absent_leading"), ", ",
            t("aud_internal"), " ", n("counts.absent_internal"), ", ", t("aud_trailing"), " ", n("counts.absent_trailing")),
        row("aud_series_absent", n("counts.series_with_absent"), "; ", t("aud_complete"), " ", n("counts.series_complete")),
        row("aud_cyr", n("alphabets.cyrillic_letter_in_period_keys.count"), "; ", t("aud_places"), " ",
            n("alphabets.cyrillic_letter_in_period_keys.places"),
            spans("; ", t("aud_example"), " ", code(keys[0])) if keys and isinstance(keys[0], str) else []),
        (t("aud_units"), _joined(unit_items, "; ")) if unit_items else None,
        row("aud_jumps", n("counts.jumps"), ": ", t("aud_seasonal"), " ", n("jumps.by_class.seasonal"), ", ",
            t("aud_nonseasonal"), " ", n("jumps.by_class.nonseasonal"), "; ", t("aud_gross"), " ", n("counts.gross_jumps")),
        (t("aud_jump_def"), name(definition)) if isinstance(definition, str) else None,
        row("aud_duplicates", n("counts.duplicates"), "; ", t("aud_unit_changes"), " ", n("counts.unit_changes")),
        (t("file"), spans(code(f["name"]), " ", code("sha256:" + f["sha256"]))),
    ]
    return kv(ctx, [r for r in rows if r is not None], "audit")


def monitor_view(state: State, lang: str, query: dict) -> str:
    m = state.monitor
    if m is None:
        ctx = Ctx(lang)
        body = p(ctx, rich_digits(state.monitor_error or "", "monitor", "error"))
        return section(ctx, ctx.t("mon_error"), body, "alarm")
    ctx = Ctx(lang, DemoView(m.handoff) if m.handoff is not None else None, lazy="w1" if m.handoff is not None else None)
    t = ctx.t
    real = m.kind == "statcom"
    badge = None if real else t("synthetic")
    out = [monitor_banner(ctx, m, state.monitor_fallback)]

    short = {b: m.title(b).split(":")[0] for b in m.baskets}
    periods = sorted({r["period"] for r in m.index})
    series = [(short[b], {r["period"]: index_number(ctx, m, r, short[b]) for r in m.index if r["basket"] == b})
              for b in m.baskets]
    caption = t("idx_caption") if real else ""   # подпись стоит у графика, у каждой таблицы значений и в блоке «откуда»
    left = line_chart(ctx, periods, series, t("mon_index_title"), caption) + p(ctx, t("chart_note"), cls="note")
    if len(series) > MAX_SERIES:
        left += p(ctx, t("chart_capped"), cls="note")
    bases = sorted({r["base"] for r in m.index if r["base"]})
    if real:   # «чем индекс не является» — рядом с графиком (в узкой колонке — под ним), порядок блоков прежний
        limits = p(ctx, strong(t("idx_not_title")), cls="sub") + ul(ctx, [spans(t(k)) for k in NOT_CPI], "claims")
        limits += p(ctx, t("idx_limits"), " ", Code("mc_data/INDEX.md"),
                    spans("; ", t("idx_base"), " ", _joined([[Date(b)] for b in bases])) if bases else None, cls="note")
        left = f'<div class="figpair"><div>{left}</div><div>{limits}</div></div>'
    layout = "split" if len(series) <= 3 else "stack"   # широкая таблица не делит строку с графиком
    body = f'<div class="{layout}"><div>{left}</div>{pivot(ctx, periods, series, caption)}</div>'
    last = periods[-1] if periods else None
    items = [[name(m.title(r["basket"])), [cell_number(ctx, m, r["items"], [("period", [Date(r["period"])]),
                                                                            ("basket", name(m.title(r["basket"])))])]]
             for b in m.baskets for r in m.index if r["basket"] == b and r["period"] == last and r["items"] is not None]
    if items:
        body += p(ctx, t("latest_items"), ": ", Date(last), cls="sub")
        body += table(ctx, [t("basket"), t("items")], items, numeric=(1,), cls="data narrow")
    out.append(section(ctx, t("mon_index_title"), body, badge=badge or t("real_badge"),
                       badge_cls="syn" if badge else "real"))

    if m.audit is not None and "audit" in m.files:
        out.append(f'<details class="record audit"><summary><span class="pm" aria-hidden="true"></span>'
                   f'{html.escape(t("aud_title"))}</summary>{p(ctx, t("aud_note"), cls="note")}{audit_block(ctx, m)}'
                   f'</details>')

    if m.prices:
        product = query.get("product") or m.products[0]
        rows = [r for r in m.prices if r["product"] == product]
        variables = sorted({r["variable"] for r in rows})
        keys = sorted({(r["region"], r["variable"]) for r in rows})
        periods = sorted({r["period"] for r in rows})
        series = []
        for region, variable in keys:
            title = region if len(variables) == 1 else f"{region} · {variable}"
            series.append((title, {r["period"]: cell_number(ctx, m, r["value"], [
                ("period", [Date(r["period"])]), ("product", name(product)), ("region", name(region)),
                ("variable", code(variable)), ("unit", name(r["unit"]))])
                for r in rows if (r["region"], r["variable"]) == (region, variable)}))
        picks = "".join(
            f'<button type="button" class="pick{" on" if x == product else ""}" data-param="product" '
            f'data-v="{html.escape(x)}">{inline(ctx, name(x))}</button>' for x in m.products)
        units = sorted({r["unit"] for r in rows})
        facts = kv(ctx, [(t("product"), name(product)),
                         (t("variable"), _joined([code(x) for x in variables])),
                         (t("unit"), _joined([name(x) for x in units]))], "inlinekv")
        body = f'<div class="picks">{picks}</div>' + facts
        if len(series) > MAX_SERIES:
            body += p(ctx, t("chart_capped"), cls="note")
        body += (f'<div class="split"><div>{line_chart(ctx, periods, series, t("mon_prices_title"))}</div>'
                 f'{pivot(ctx, periods, series)}</div>')
        out.append(section(ctx, t("mon_prices_title"), body, badge=badge or t("real_badge"),
                           badge_cls="syn" if badge else "real"))
    return "".join(out) + ctx.origins(record_origin)


# ---------- «Сигналы переноса издержек» ----------

MAX_LIST_ROWS = 36   # строк в раскрытии пары; длинные списки остаются в файле
BAD_KEY = set(".:;")  # имя поля с такими знаками не годится для идентификатора источника json:<файл>:<путь>


def data_plaque(ctx: Ctx, synthetic, example: bool = False) -> str:
    """Плашка происхождения по отметке файла: пример формата, синтетические или реальные данные."""
    t = ctx.t
    if example:
        return plaque(ctx, "example", t("example_note"))
    if synthetic is False:
        return plaque(ctx, "real")
    return plaque(ctx, "synthetic", None if synthetic is True else t("origin_undeclared"))


def scalar(ctx: Ctx, f, path: str, x) -> list:
    """Значение из файла сигналов: число — с источником, строка — дословно, остальное — словами."""
    if is_number(x):
        n = json_number(ctx, f.key, f.source, path)
        return [n] if n is not None else spans(ctx.t("no_value"))
    if isinstance(x, bool):
        return spans(ctx.t("yes") if x else ctx.t("no"))
    if isinstance(x, str):
        return name(x) if x else spans(ctx.t("no_value"))
    return spans(ctx.t("no_value") if x is None else ctx.t("sig_nested"))


def dict_table(ctx: Ctx, f, path: str, rows) -> str:
    """Список объектов из файла. Столбцы — имена полей, как их записал автор файла; перевода у них нет."""
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    keys: list[str] = []
    for r in rows:
        keys += [k for k in r if k not in keys and not BAD_KEY & set(k)]
    if not rows or not keys:
        return ""
    shown = rows[:MAX_LIST_ROWS]
    body = [[scalar(ctx, f, f"{path}.{j}.{k}", r.get(k)) for k in keys] for j, r in enumerate(shown)]
    numeric = [i for i, k in enumerate(keys) if any(is_number(r.get(k)) for r in shown)]
    out = table(ctx, [code(k) for k in keys], body, numeric=numeric, cls="data narrow")
    return out + (p(ctx, ctx.t("sig_rows_capped"), cls="note") if len(rows) > len(shown) else "")


def text_list(ctx: Ctx, items) -> str:
    items = [x for x in items if isinstance(x, str) and x] if isinstance(items, list) else []
    return ul(ctx, [name(x) for x in items]) if items else p(ctx, ctx.t("none_listed"), cls="note")


def pair_label(state: State, pid: str) -> list:
    """Название пары: для объявленных реальных пар — «товар ← вход», иначе идентификатор из файла."""
    pair = state.real.pairs.get(pid) if state.real is not None else None
    if pair is None:
        return code(pid)
    return spans(name(pair["product"]), " ← ", name(pair["input"]), Tid(" (", code(pid), ")"))


def signal_detail(state: State, ctx: Ctx, f, i: int, s: dict) -> str:
    """Раскрытие пары: объяснение (вклад по лагам, эпизоды, текст), ограничения, нужные данные."""
    t = ctx.t
    base = f"signals.{i}"
    ex = s.get("explanation") if isinstance(s.get("explanation"), dict) else {}
    out = [kv(ctx, [
        (t("sig_months"), scalar(ctx, f, f"{base}.n_months_used", s.get("n_months_used"))),
        (t("sig_lag"), scalar(ctx, f, f"{base}.lag_k", s.get("lag_k"))),
        (t("sig_p"), scalar(ctx, f, f"{base}.p_value", s.get("p_value"))),
    ], "inlinekv")]
    out.append(f'<h3>{html.escape(t("sig_explain"))}</h3>')
    out.append(p(ctx, name(ex["text"])) if isinstance(ex.get("text"), str) and ex["text"] else "")
    for key, title in (("by_lag", "sig_by_lag"), ("episodes", "sig_episodes")):
        block = dict_table(ctx, f, f"{base}.explanation.{key}", ex.get(key))
        if block:
            out.append(f'<p class="sub">{html.escape(t(title))}</p>{block}')
    out.append(f'<h3>{html.escape(t("sig_limits"))}</h3>' + text_list(ctx, s.get("limits")))
    out.append(f'<h3>{html.escape(t("sig_needed"))}</h3>' + text_list(ctx, s.get("needed_data")))
    details = s.get("details") if isinstance(s.get("details"), dict) else {}
    rows = [(code(k), scalar(ctx, f, f"{base}.details.{k}", x)) for k, x in details.items() if not BAD_KEY & set(k)]
    if rows:
        out.append(f'<h3>{html.escape(t("sig_details"))}</h3>'
                   + "<dl class=\"kv\">" + "".join(f"<dt>{inline(ctx, k)}</dt><dd>{inline(ctx, x)}</dd>" for k, x in rows)
                   + "</dl>")
    pid = s["pair_id"]
    if state.real is not None and pid in state.real.windows and not f.example:
        href = html.escape("/?" + urlencode({"screen": "investigation", "lang": ctx.lang, "pair": pid}))
        out.append(f'<p><a class="go" href="{href}">{html.escape(t("sig_to_case"))}</a></p>')
    head = spans(pair_label(state, pid), " — ", t("sig_open"))
    return f'<details class="sig"><summary>{inline(ctx, head)}</summary>{"".join(out)}</details>'


def signals_block(state: State, ctx: Ctx, f) -> str:
    """Один файл сигналов: подписи, происхождение, проверка хеша, таблица пар и раскрытие каждой пары."""
    t = ctx.t
    out = []
    if f.error:
        out.append(f'<p class="origin-note warn big"><strong>{html.escape(t("sig_caption"))}</strong></p>')
        return "".join(out) + p(ctx, strong(t("sig_error")), ": ", code(f.rel), " — ",
                                rich_digits(f.error, "signals", "error"), cls="check bad")
    doc = f.doc
    source = doc.get("source") if isinstance(doc.get("source"), dict) else {}
    viewed = f" {html.escape(t('sig_viewed'))}" if source.get("viewed_before_declaration") is True else ""
    out.append(signal_cards(state, ctx, doc))   # design: one card per pair first
    out.append(f'<p class="origin-note warn"><strong>{html.escape(t("sig_caption"))}</strong>{viewed}</p>')
    out.append(data_plaque(ctx, doc.get("synthetic"), f.example))
    if doc.get("not_a_legal_finding") is not True:
        out.append(p(ctx, t("sig_not_legal_missing"), cls="check bad"))
    proc = doc.get("procedure") if isinstance(doc.get("procedure"), dict) else {}
    fam = doc.get("family") if isinstance(doc.get("family"), dict) else {}
    hash_line = spans(strong(t("sig_hash_ok" if f.hash_ok else "sig_hash_bad")), "; ", t("sig_hash_recorded"), " ",
                      code(f.recorded_hash) if f.recorded_hash else t("no_value"),
                      spans("; ", t("sig_hash_computed"), " ", code(f.computed_hash))
                      if not f.hash_ok and f.computed_hash else None)
    state_cls = "ok" if f.hash_ok else "bad"
    prov = [f'<p class="check {state_cls}">{html.escape(t("sig_hash"))}: {inline(ctx, hash_line)}</p>']
    prov.append(kv(ctx, [
        (t("file"), spans(code(f.rel), " ", code("sha256:" + f.sha256))),
        (t("o_source"), spans(name(source["name"]) if isinstance(source.get("name"), str) else None,
                              spans(" · ", code(source["ref"])) if isinstance(source.get("ref"), str) else None)),
        (t("sig_procedure"), spans(code(proc["name"]) if isinstance(proc.get("name"), str) else None, " ",
                                   code(proc["version"]) if isinstance(proc.get("version"), str) else None)),
        (t("sig_family"), spans(t("alpha"), " ", scalar(ctx, f, "family.alpha", fam.get("alpha")), "; ", t("sig_method"), " ",
                                code(fam["method"]) if isinstance(fam.get("method"), str) else t("no_value"), "; ",
                                t("sig_family_size"), " ", scalar(ctx, f, "family.size", fam.get("size")))),
    ], "inlinekv"))
    verdict = t("sig_hash_ok" if f.hash_ok else "sig_hash_bad")
    out.append(f'<details class="record prov"{"" if f.hash_ok else " open"}><summary>'
               f'<span class="pm" aria-hidden="true"></span>{html.escape(t("sig_prov"))} · '
               f'{html.escape(t("sig_hash"))}: {html.escape(verdict)}</summary>'
               f'{"".join(prov)}</details>')
    expert = [p(ctx, t("sig_what"), " ", t("sig_cpt_note"), cls="note")]
    rows, classes = [], []
    for i, s in enumerate(doc["signals"]):
        base = f"signals.{i}"
        rows.append([pair_label(state, s["pair_id"]),
                     spans(strong(t("sig_" + s["status"])), Tid(" (", code(s["status"]), ")")),
                     *[spans("—") if s.get(k) is None else scalar(ctx, f, f"{base}.{k}", s.get(k))   # пусто: короткий прочерк
                       for k in ("cpt_up", "cpt_down", "asymmetry", "p_adjusted", "n_input_up", "n_input_down")]])
        classes.append("sg-" + s["status"])
    expert.append(table(ctx, [t("sig_pair"), t("sig_status"), t("sig_cpt_up"), t("sig_cpt_down"), t("sig_asym"),
                           t("sig_p_adj"), t("sig_up"), t("sig_down")], rows, numeric=(2, 3, 4, 5, 6, 7), cls="data",
                     row_cls=classes))
    expert.append(p(ctx, t("sig_fields_note"), cls="note"))
    expert += [signal_detail(state, ctx, f, i, s) for i, s in enumerate(doc["signals"])]
    out.append(f'<details class="record expert"><summary><span class="pm" aria-hidden="true"></span>'
               f'{html.escape(t("sig_expert"))}</summary>{"".join(expert)}</details>')
    return "".join(out)


SIGNAL_CARD = {"signal": "refusal", "no_signal": "result", "insufficient_data": "none"}


def signal_cards(state: State, ctx: Ctx, doc: dict) -> str:
    """One card per pair: check status, pair names, what the status means in plain words, link to its analysis."""
    t, cards = ctx.t, []
    for s in doc["signals"]:
        status = s["status"]
        pair = state.real.pairs.get(s["pair_id"]) if state.real is not None else None
        title = spans(*name(pair["product"]), " ← ", *name(pair["input"])) if pair else code(s["pair_id"])
        word = t("home_st_" + {"insufficient_data": "insufficient"}.get(status, status))
        href = html.escape("/?" + urlencode({"screen": "workbench", "lang": ctx.lang, "w.fn": "inv",
                                             "w.pair": s["pair_id"]}))
        go = (f'<a class="go" data-pair="{html.escape(s["pair_id"])}" href="{href}">{html.escape(t("sig_go"))}</a>'
              if pair else "")
        cards.append(f'<div class="sgc {SIGNAL_CARD.get(status, "none")}"><span class="sgc-st">{html.escape(word)}'
                     f'</span><b>{inline(ctx, title)}</b><p>{html.escape(t("sig_card_" + status))}</p>{go}</div>')
    return f'<div class="sg-board">{"".join(cards)}</div>'


def signals_view(state: State, lang: str) -> str:
    """Экран «Сигналы переноса издержек»: по секции на каждый файл сигналов; происхождение подписано в секции."""
    ctx = Ctx(lang)
    if not state.signals:
        return section(ctx, ctx.t("sig_title"), p(ctx, ctx.t("sig_none"), cls="note"))
    return ("".join(section(ctx, ctx.t("sig_title"), signals_block(state, ctx, f), cls="signals") for f in state.signals)
            + ctx.origins(record_origin))


def origin_view(state: State, lang: str, src: str, rid: str) -> str:
    """Блок «откуда» по запросу: запись передачи W1 с расчётом индекса. Источник и запись — из белого списка."""
    m = state.monitor
    if src != "w1" or m is None or m.handoff is None or rid not in m.records:
        raise Rejected("источник или запись вне объявленного списка")
    ctx = Ctx(lang, DemoView(m.handoff), lazy="w1")
    r = m.records[rid]
    note = p(ctx, strong(ctx.t("idx_caption")), cls="note") \
        if r["type"] == "calculation" and r["function"]["name"] == "jevons_index" else ""
    return f'<div class="origin">{note}{record_origin(ctx, rid)}</div>'


def _joined(items: list, sep: str = ", ") -> list:
    out: list = []
    for i, item in enumerate(items):
        out += spans(sep if i else None, item)
    return out


# ---------- «Журнал» ----------

def journal_table(ctx: Ctx, checked: Checked) -> str:
    t = ctx.t
    v = ctx.v
    rows = []
    for j in v.journal:
        stop = spans(" — ", label(ctx, "stop_", j["stop_condition"], None),
                     Tid(" (", v.ident(j["stop_condition"]), ")")) \
            if j["stop_condition"] else None
        rows.append([
            v.ident(j["id"]),
            v.date(j["at"]),
            spans(label(ctx, "act_", j["action"], None) or None, Tid(" (", v.ident(j["action"]), ")"), stop),
            _joined([v.ident(x) for x in j["refs"]]),
            v.text(j["reason"], None, "journal.reason"),
            v.ident(j["entry_hash"]),
        ])
    head = [t("entry"), t("time"), t("action"), t("refs"), t("jr_reason"), t("entry_hash")]
    return check_line(ctx, checked) + table(ctx, head, rows, cls="journal")


def journal_view(state: State, lang: str, case, selection: dict) -> str:
    out = []
    intro = Ctx(lang)
    t = intro.t
    out.append(f'<p class="origin-note warn">{html.escape(t("jr_restored"))}</p>'
               f'<p class="note">{html.escape(t("jr_chain"))}</p>')
    live = run_variant(case, selection)
    for ns, title, checked, extra in (("a", t("jr_live"), live, [Code(case.id)]),
                                      ("b", t("jr_static"), state.static, None)):
        if checked.bundle is None:
            out.append(failure(Ctx(lang), checked))
            continue
        ctx = Ctx(lang, DemoView(checked.bundle), ns=ns)
        head = spans(title, spans(": ", extra) if extra else None)
        synthetic = ctx.v.synthetic
        out.append(section(ctx, head, journal_table(ctx, checked), badge=ctx.t("synthetic" if synthetic else "real_badge"),
                           badge_cls="syn" if synthetic else "real") + ctx.origins(record_origin))
    return "".join(out)


# ---------- «Границы» ----------

def _at(doc, path: str):
    """Значение по пути в документе или None: нужно только для выбора числа знаков при показе."""
    x = doc
    for part in path.split("."):
        if not isinstance(x, dict) or part not in x:
            return None
        x = x[part]
    return x


def dmy(iso) -> str | None:
    """Дата файла ГГГГ-ММ-ДД в записи ДД.ММ.ГГГГ (заголовок закрытой оценки); проверка пересчитывает её из файла."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso) if isinstance(iso, str) else None
    return f"{m.group(3)}.{m.group(2)}.{m.group(1)}" if m else None


def short(x) -> int | None:
    """Знаков после запятой для показа доли тремя значащими цифрами; None — показать как есть (0,1; 0; 1)."""
    if not is_number(x) or x == 0 or float(x).is_integer():
        return None
    d = max(0, 2 - math.floor(math.log10(abs(x))))
    return None if round(x, d) == x else d


def fill(template: str, **parts) -> list:
    """Строка словаря с местами {имя}: порядок слов свой в каждом языке, числа и коды вставляются элементами."""
    out: list = []
    for i, piece in enumerate(re.split(r"\{(\w+)\}", template)):
        out += spans(piece) if i % 2 == 0 else spans(parts[piece])
    return out


def final_block(state: State, lang: str) -> str:
    """Закрытая финальная оценка: итог протокола, критерии оценщика и строки, которые сообщаются всегда.
    Все числа — из файлов решения и отчёта W2 (json:w2d, json:w2r), в коде чисел нет."""
    dec, rep = state.final_decision, state.final_report
    ctx = Ctx(lang, ns="z")
    t = ctx.t
    if dec is None or rep is None:
        return section(ctx, t("fin_title"), p(ctx, t("fin_missing")), "alarm")
    d, r = dec["doc"], rep["doc"]

    def n(key: str, src: dict, path: str, decimals: int | None = None):
        try:
            return json_number(ctx, key, src, path, decimals)
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    def frac(key: str, src: dict, path: str) -> list:
        """Числитель / знаменатель, доля и граница одной доли отчёта."""
        try:
            x = src["doc"]
            for part in path.split("."):
                x = x[part]
        except (KeyError, TypeError):
            x = None
        if not isinstance(x, dict):
            return [spans(t("fin_none"))] * 3
        cells = [n(key, src, f"{path}.{f}", short(x.get(f))) if is_number(x.get(f)) else None
                 for f in ("numerator", "denominator", "value", "upper_95")]
        cases = spans(cells[0], " / ", cells[1]) if cells[0] is not None and cells[1] is not None else spans(t("fin_none"))
        return [cases] + [[c] if c is not None else spans(t("denominator_zero")) for c in cells[2:]]

    criteria = [c for c in d.get("criteria", []) if isinstance(c, dict)]
    names = {c.get("id"): spans(label(ctx, "fc_", str(c.get("id")), "fc_other"), Tid(" (", code(c.get("id")), ")"))
             for c in criteria}
    overall = d.get("overall_protocol")
    failed = [names[x] for x in d.get("failed", []) if x in names]
    status = overall if overall in FINAL_RESULTS else t("fin_unknown")
    hero_body = (f'<div class="status">{html.escape(status)}</div>'
                 + p(ctx, t("fin_rule"), cls="kind")
                 + (p(ctx, strong(t("fin_failed")), cls="kind") + ul(ctx, failed, "failed") if failed else ""))
    kind = "alarm" if overall == "FAIL" else ("result" if overall == "PASS" else "refusal")
    body = f'<div class="hero {kind}">{hero_flag(ctx, kind, ctx.t("fin_flag"))}{hero_body}</div>'

    core, proto = r.get("core", {}), d.get("protocol", {})
    isolated = r.get("runner", {}).get("isolation", {}).get("network", {}).get("isolated")
    count = n("w2d", dec, "report.scenario_count")
    if (proto.get("status") == "sealed" and core.get("code_unchanged") is True and isolated is True
            and isinstance(proto.get("version"), str) and isinstance(core.get("tag"), str) and count is not None):
        body += p(ctx, *fill(t("fin_run"), pv=code(proto["version"]), core=code(core["tag"]), n=count), cls="facts")
    else:
        body += p(ctx, strong(t("fin_run_unconfirmed")), cls="check bad")

    rows, row_cls = [], []
    for i, c in enumerate(criteria):
        base = f"criteria.{i}"
        vals = c.get("values") if isinstance(c.get("values"), list) else []
        first = vals[0] if len(vals) == 1 and isinstance(vals[0], dict) else {}
        if is_number(first.get("numerator")) and is_number(first.get("denominator")):
            cases = spans(n("w2d", dec, f"{base}.values.0.numerator"), " / ", n("w2d", dec, f"{base}.values.0.denominator"))
        else:
            cases = spans(t("fin_none"))
        value = n("w2d", dec, f"{base}.value", short(c.get("value")))
        detail = None
        if c.get("id") == "core_cost":   # средние стоимости, из которых сложилась разность
            cost = "report_strict.overall.paired_cost_difference"
            core_mean = n("w2r", rep, f"{cost}.core_mean", short(_at(r, f"{cost}.core_mean")))
            base_mean = n("w2r", rep, f"{cost}.baseline_mean", short(_at(r, f"{cost}.baseline_mean")))
            if core_mean is not None and base_mean is not None:
                detail = fill(t("fin_cost_detail"), core=core_mean, base=base_mean)
        kind_text = label(ctx, "fk_", str(c.get("kind")), "fk_other")
        cell = spans(value if value is not None else t("fin_none"), Small(tuple(spans(kind_text))),
                     Small(tuple(detail)) if detail else None)
        threshold = n("w2d", dec, f"{base}.threshold", short(c.get("threshold")))
        result = c.get("result")
        rows.append([names[c.get("id")], cases, cell, [threshold] if threshold is not None else spans(t("fin_none")),
                     strong(result if result in FINAL_RESULTS else t("fin_unknown"))])
        row_cls.append("fin-fail" if result == "FAIL" else ("fin-pass" if result == "PASS" else ""))
    body += p(ctx, strong(t("fin_caption")), cls="sub")
    body += table(ctx, [t("fin_col_criterion"), t("fin_col_cases"), t("fin_col_value"), t("fin_col_threshold"),
                        t("fin_col_result")], rows, numeric=(1, 2, 3), cls="data final", row_cls=row_cls)

    # строки, которые протокол требует сообщать всегда, но без гарантии
    body += p(ctx, strong(t("fin_always")), cls="sub")
    strict = r.get("report_strict", {})
    noise_rows = [[code(key)] + frac("w2r", rep, f"report_strict.{key}.refusal_at_resolvable_noise_free.share")
                  for key in FINAL_NOISE if key in strict]
    noise_rows.append([spans(t("fin_noise_all"))] + frac("w2r", rep, "report_strict.overall.refusal_at_resolvable_noise_free.share"))
    body += table(ctx, [t("fin_noise"), t("fin_col_cases"), t("share"), t("upper")], noise_rows, numeric=(1, 2, 3),
                  cls="data", caption=t("fin_refusal_title"))
    det_rows = [[spans(t("fin_det_" + flag))] + frac("w2r", rep, f"report_strict.overall.missed_alarm_by_alarm_detectable.{flag}")
                for flag in ("true", "false")]
    body += table(ctx, [t("fin_detect"), t("fin_col_cases"), t("share"), t("upper")], det_rows, numeric=(1, 2, 3),
                  cls="data", caption=t("fin_missed_title"))
    w7 = next((x.get("measured_by") for x in d.get("criteria_outside_report", [])
               if isinstance(x, dict) and x.get("measured_by") == "W7"), None)
    if w7 is not None:
        body += p(ctx, *fill(t("fin_w7"), w=code(w7)), cls="note big")
    body += kv(ctx, [(t("q_source"), spans(code(dec["rel"]), " · ", code("sha256:" + dec["sha256"]))),
                     (t("q_source"), spans(code(rep["rel"]), " · ", code("sha256:" + rep["sha256"])))], "inlinekv")
    day = dmy(r.get("date"))
    title = spans(t("fin_title"), spans(" (", Date(day), ")") if day else None)
    return section(ctx, title, body, cls="final") + ctx.origins(record_origin)


def out_of_model_claim(state: State, ctx: Ctx) -> list:
    """Пункт «не утверждает надёжного обнаружения вне модели»; числа пропусков — из решения закрытой оценки,
    и только если критерий в файле не выполнен."""
    t, dec = ctx.t, state.final_decision
    criteria = dec["doc"].get("criteria", []) if dec is not None else []
    for i, c in enumerate(criteria):
        if not isinstance(c, dict) or c.get("id") != "core_out_of_family_missed_alarm" or c.get("result") != "FAIL":
            continue
        try:
            missed = json_number(ctx, "w2d", dec, f"criteria.{i}.values.0.numerator")
            determinate = json_number(ctx, "w2d", dec, f"criteria.{i}.values.0.denominator")
        except (KeyError, IndexError, TypeError, ValueError):
            break
        if missed is not None and determinate is not None:
            return fill(t("lim_out_of_model_final"), n=missed, d=determinate)
    return spans(t("lim_out_of_model"))


def quality_block(state: State, lang: str) -> str:
    """Измеренное качество: все числа — из файла оценки потока W2, в коде чисел нет."""
    q = state.quality
    ctx = Ctx(lang, ns="q")
    t = ctx.t
    if q is None:
        return section(ctx, t("lim_quality"), p(ctx, t("q_missing")))
    doc = q["doc"]
    facts = [(t("q_source"), spans(code(q["rel"]), " · ", code("sha256:" + q["sha256"])))]
    if isinstance(doc.get("label"), str) and doc["label"]:
        facts.append((t("name"), name(doc["label"])))
    if isinstance(doc.get("design_version"), str):
        facts.append((t("q_design"), code(doc["design_version"])))
    alpha = json_number(ctx, "w2", q, "alpha") if "alpha" in doc else None
    if alpha is not None:
        facts.append((t("q_alpha"), [alpha]))
    body = plaque(ctx, "synthetic", strong(t("q_plaque")), " ", t("q_note")) + kv(ctx, facts, "inlinekv")
    report = doc.get("report", {})
    for group, title_key in QUALITY_GROUPS:
        g = report.get(group)
        if not isinstance(g, dict):
            continue
        rows = []
        for metric in QUALITY_METRICS:
            mrec = g.get(metric)
            if not isinstance(mrec, dict):
                continue
            base_path = f"report.{group}.{metric}"
            cells = [json_number(ctx, "w2", q, f"{base_path}.{fld}") if is_number(mrec.get(fld)) else None
                     for fld in ("numerator", "denominator", "value", "upper_95")]
            rows.append([spans(t("m_" + metric))] + [[c] if c is not None else spans(t("denominator_zero"))
                                                     for c in cells])
        n = json_number(ctx, "w2", q, f"report.{group}.scenarios") if is_number(g.get("scenarios")) else None
        body += p(ctx, strong(t(title_key)), spans(" — ", t("q_scenarios"), ": ", n) if n is not None else None,
                  cls="sub")
        body += table(ctx, [t("indicator"), t("numerator"), t("denominator"), t("share"), t("upper")], rows,
                      numeric=(1, 2, 3, 4), cls="data", caption=t("q_plaque"))
    return section(ctx, t("lim_quality"), body, cls="quality", badge=t("synthetic")) + ctx.origins(record_origin)


def limits_view(state: State, lang: str, case) -> str:
    """Экран «Качество и границы»: сначала закрытая финальная оценка, затем открытые наборы до заморозки,
    границы модели и то, чего система не утверждает."""
    out = [final_block(state, lang), quality_block(state, lang), model_block(state, lang)]
    ctx0 = Ctx(lang, ns="n")
    t = ctx0.t
    claims = [spans(t(k)) for k in ("lim_guilt", "lim_synthetic", "lim_model", "lim_refusal", "lim_numbers", "lim_journal")]
    claims.insert(3, out_of_model_claim(state, ctx0))
    out.append(section(ctx0, t("lim_not"), ul(ctx0, claims, "claims")) + ctx0.origins(record_origin))
    base = run_variant(case, case.selection({}))
    if base.bundle is not None:
        ctx = Ctx(lang, DemoView(base.bundle), ns="f")
        v = ctx.v
        rows = [[v.ident(f["id"]), v.text(f["name"], None, "family.name"),
                 v.text(f["description"], None, "family.description")] for f in v.case["declared_families"]]
        body = table(ctx, [t("record"), t("name"), t("description")], rows)
        vd = v.live[0] if v.live else None
        if vd is not None:
            body += f'<p class="sub">{html.escape(t("assumptions"))}</p>'
            body += ul(ctx, [v.text(x, vd, "assumptions") for x in vd["assumptions"]])
        out.append(section(ctx, spans(t("lim_families"), " — ", Code(case.id)), body) + ctx.origins(record_origin))
    return "".join(out)


def model_block(state: State, lang: str) -> str:
    """Сколько сочетаний исходов четырёх измерений дают определённый ответ: цифры из отчёта потока ядра."""
    ctx = Ctx(lang, ns="m")
    t, src = ctx.t, state.model
    if src is None:
        return ""

    def n(path: str):
        try:
            return json_number(ctx, "w3", src, path)
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    rows = [(t(key), [x]) for key, x in (
        ("mod_hypotheses", n("model.hypotheses")), ("mod_combinations", n("structure.summary.combinations")),
        ("mod_determinate", n("structure.summary.determinate")),
        ("mod_changed", n("structure.summary.by_answer.conduct_changed")),
        ("mod_unchanged", n("structure.summary.by_answer.conduct_unchanged")),
        ("mod_refusal", n("structure.summary.refusal")), ("mod_contradiction", n("structure.summary.contradiction")),
    ) if x is not None]
    only = src["doc"].get("structure", {}).get("resolve_to_conduct_unchanged")
    if isinstance(only, list) and len(only) == 1 and isinstance(only[0], str):
        rows.append((t("mod_unchanged_when"), name(only[0])))
    rows.append((t("q_source"), spans(code(src["rel"]), " · ", code("sha256:" + src["sha256"]))))
    counted = src["doc"].get("model", {}).get("declared_version")
    stale = p(ctx, strong(t("mod_stale")), ": ", code(counted), " / ", code(MODEL_VERSION), cls="check bad") \
        if isinstance(counted, str) and counted != MODEL_VERSION else ""
    body = stale + p(ctx, t("mod_note")) + kv(ctx, rows, "audit")
    return section(ctx, t("mod_title"), body) + ctx.origins(record_origin)


# ---------- разбор запроса ----------

def parse(state: State, query: dict[str, str]) -> tuple[str, object, dict, dict]:
    """Проверяет запрос по белому списку. Возвращает (язык, случай, выбор варианта, прочие параметры)."""
    allowed = state.params()
    rest = dict(query)
    lang = rest.pop("lang", LANGS[0])
    if lang not in allowed["lang"]:
        raise Rejected("lang: значение вне объявленного списка")
    case = state.case(rest.pop("case", state.default_case))
    other = {}
    if "product" in rest:
        product = rest.pop("product")
        if product not in allowed.get("product", []):
            raise Rejected("product: значение вне объявленного списка")
        other["product"] = product
    form = {k: rest.pop(k) for k in [k for k in rest if k.startswith("w.")]}
    if form:   # поля формы «Рабочего места»: проверяются её белым списком на любом экране, хранятся в адресе
        from .workbench import parse_form
        parse_form(form)
        other.update(form)
    selection = case.selection(rest)   # всё остальное — только параметры случая из его списка
    return lang, case, selection, other


# screens with the design's page header (title, lead) above the fragment
PAGE_HEADER = ("monitor", "signals", "investigation", "proof", "blindspot", "journal", "limits")


def page_header(lang: str, screen: str) -> str:
    """The design's page header: menu title and the one-line lead of the screen."""
    t = tr(lang)
    return (f'<header class="ph"><div class="ph-t"><h2>{html.escape(t("menu_" + screen))}</h2>'
            f'<p>{html.escape(t("ph_" + screen))}</p></div></header>')


def _screen_body(state: State, screen: str, lang: str, parsed: tuple) -> str:
    """Body of an analysis screen inside its fragment; parsed = (case, selection, other) from parse()."""
    case, selection, other = parsed
    verdicts = importlib.import_module("mc_demo.verdicts")
    bodies = {
        "monitor": lambda: monitor_view(state, lang, other),
        "signals": lambda: signals_view(state, lang),
        "investigation": lambda: verdicts.investigation_view(state, lang, case, selection),
        "proof": lambda: verdicts.engine_view(state, lang, "proof_engine"),
        "blindspot": lambda: verdicts.engine_view(state, lang, "blindspot"),
        "journal": lambda: journal_view(state, lang, case, selection),
        "limits": lambda: limits_view(state, lang, case),
    }
    if screen not in bodies:
        raise Rejected("экран: значение вне объявленного списка")
    return bodies[screen]()


def render(state: State, screen: str, query: dict[str, str]) -> str:
    """HTML-фрагмент экрана. Rejected — запрос вне белого списка."""
    if screen not in SCREENS:
        raise Rejected("экран: значение вне объявленного списка")
    lang, case, selection, other = parse(state, query)
    from . import verdicts
    if screen == "home":   # the design's page header sits above the fragment of the screen
        home = importlib.import_module("mc_demo.home")
        return home.home_header(lang) + (f'<div class="frag" data-screen="home" data-lang="{lang}">'
                                         f'{home.home_view(state, lang)}</div>')
    if screen in PAGE_HEADER:
        body = _screen_body(state, screen, lang, (case, selection, other))
        return page_header(lang, screen) + f'<div class="frag" data-screen="{screen}" data-lang="{lang}">{body}</div>'
    if screen == "workbench":
        from .workbench import workbench_view
        body = workbench_view(state, lang, other)
    elif screen == "monitor":
        body = monitor_view(state, lang, other)
    elif screen == "signals":
        body = signals_view(state, lang)
    elif screen == "investigation":
        body = verdicts.investigation_view(state, lang, case, selection)
    elif screen == "proof":
        body = verdicts.engine_view(state, lang, "proof_engine")
    elif screen == "blindspot":
        body = verdicts.engine_view(state, lang, "blindspot")
    elif screen == "journal":
        body = journal_view(state, lang, case, selection)
    else:
        body = limits_view(state, lang, case)
    return f'<div class="frag" data-screen="{screen}" data-lang="{lang}">{body}</div>'
