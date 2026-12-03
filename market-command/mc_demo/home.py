"""Home screen of the accepted design ('Home'): the main finding, the watched pairs and the basket index.

Everything shown comes from data the server already reads; nothing is computed anew except the shape of the
sparklines (decoration without numbers):

* the main finding is the first pair with status ``signal`` in the first signal file (``json:sig<i>:...`` numbers);
* its chart and the watched pairs' sparklines use the monitor's price cells (``csv:prices:<line>:<column>``);
* the basket index uses the monitor's index calculations (lazy ``w1`` records), as on the monitor screen.
"""
from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from .render import Ctx, Date, inline, line_chart, name, p, spans, strong
from .views import DemoView, State, cell_number, index_number, record_origin, scalar

if TYPE_CHECKING:
    from .signals import SignalFile

Json = dict[str, Any]

ARROW = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 12h14"/>'
         '<path d="M13 6l6 6-6 6"/></svg>')
EYE = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M3 12s3.5-6 9-6 9 6 9 '
       '6-3.5 6-9 6-9-6-9-6z"/><circle cx="12" cy="12" r="2.5"/></svg>')
TREND = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 19h16"/>'
         '<path d="M5 15l4-5 4 3 6-7"/></svg>')
REGION = "Республика Узбекистан"          # country series of the price snapshot (the monitor's region field)
STATUS_KEY = {"signal": "home_st_signal", "no_signal": "home_st_no_signal",
              "insufficient_data": "home_st_insufficient"}
TERMS = ("input", "pair", "window", "explanation", "signal", "data", "source", "hash")
SPARK_W, SPARK_H, SPARK_PAD = 120, 30, 3
MIN_POINTS = 2   # a line needs two points
FIND_CHART = (580, 280)


def _href(ctx: Ctx, **params: str) -> str:
    return html.escape("/?" + urlencode({"lang": ctx.lang, **params}))


def months_back(last: str, n: int) -> list[str]:
    """The n months ending with ``last`` (YYYY-MM), oldest first."""
    y, m = int(last[:4]), int(last[5:7])
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(out))


def prices(state: State, product: str) -> dict[str, Json]:
    """Monthly country price rows of one product: {period: row}."""
    m = state.monitor
    if m is None:
        return {}
    return {r["period"]: r for r in m.prices if r["product"] == product and r["region"] == REGION}


def spark(lines: list[list[float | None]], cls: tuple[str, ...], *, base: bool) -> str:
    """Sparkline of one or two series on a shared scale; with ``base`` each series starts from 1 (first month)."""
    vals = [v for line in lines for v in line if v is not None]
    if len(vals) < MIN_POINTS:
        return ""
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    n = max(len(line) for line in lines)
    step = (SPARK_W - 4) / max(n - 1, 1)

    def y(v: float) -> float:
        return SPARK_PAD + (SPARK_H - 2 * SPARK_PAD) * (1 - (v - lo) / span)

    out = [(f'<svg class="spark{"" if len(lines) > 1 else " one"}" viewBox="0 0 {SPARK_W} {SPARK_H}" '
            f'aria-hidden="true" focusable="false">')]
    if base and lo <= 1 <= hi:
        out.append(f'<line class="sp-base" x1="2" x2="{SPARK_W - 2}" y1="{y(1.0):.1f}" y2="{y(1.0):.1f}"/>')
    for line, c in zip(lines, cls, strict=True):
        pts = [f"{2 + i * step:.1f},{y(v):.1f}" for i, v in enumerate(line) if v is not None]
        out.append(f'<polyline class="{c}" points="{" ".join(pts)}"/>')
    return "".join(out) + "</svg>"


def relative(rows: dict[str, Json], months: list[str]) -> list[float | None]:
    """Values of the months relative to the first available one (decoration only: no digits are shown)."""
    vals = [rows[m]["value"].value if m in rows else None for m in months]
    first = next((v for v in vals if v), None)
    return [None if v is None or not first else v / first for v in vals]


def status_chip(ctx: Ctx, status: str) -> str:
    """Price-transmission status as the design's small chip."""
    label = ctx.t(STATUS_KEY.get(status, "home_st_insufficient"))
    return f'<span class="st {html.escape(status)}">{html.escape(label)}</span>'


def pair_name(state: State, pid: str) -> tuple[str, str] | None:
    """(product, input) names of a declared real pair."""
    pair = state.real.pairs.get(pid) if state.real is not None else None
    return (pair["product"], pair["input"]) if pair else None


def signal_file(state: State) -> SignalFile | None:
    """The first readable signal file that is not the format example, or None."""
    return next((x for x in state.signals if not x.error and not x.example), None)


