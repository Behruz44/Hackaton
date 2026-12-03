"""Screen 'Why the price changed' (workbench F4) in the accepted design: form and result markup only.

The logic stays in mc_mvp.investigate and mc_demo.workbench; this module only lays out what they return. Numbers keep
their existing sources and formatting:

* changes and observations come from the verdict bundle records (calculation and observation values);
* the monthly price charts use the monitor's price cells (``csv:prices``), as on the home screen;
* signal counts come from the signal file (``json:sig<i>``);
* plan numbers come from the workbench result document (``json:wbinv``).
"""
from __future__ import annotations

import html
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mc_report.doc import Code, Date, Source

from . import home
from . import workbench as wb  # cycle is safe: names are used at call time only
from .render import Ctx, inline, line_chart, name, number, p, spans, strong
from .verdicts import status_text, verdict_details
from .views import cell_number, check_line, label, scalar, value

if TYPE_CHECKING:
    from collections.abc import Callable

    from .pipeline import Checked
    from .views import State

ALERT = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9"/>'
         '<path d="M12 7.5v5.5"/><path d="M12 16.3v.2"/></svg>')
PLUS = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 5v14M5 12h14"/>'
        '</svg>')
PX_CHART = (400, 220)
PX_FIGS = 2   # product price and input price
PLAN_COST_COLUMN = 2
Json = dict[str, Any]
SEP = " · "
NUMERIC = ' class="r"'   # right-aligned number column, as render.table numeric=(...)
OUT_VAR, IN_VAR = "retail_price", "upstream_cost"   # product price and input price measurements of a real pair


def _pm() -> str:
    return '<span class="pm" aria-hidden="true"></span>'


def _stp(n: int, title: str) -> str:
    return f'<h3 class="stp"><span class="secnum">{n}</span>{html.escape(title)}</h3>'


# ---------- form ----------

@dataclass(frozen=True)
class _Cards:
    """What every product card needs: page state and context, the last year of months, signals, current pair."""

    state: State
    ctx: Ctx
    months: list[str]
    signals: Json
    current: str


def _card(c: _Cards, pid: str, pair: Json) -> str:
    """One product card: name, check status (declared pairs), the price we compare with, a year of both prices."""
    state, ctx, months, signals, on = c.state, c.ctx, c.months, c.signals, pid == c.current
    status = ""
    if pair["declared"] and pid in signals:
        status = home.status_chip(ctx, signals[pid][1]["status"])
    line = home.spark([home.relative(home.prices(state, pair["input"]), months),
                       home.relative(home.prices(state, pair["product"]), months)], ("sp-in", "sp-out"), base=True)
    body = (f'<b>{inline(ctx, name(pair["product"]))}</b>{status}'
            f'<small>{inline(ctx, spans(ctx.t("home_vs"), " ", *name(pair["input"])))}</small>{line}')
    return wb.pick("w.pair", pid, body, on, drop="w.end w.cost0 w.cost1 w.volume0 w.volume1 w.margin0 w.margin1",
                cls="card")


def inv_form(state: State, ctx: Ctx, form: Json) -> str:
    """Three steps: product (cards), period (length and end month), own data (folded, optional)."""
    t = ctx.t
    pairs = wb.investigation_pairs()
    m = state.monitor
    last = max(r["period"] for r in m.prices) if m is not None and m.prices else form["end"]
    months = home.months_back(last, 12)
    signals = home.signals_by_pair(state)
    cards = _Cards(state, ctx, months, signals, form["pair"])
    declared = [_card(cards, pid, x) for pid, x in pairs.items() if x["declared"]]
    extra = [_card(cards, pid, x) for pid, x in pairs.items() if not x["declared"]]
    opened = " open" if not pairs[form["pair"]]["declared"] else ""
    more = (f'<details class="more"{opened}><summary>{_pm()}{html.escape(t("inv_more"))} '
            f'<span class="dev">{html.escape(t("wb_pair_extra"))}</span></summary>'
            f'<div class="cards">{"".join(extra)}</div></details>') if extra else ""
    prod = f'<div class="qg qprod">{_stp(1, t("inv_q_prod"))}<div class="cards">{"".join(declared)}</div>{more}</div>'
    lengths = "".join(wb.pick("w.len", x, html.escape(t("wb_len_" + x)), x == form["len"], drop="w.end")
                      for x in wb.LENGTHS)
    period = (f'<div class="qg qper">{_stp(2, t("inv_q_per"))}<div class="qv"><div class="picks">{lengths}</div>'
              + wb.month_select(ctx, "w.end", list(reversed(wb.window_months(form["pair"], int(form["len"])))),
                                form["end"],
                             t("inv_end"))
              + f'</div>{p(ctx, t("wb_window_note"), cls="note qnote")}</div>')
    have = []
    for k in wb.DATA_KEYS:
        on = k in form["have"]
        box = f'<span class="box" aria-hidden="true"></span>{html.escape(t("wb_data_" + k))}'
        part = [wb.pick(f"w.{k}", "0" if on else "1", box, on, drop=f"w.{k}0 w.{k}1" if on else "", cls="tick")]
        if on:
            part.append('<div class="vals">' + wb.number_input(f"w.{k}0", t("wb_val_start"))
                        + wb.number_input(f"w.{k}1", t("wb_val_end")) + "</div>")
            part.append(p(ctx, t("wb_unit_" + k), cls="note"))
            if k in form["partial"]:
                part.append(p(ctx, strong(t("wb_need_both")), cls="note"))
        have.append(f'<div class="have{" on" if on else ""}">{"".join(part)}</div>')
    reset = f'<button type="button" class="reset" data-reset="wb">{html.escape(t("wb_reset"))}</button>'
    data = (f'<details class="qg qdata"{" open" if form["have"] else ""}><summary>{_pm()}{_stp(3, t("inv_q_data"))}'
            f'</summary><div class="qv">{"".join(have)}{reset}</div>{p(ctx, t("wb_have_note"), cls="note qnote")}'
            f'</details>')
    return prod + period + data


# ---------- result ----------

def _ctxbar(ctx: Ctx, form: Json, res: Json) -> str:
    """Context bar: pair, window, data the specialist has, entered data; then the window rule."""
    r, key, doc = res["result"], "wbinv", res["docs"]["wbinv"]
    pair, w = r.get("pair") or wb.investigation_pairs()[form["pair"]], r.get("window") or {}
    t = ctx.t
    months = wb.live_number(ctx, key, doc, "window.months", "investigate.run") if w else None
    have = ", ".join(t("wb_data_" + k) for k in form["have"]) if form["have"] else t("wb_have_none")
    rows = [(t("inv_ctx_pair"), inline(ctx, spans(*name(pair["product"]), " ← ", *name(pair["input"])))
             + _tid(ctx, " (", Code(form["pair"]), ")")),
            (t("inv_ctx_window"), inline(ctx, spans(Date(w["start"]), " — ", Date(w["end"]), SEP, months, " ",
                                                    t("wb_months"))) if w else ""),
            (t("inv_ctx_data"), html.escape(have)),
            (t("wb_entered"), html.escape(", ".join(t("wb_data_" + k) for k in r.get("entered") or []))
             if r.get("entered") else "")]
    items = "".join(f"<div><dt>{html.escape(k)}</dt><dd>{x}</dd></div>" for k, x in rows if x)
    rule = p(ctx, t("wb_rule_yes") if w.get("declared_rule") else t("wb_rule_no"), cls="kd") if w else ""
    return f'<dl class="ctxbar">{items}</dl>{rule}'


def _tid(ctx: Ctx, *parts: object) -> str:
    return f'<span class="tid">{inline(ctx, list(parts))}</span>'


def _sig_bridge(state: State, ctx: Ctx, pid: str) -> str:
    """Signal of the pair over all years, as a bridge to the answer about the chosen window."""
    t = ctx.t
    f = home.signal_file(state)
    found = home.signals_by_pair(state).get(pid)
    if f is None or found is None:
        return ""
    i, s = found
    b1 = ((s.get("details") or {}).get("baselines") or {}).get("b1") or {}
    if "n_input_down_windows" not in b1 or "n_output_not_down" not in b1:
        return f'<p class="sig-bridge">{home.status_chip(ctx, s["status"])}</p>'
    base = f"signals.{i}.details.baselines.b1"
    text = spans(t("inv_bridge_a"), " ", *scalar(ctx, f, f"{base}.n_input_down_windows", b1["n_input_down_windows"]),
                 " ", t("inv_bridge_b"), " ", *scalar(ctx, f, f"{base}.n_output_not_down", b1["n_output_not_down"]),
                 " ", t("inv_bridge_c"))
    return f'<p class="sig-bridge">{home.status_chip(ctx, s["status"])}<span>{inline(ctx, text)}</span></p>'