def signals_by_pair(state: State) -> dict[str, tuple[int, Json]]:
    """{pair_id: (index in the signal file, signal)} of the first signal file."""
    f = signal_file(state)
    return {s["pair_id"]: (i, s) for i, s in enumerate(f.doc["signals"])} if f is not None else {}


def find_block(state: State, ctx: Ctx) -> str:
    """The main finding: the first signalled pair of the first signal file, its counts and its price chart."""
    t = ctx.t
    f = signal_file(state)
    if f is None:
        return ""
    found = next(((i, s) for i, s in enumerate(f.doc["signals"]) if s.get("status") == "signal"), None)
    if found is None:
        return ""
    i, sig = found
    names = pair_name(state, sig["pair_id"])
    if names is None:
        return ""
    product, source = names
    b1 = f"signals.{i}.details.baselines.b1"
    base = ((sig.get("details") or {}).get("baselines") or {}).get("b1") or {}
    lead = spans(t("home_find_a"), " (", *name(source), ") ", t("home_find_b"), " ",
                 *scalar(ctx, f, f"{b1}.n_input_down_windows", base.get("n_input_down_windows")), " ",
                 t("home_find_c"), " (", *name(product), ") ", t("home_find_d"), " ",
                 *scalar(ctx, f, f"{b1}.n_output_not_down", base.get("n_output_not_down")), " ", t("home_find_e"))
    act = (f'<div class="find-act"><a class="btn primary" data-pair="{html.escape(sig["pair_id"])}" '
           f'href="{_href(ctx, screen="workbench", **{"w.fn": "inv", "w.pair": sig["pair_id"]})}">'
           f'{html.escape(t("home_find_go"))}{ARROW}</a>'
           f'<a class="btn" href="{_href(ctx, screen="signals")}">{html.escape(t("home_find_all"))}</a></div>')
    text = (f'<div class="find-t"><p class="find-tag">{status_chip(ctx, "signal")}<span>'
            f'{inline(ctx, spans(*name(product), " ← ", *name(source)))}</span></p>'
            f'<h2 id="find-h">{html.escape(t("home_find_title"))}</h2>'
            f'{p(ctx, lead, cls="find-lead")}{p(ctx, t("home_find_note"), cls="find-note")}{act}</div>')
    return f'<section class="find" aria-labelledby="find-h">{text}{_find_chart(state, ctx, product, source)}</section>'


def _find_chart(state: State, ctx: Ctx, product: str, source: str) -> str:
    m = state.monitor
    out_rows, in_rows = prices(state, product), prices(state, source)
    if m is None or not out_rows or not in_rows:
        return ""
    t = ctx.t

    def pts(rows: dict[str, Json], what: str) -> Json:
        return {per: cell_number(ctx, m, r["value"], [("period", [Date(r["period"])]), ("product", name(what)),
                                                      ("region", name(REGION)), ("unit", name(r["unit"]))])
                for per, r in rows.items()}

    periods = sorted(set(out_rows) | set(in_rows))
    units = sorted({r["unit"] for r in (*out_rows.values(), *in_rows.values())})
    cap = t("home_chart_cap") + (", " + units[0] if len(units) == 1 else "")
    chart = line_chart(ctx, periods, [(t("home_chart_out"), pts(out_rows, product)),
                                      (t("home_chart_in"), pts(in_rows, source))], cap, size=FIND_CHART)
    return (f'<figure class="find-fig"><figcaption class="find-cap">{inline(ctx, name(cap))}</figcaption>'
            f'{chart}</figure>')