def head_panel(state: State, ctx: Ctx, form: Json, res: Json, link: str) -> str:
    """Data plaque, context bar (pair, window, data), the pair's signal and the link to the claim check."""
    t = ctx.t
    lead = (f'<p class="big"><span class="badge real">{html.escape(t("real_badge"))}</span> '
            f'{html.escape(t("wb_inv_lead"))}</p>')
    bar = _ctxbar(ctx, form, res)
    return f'<section class="panel wbhead">{lead}{bar}{_sig_bridge(state, ctx, form["pair"])}{link}</section>'


def _change(ctx: Ctx, cid: str) -> list[Any]:
    rec = ctx.v.recs.get(cid)
    if rec is None or rec["type"] != "calculation":
        return spans(ctx.t("o_missing"))
    return [number(Source(cid, "output.value", rec["output"]["value"]))]


def _ac_row(ctx: Ctx, r: Json, mid: str, pair: Json, w: Json) -> str:
    t, v = ctx.t, ctx.v
    m = v.typed(mid, "measurement")
    change = r["summary"]["changes"][mid]
    val = change["value"]
    way = "up" if val > 0 else ("down" if val < 0 else "flat")
    arrow = {"up": "↑", "down": "↓", "flat": "→"}[way]
    if m is not None and m["variable"] == OUT_VAR:
        what, who = t("inv_out"), name(pair["product"])
    elif m is not None and m["variable"] == IN_VAR:
        what, who = t("inv_in"), name(pair["input"])
    else:
        var = m["variable"] if m is not None else mid
        what, who = t("wb_var_" + var) if ("wb_var_" + var) in ctx_keys() else var, []
    verb = t("inv_up") if way == "up" else t("inv_changed")
    per = (f'<small class="ac-per">{html.escape(t("inv_for_period"))} <time>{w["start"]}</time> — '
           f'<time>{w["end"]}</time></small>') if w else ""
    return (f'<div class="ac-row {way}"><div class="ac-lbl"><small>{html.escape(what)}</small>'
            f'<b>{inline(ctx, who)}</b></div><div class="ac-val"><span class="arrow" aria-hidden="true">{arrow}</span> '
            f'{html.escape(verb)} <strong>{inline(ctx, _change(ctx, change["calculation_id"]))}</strong> '
            f'{_change_unit(ctx, change.get("unit"))}</div>{per}</div>')


def _change_unit(ctx: Ctx, unit: object) -> str:
    """Return the unit shown after a change value, taken from the change record.

    A percent change shows "%"; a share difference (the registry unit for shares, e.g. the margin share
    0.2 -> 0.3) shows the share unit word, never "%".
    """
    if unit in (None, "процент"):
        return "%"
    if unit == "доля":
        return html.escape(ctx.t("inv_unit_share"))
    return inline(ctx, name(str(unit)))


def ctx_keys() -> set[str]:
    """Keys of the page dictionary (a label is shown only when it exists)."""
    return set(wb.dictionary_keys())


def _need(t: Callable[[str], str], x: Json) -> str:
    """Plain name of a missing item; an already measured but noisy price needs a more precise measurement."""
    if x["obstacle"] == "noisy" and x["data"] is None:
        return str(t("inv_need_noisy"))
    return str(t("wb_data_" + (x["data"] or "other")))


def answer_card(ctx: Ctx, r: Json, pair: Json, checked: Checked | None) -> str:
    """The answer first: status, how both prices changed, why there is no answer yet and what would help."""
    t, v = ctx.t, ctx.v
    vd = r["verdict"]
    stop = r["summary"].get("stop_condition")
    determinate = vd is not None and vd.get("answer") is not None
    title = t("inv_no_answer") if not determinate else status_text(ctx, vd["status"], stop)
    w = r.get("window") or {}
    rows = "".join(_ac_row(ctx, r, mid, pair, w) for mid in r["summary"]["executed"] if mid in r["summary"]["changes"])
    why = ""
    if stop:
        text = t("inv_why_" + stop) if ("inv_why_" + stop) in ctx_keys() else (label(ctx, "stop_", stop) or stop)
        why = (f'<div class="ac-why"><h3>{html.escape(t("inv_why"))}</h3><p>{html.escape(text)} '
               f'<code class="tid">{inline(ctx, v.ident(stop))}</code></p></div>')
    sets = (r.get("plan") or {}).get("sets") or []
    help_ = ""
    if sets and not determinate:
        items = []
        for k, s in enumerate(sets):
            if k:
                items.append(f'<li class="or">{html.escape(t("inv_or"))}</li>')
            needs = " + ".join(f'<span class="need">{html.escape(_need(t, x))}</span>' for x in s["items"])
            items.append(f"<li>{needs}</li>")
        help_ = f'<div class="ac-help"><h3>{html.escape(t("inv_help"))}</h3><ul>{"".join(items)}</ul></div>'
    kind = "result" if determinate else "refusal"
    head = (f'<div class="ac-head"><span class="ac-ic">{ALERT}</span><div class="status">{html.escape(title)}</div>'
            f'</div>')
    real = p(ctx, t("inv_real_note"), cls="note ac-real") if r["summary"].get("data_basis") == "real" else ""
    check = check_line(ctx, checked) if checked is not None else ""
    return (f'<div class="hero {kind} answer">{head}<div class="ac-bars">{rows}</div>{why}{help_}{real}{check}'
            f'</div>')