def watch_block(state: State, ctx: Ctx) -> str:
    """Watched pairs: last year of both prices (sparkline), the price-transmission check, a link to the analysis."""
    t = ctx.t
    f = signal_file(state)
    if f is None or state.monitor is None:
        return ""
    last = max(r["period"] for r in state.monitor.prices)
    months = months_back(last, 12)
    rows = []
    for s in f.doc["signals"]:
        names = pair_name(state, s["pair_id"])
        if names is None:
            continue
        product, source = names
        line = spark([relative(prices(state, source), months), relative(prices(state, product), months)],
                       ("sp-in", "sp-out"), base=True)
        go = (f'<a class="btn sm minimal" data-pair="{html.escape(s["pair_id"])}" '
              f'href="{_href(ctx, screen="workbench", **{"w.fn": "inv", "w.pair": s["pair_id"]})}">'
              f'{html.escape(t("home_go"))}{ARROW}</a>')
        rows.append(f'<tr class="sg-{html.escape(s["status"])}"><th scope="row"><b>{inline(ctx, name(product))}</b>'
                    f'<small>{inline(ctx, spans(t("home_vs"), " ", *name(source)))}</small></th>'
                    f'<td class="sp-cell">{line}</td><td>{status_chip(ctx, s["status"])}</td>'
                    f'<td class="go-cell">{go}</td></tr>')
    if not rows:
        return ""
    head = (f'<thead><tr><th scope="col">{html.escape(t("home_col_product"))}</th>'
            f'<th scope="col">{html.escape(t("home_col_year"))}</th>'
            f'<th scope="col">{html.escape(t("home_col_check"))}</th>'
            f'<th scope="col"><span class="sr">{html.escape(t("home_go"))}</span></th></tr></thead>')
    key = (f'<p class="sp-key"><span><i class="k out" aria-hidden="true"></i>{html.escape(t("home_key_out"))}</span>'
           f'<span><i class="k in" aria-hidden="true"></i>{html.escape(t("home_key_in"))}</span>'
           f'<span class="note">{html.escape(t("home_key_note"))}</span></p>')
    return (f'<section class="panel hm-watch"><h2>{EYE}{html.escape(t("home_watch_title"))}'
            f'<span class="badge real">{html.escape(t("real_badge"))}</span></h2>'
            f'{p(ctx, t("home_watch_note"), cls="note")}{key}'
            f'<div class="tw"><table class="data watch">{head}<tbody>{"".join(rows)}</tbody></table></div></section>')


def market_block(state: State, ctx: Ctx) -> str:
    """Basket index: two years as a sparkline, the value a year ago and in the last month (index records)."""
    t = ctx.t
    m = state.monitor
    if m is None or not m.index or m.kind != "statcom":
        return ""
    last = max(r["period"] for r in m.index)
    two_years = months_back(last, 24)
    ago = two_years[-13]
    rows = []
    for b in m.baskets:
        by = {r["period"]: r for r in m.index if r["basket"] == b}
        title = m.title(b).split(":")[0]
        line = spark([[by[x]["value"].value if x in by else None for x in two_years]], ("sp-out",), base=False)
        cells = []
        for per in (ago, last):
            n = [index_number(ctx, m, by[per], title)] if per in by else spans(t("no_value"))
            cells.append(inline(ctx, [strong(*n)] if per == last and per in by else n))
        rows.append(f'<tr><th scope="row">{inline(ctx, name(title))}</th><td class="sp-cell">{line}</td>'
                    f'<td class="r">{cells[0]}</td><td class="r">{cells[1]}</td></tr>')
    head = (f'<thead><tr><th scope="col">{html.escape(t("home_col_basket"))}</th>'
            f'<th scope="col">{html.escape(t("home_col_two_years"))}</th>'
            f'<th scope="col" class="r"><time>{ago}</time></th><th scope="col" class="r"><time>{last}</time></th>'
            f'</tr></thead>')
    return (f'<section class="panel hm-market"><h2>{TREND}{html.escape(t("home_market_title"))}'
            f'<span class="badge real">{html.escape(t("real_badge"))}</span></h2>'
            f'{p(ctx, t("home_market_note"), cls="note")}'
            f'<div class="tw"><table class="data watch mk">{head}<tbody>{"".join(rows)}</tbody></table></div>'
            f'{p(ctx, t("home_market_cap"), cls="cap")}</section>')


def terms_block(ctx: Ctx) -> str:
    """Short glossary of the words the screens use (folded)."""
    t = ctx.t
    items = "".join(f'<div><dt>{html.escape(t("home_term_" + k))}</dt><dd>{html.escape(t("home_term_" + k + "_d"))}'
                    f'</dd></div>' for k in TERMS)
    return (f'<details class="record terms-box"><summary><span class="pm" aria-hidden="true"></span>'
            f'{html.escape(t("home_terms"))}</summary><dl class="terms">{items}</dl></details>')


def home_header(lang: str) -> str:
    """Page header of the design above the fragment: title and one-line lead."""
    ctx = Ctx(lang)
    return (f'<header class="ph"><div class="ph-t"><h2>{html.escape(ctx.t("menu_home"))}</h2>'
            f'<p>{html.escape(ctx.t("home_lead"))}</p></div></header>')


def home_view(state: State, lang: str) -> str:
    """Body of the home screen (inside the fragment); every number has a source checked by mc_demo.check."""
    m = state.monitor
    ctx = Ctx(lang, DemoView(m.handoff) if m is not None and m.handoff is not None else None,
              lazy="w1" if m is not None and m.handoff is not None else None)
    main = watch_block(state, ctx)
    side = market_block(state, ctx) + terms_block(ctx)
    return (f'<div class="home">{find_block(state, ctx)}<div class="hm-grid"><div class="hm-main">{main}</div>'
            f'<div class="hm-side">{side}</div></div>{ctx.origins(record_origin)}</div>')