def _px_fig(state: State, ctx: Ctx, r: Json, mid: str, k: int) -> str:
    t, v, w = ctx.t, ctx.v, r.get("window") or {}
    m = v.typed(mid, "measurement")
    if m is None or m["variable"] not in (OUT_VAR, IN_VAR):
        return ""
    pair = r["pair"]
    who = pair["product"] if m["variable"] == OUT_VAR else pair["input"]
    what = t("inv_out") if m["variable"] == OUT_VAR else t("inv_in")
    o0, o1 = m["result_observation_ids"]
    a, b = v.recs[o0], v.recs[o1]
    way = "up" if b["value"] > a["value"] else ("down" if b["value"] < a["value"] else "flat")
    arrow = {"up": "↑", "down": "↓", "flat": "→"}[way]
    kpi = (f'<div class="px-kpi {way}"><div><small><time>{w["start"]}</time></small><span>'
           f'{inline(ctx, [number(Source(o0, "value", a["value"]))])}</span></div>'
           f'<span class="px-ar" aria-hidden="true">{arrow}</span><div><small><time>{w["end"]}</time></small><strong>'
           f'{inline(ctx, [number(Source(o1, "value", b["value"]))])}</strong></div>'
           f'<em>{inline(ctx, v.text(a["unit"], a, "unit"))}</em></div>')
    chart = ""
    mon = state.monitor
    rows = home.prices(state, who)
    if mon is not None and rows:
        periods = [x for x in sorted(rows) if w["start"] <= x <= w["end"]]
        pts = {x: cell_number(ctx, mon, rows[x]["value"], [("period", [Date(x)]), ("product", name(who)),
                                                           ("region", name(home.REGION)),
                                                           ("unit", name(rows[x]["unit"]))]) for x in periods}
        if pts:
            chart = line_chart(ctx, periods, [(what, pts)], what, size=PX_CHART, first=k, legend=False)
    head = (f'<div class="px-head"><span class="sw s{k}" aria-hidden="true"></span><div><small>{html.escape(what)}'
            f'</small><b>{inline(ctx, name(who))}</b></div></div>')
    return f'<div class="px-fig">{head}{kpi}{chart}</div>'


def prices_panel(state: State, ctx: Ctx, r: Json) -> str:
    """How both prices moved over the window: start and end values and a monthly chart each, own scales."""
    t = ctx.t
    w = r.get("window") or {}
    figs = [_px_fig(state, ctx, r, mid, k) for k, mid in enumerate(r["summary"]["executed"][:PX_FIGS])]
    figs = [x for x in figs if x]
    if not figs or not w:
        return ""
    return (f'<section class="panel pxpanel"><h2>{html.escape(t("inv_px_title"))}</h2>'
            f'{p(ctx, t("inv_px_note"), cls="note")}<div class="px-grid">{"".join(figs)}</div></section>')


def causes_panel(ctx: Ctx, r: Json, key: str, doc: Json) -> str:
    """Explanations the data has not ruled out, grouped by the answer they give; ruled-out ones folded."""
    t, v = ctx.t, ctx.v
    vd = r["verdict"]
    qid = vd["subject"]["id"] if vd and vd["subject"]["type"] == "question" else None
    alive = [x for x in v.of("hypothesis") if x["state"] != "eliminated"]
    gone = [x for x in v.of("hypothesis") if x["state"] == "eliminated"]
    cols: dict[str, list[Json]] = {}
    for x in alive:
        for k in v.answer_of.get(x["id"], []):
            if qid is None or k[0] == qid:
                cols.setdefault(k[1], []).append(x)
    answers = sorted(cols, key=lambda a: [k[1] for k in v.answers if k[0] == qid].index(a)
                     if a in [k[1] for k in v.answers if k[0] == qid] else 0)
    same = len(answers) == 1
    n = wb.live_number(ctx, key, doc, "summary.alive_hypotheses", "investigate.run")
    lead = p(ctx, t("inv_xmap_a"), " ", n, ". ", t("inv_xmap_same" if same else "inv_xmap_diff"), cls="note")
    out = (f'<p class="xm-out {"same" if same else "diff"}">{ALERT}<span>'
           f'{html.escape(t("inv_xm_one" if same else "inv_xm_many"))}</span></p>')
    keys = "".join(f'<span class="xm-k a{i}"><span class="xm-key" aria-hidden="true"></span>'
                   f'{inline(ctx, v.text(v.answers[(qid, a)]["text"], None, "answer.text"))}</span>'
                   for i, a in enumerate(answers))
    columns = []
    for i, a in enumerate(answers):
        lis = "".join(f'<li>{inline(ctx, v.text(x["label"], x, "label"))}{_tid(ctx, " ", *v.ident(x["id"]))}</li>'
                      for x in cols[a])
        columns.append(f'<div class="xm-col a{i}"><h3><span class="xm-key" aria-hidden="true"></span>'
                       f'{inline(ctx, v.text(v.answers[(qid, a)]["text"], None, "answer.text"))}</h3>'
                       f'<ul class="xm-list">{lis}</ul></div>')
    more = (f'<details class="xm-more"><summary>{_pm()}<span class="xm-st">{html.escape(t("inv_xm_show"))}</span>'
            f'{keys}</summary><div class="xm-cols">{"".join(columns)}</div></details>') if columns else ""
    rule = ""
    if gone:
        items: list[str] = []
        for x in gone:
            by = x["eliminated_by"]
            why = spans(" — ", *v.text(by["reason"], x, "eliminated_by.reason")) if by else []
            calcs = (by or {}).get("calculation_ids") or []
            ids: list[Any] = []
            for c in calcs:
                ids += [*([", "] if ids else []), *v.ident(c)]
            tid = _tid(ctx, " (", *ids, ")") if calcs else ""
            items.append(f'<li><s>{inline(ctx, v.text(x["label"], x, "label"))}</s>{inline(ctx, why)}{tid}</li>')
        rule = (f'<details class="rule"><summary>{_pm()}{html.escape(t("inv_xm_gone"))}</summary>'
                f'<ul class="xm-gone">{"".join(items)}</ul></details>')
    return (f'<section class="panel xmap"><h2>{html.escape(t("inv_xmap_title"))}</h2>{lead}{out}{more}{rule}'
            f'</section>')


def _condition(ctx: Ctx, c: Json) -> list[Any]:
    """Outcomes under which the answer would be determined (conditions on missing data, not a conclusion)."""
    joint = " и " if ctx.lang == "ru" else " va "
    parts: list[Any] = []
    for m, o in c["when"].items():
        parts += [*([joint] if parts else []), Code(m), " = ", Code(o)]
    return spans(*parts, " → ", Code(c["answer"]))


def plan_panel(ctx: Ctx, r: Json, key: str, doc: Json) -> str:
    """What would help and what it costs: budget figures and one table row per sufficient set."""
    t, plan = ctx.t, r["plan"]
    out = [p(ctx, t("inv_plan_note"), cls="note")]
    if plan.get("real_data_note"):
        out.append(f'<p class="origin-note plaque syn"><span class="badge syn">{html.escape(t("wb_real_limit"))}'
                   f'</span> {inline(ctx, name(plan["real_data_note"]))}</p>')
    if plan.get("budget") is not None:
        stats = [(t("wb_budget"), spans(wb.live_number(ctx, key, doc, "plan.budget", "investigate.run"), " ",
                                        *name(plan["unit"]))),
                 (t("wb_spent"), [wb.live_number(ctx, key, doc, "plan.spent", "investigate.run")]),
                 (t("wb_remaining"), [wb.live_number(ctx, key, doc, "plan.remaining", "investigate.run")])]
        out.append('<div class="mc-stats">' + "".join(
            f'<div class="stat"><span>{html.escape(k)}</span><b>{inline(ctx, x)}</b></div>' for k, x in stats)
            + "</div>")
    if not plan["sets"]:
        out.append(p(ctx, name(plan.get("reason") or t("next_unattainable")), cls="big"))
    rows = []
    for i, s in enumerate(plan["sets"]):
        title = SEP.join(t("wb_data_" + (x["data"] or "other")) for x in s["items"])
        conds = "".join(f"<li>{inline(ctx, _condition(ctx, c))}</li>" for c in s["conditions"])
        cond = (f'<details class="rule"><summary>{_pm()}{html.escape(t("inv_plan_conds"))}</summary>'
                f'<ul class="conds">{conds}</ul></details>') if conds else ""
        items = []
        for j, x in enumerate(s["items"]):
            c = wb.live_number(ctx, key, doc, f"plan.sets.{i}.items.{j}.declared_cost", "investigate.run")
            obst = "wb_obst_" + x["obstacle"]
            state = t("wb_item_have") if x["marked_available"] else (t(obst) if obst in ctx_keys() else x["obstacle"])
            items.append(f'<li><strong>{html.escape(t("wb_data_" + (x["data"] or "other")))}</strong> '
                         f'<code class="tid">{inline(ctx, [Code(x["measurement"])])}</code> · {html.escape(state)} · '
                         f'{html.escape(t("wb_cost"))} {inline(ctx, [c])}</li>')
        cost = wb.live_number(ctx, key, doc, f"plan.sets.{i}.cost_to_obtain", "investigate.run")
        chip = (wb.badge(t("wb_set_mine"), "mine") if s["all_marked_available"] else "") + (
            f'<span class="chip ok">{html.escape(t("wb_set_budget_ok"))}</span>' if s["within_remaining_budget"]
            else f'<span class="chip no">{html.escape(t("wb_set_budget_no"))}</span>')
        rows.append(f'<tr class="{"mine" if s["all_marked_available"] else ""}"><td><strong>{html.escape(title)}'
                    f'</strong>{cond}</td><td><ul class="">{"".join(items)}</ul></td>'
                    f'<td class="r"><b>{inline(ctx, [cost])}</b></td><td>{chip}</td></tr>')
    if rows:
        head = "".join(f'<th{NUMERIC if i == PLAN_COST_COLUMN else ""}>{html.escape(t(k))}</th>'
                       for i, k in enumerate(("inv_plan_c1", "inv_plan_c2", "inv_plan_c3", "inv_plan_c4")))
        out.append(f'<div class="tw"><table class="plan-t"><thead><tr>{head}</tr></thead>'
                   f'<tbody>{"".join(rows)}</tbody></table></div>')
    out.append(p(ctx, name(plan["note"]), cls="note"))
    return f'<section class="panel plan"><h2>{html.escape(t("wb_plan_title"))}</h2>{"".join(out)}</section>'


def done_panel(ctx: Ctx, r: Json) -> str:
    """What was computed: start, end, change, outcome and role of every executed measurement."""
    t, v = ctx.t, ctx.v
    rows = []
    for mid in r["summary"]["executed"]:
        m = v.typed(mid, "measurement")
        if m is None:
            continue
        o0, o1 = m["result_observation_ids"]
        change = r["summary"]["changes"][mid]
        var = "wb_var_" + m["variable"]
        title = inline(ctx, [strong(t(var))] if var in ctx_keys() else v.ident(m["variable"]))
        cells = [title + _tid(ctx, " (", *v.ident(mid), ")"), inline(ctx, value(ctx, o0)), inline(ctx, value(ctx, o1)),
                 inline(ctx, value(ctx, change["calculation_id"])), inline(ctx, v.codes(change["labels"])),
                 html.escape(t("wb_signal") if change["proxy"] else t("wb_evidence"))]
        rows.append("<tr>" + "".join(f'<td{NUMERIC if i in (1, 2, 3) else ""}>{c}</td>' for i, c in enumerate(cells))
                    + "</tr>")
    head = "".join(f'<th{NUMERIC if i in (1, 2, 3) else ""}>{html.escape(t(k))}</th>' for i, k in
                   enumerate(("wb_msr", "wb_t0", "wb_t1", "wb_change", "wb_outcome", "wb_role")))
    return (f'<section class="panel"><h2>{html.escape(t("wb_done_title"))}</h2>{p(ctx, t("wb_done_note"), cls="note")}'
            f'<div class="tw"><table class="data"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody>'
            f'</table></div></section>')


def record_details(ctx: Ctx, vd: Json) -> str:
    """Verdict record (calculations, axes, limits, assumptions) for the folded 'Records for checking' block."""
    return verdict_details(ctx, vd)
