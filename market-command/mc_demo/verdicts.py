"""Экраны с вердиктами: «Расследование» (живой пересчёт), «Проверка утверждения» и «Слепая зона».

Всё содержимое берётся из записей пакета. Свободные тексты записей показываются как есть, на языке источника;
числа в них связываются с расчётами основания или скрываются (то же правило, что в отчёте mc_report).
"""
from __future__ import annotations

import html
from datetime import date, timedelta

from mc_report.doc import match_token, to_decimal
from mc_report.report import DETERMINATE, STATUS_KIND, is_number

from .cases import MEASUREMENT_IDS
from .pipeline import Checked, run_variant
from .real import RealCases
from .render import (
    Code,
    Ctx,
    Num,
    Source,
    Tid,
    h,
    hero_flag,
    inline,
    kv,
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
from .views import (
    DemoView,
    State,
    _joined,
    check_line,
    code,
    enum,
    failure,
    fn_name,
    json_number,
    label,
    params,
    record_origin,
    scalar,
    synthetic_banner,
    value,
)

AXES = ("source_authenticity", "data_quality", "formula_correctness", "statistical_sufficiency", "coverage_match",
        "causal_interpretation")


def codes(ctx: Ctx, ids) -> list:
    return _joined([ctx.v.ident(x) for x in ids]) if ids else spans(ctx.t("none"))


def yes_no(ctx: Ctx, flag) -> str:
    return ctx.t("yes") if flag else ctx.t("no")


# ---------- вердикт ----------

def status_text(ctx: Ctx, status: str, stop: str | None) -> str:
    """Статус словами. У отказа «не идентифицируется» две разные причины, и на экране они названы по-разному:
    данные недоступны без запроса (R6) и ответ недостижим в объявленной модели (R7)."""
    if status == "non_identifiable" and stop in ("data_unavailable", "non_identifiable"):
        return ctx.t("v_non_identifiable_" + stop)
    return label(ctx, "v_", status) or status


def hero(ctx: Ctx, vd: dict | None, checked: Checked | None = None, small: bool = False) -> str:
    """Крупная строка итога: статус, ответ, условие остановки и строка двух проверок."""
    t, v = ctx.t, ctx.v
    if vd is None:
        body = f'<div class="status">{html.escape(t("no_verdict"))}</div>'
        return (f'<div class="hero refusal">{hero_flag(ctx, "refusal")}{body}'
                f'{check_line(ctx, checked) if checked else ""}</div>')
    kind = STATUS_KIND.get(vd["status"], "refusal")
    rows = []
    if vd["answer"]:
        a = v.answers.get((vd["subject"]["id"], vd["answer"]))
        text = v.text(a["text"], None, "answer.text") if a else None
        rows.append((t("answer"), spans(strong(text) if text else None, Tid(" (", v.ident(vd["answer"]), ")"))))
    question = vd["subject"]["type"] == "question"
    if question and v.stop:
        rows.append((t("stop"), spans(label(ctx, "stop_", v.stop) or None, Tid(" (", v.ident(v.stop), ")"))))
    out = [f'<div class="status">{html.escape(status_text(ctx, vd["status"], v.stop if question else None))}</div>',
           f'<p class="kind">{html.escape(t("kind_" + kind))} <span class="vid">{inline(ctx, v.ident(vd["id"]))}</span></p>',
           kv(ctx, rows, "herokv") if rows else ""]
    if checked is not None:
        out.append(check_line(ctx, checked))
    edge = "" if small else hero_flag(ctx, kind)   # design: the tile's flag line (icon and kind of result)
    return f'<div class="hero {kind}{" small" if small else ""}">{edge}{"".join(out)}</div>'


def verdict_details(ctx: Ctx, vd: dict) -> str:
    """Расчёты, предпосылки, оси, ограничения и допущения вердикта."""
    t, v = ctx.t, ctx.v
    ec = vd["error_control"]
    if ec["alpha"] is None:
        alpha = spans(t("alpha_none"))
    else:
        # уровень вердикта — не расчёт и не наблюдение: числом он выводится, только если равен параметру расчёта
        alpha = v.text(str(ec["alpha"]), vd, "error_control.alpha")
        if not any(isinstance(x, Num) for x in alpha):
            alpha = spans(t("alpha_in_record"))
        per_check = [number(Source(c["id"], "params.alpha", c["params"]["alpha"]))
                     for c in (v.typed(x, "calculation") for x in vd["calculation_ids"])
                     if c is not None and is_number(c["params"].get("alpha"))]
        if per_check:
            alpha += spans("; ", t("alpha_per_check"), ": ", _joined([[x] for x in per_check]))
    out = [kv(ctx, [
        (t("blocking"), v.text(vd["blocking_reason"], vd, "blocking_reason") if vd["blocking_reason"] else None),
        (t("error_control"), enum(ctx, "em_", ec["method"], "em_none")),
        (t("prespecified"), spans(yes_no(ctx, ec["prespecified"]))),
        (t("alpha"), alpha),
        (t("stopping"), v.text(ec["stopping_rule"], vd, "error_control.stopping_rule") if ec["stopping_rule"] else None),
        (t("data_basis"), enum(ctx, "db_", vd["data_basis"])),
        (t("evidence"), codes(ctx, vd["evidence_ids"])),
        (t("issued"), spans(v.date(vd["issued_at"]), " · ", t("engine"), " ",
                            enum(ctx, "eng_", vd["computed_by"]["engine"]), " ",
                            v.ident(vd["computed_by"]["version"], vd, "computed_by.version"))),
        (t("supersedes"), v.ident(vd["supersedes"]) if vd["supersedes"] else None),
        (t("hash"), v.ident(vd["content_hash"])),
    ]), p(ctx, t("family"), cls="note")]

    if vd["calculation_ids"]:
        rows = []
        for cid in vd["calculation_ids"]:
            c = v.typed(cid, "calculation")
            if c is None:
                rows.append([v.ident(cid), spans(t("o_missing")), [], []])
                continue
            fn = c["function"]["name"]
            rows.append([v.ident(cid), spans(fn_name(ctx, fn), Tid(" (", v.ident(fn, c, "function.name"), ")")),
                         value(ctx, cid), params(ctx, c)])
        out.append(f'<h3>{html.escape(t("calcs"))}</h3>')
        out.append(table(ctx, [t("calc"), t("quantity"), t("value"), t("params")], rows, numeric=(2,), cls="data"))

    out.append(f'<h3>{html.escape(t("preconditions"))}</h3>')
    if ec["preconditions"]:
        rows = [[spans(label(ctx, "pre_", x["name"], "pre_other"), Tid(" (", v.ident(x["name"]), ")")),
                 enum(ctx, "ps_", x["status"]),
                 v.ident(x["evidence_ref"]) if x["evidence_ref"] else spans(t("not_attached"))]
                for x in ec["preconditions"]]
        out.append(table(ctx, [t("precondition"), t("status"), t("evidence_ref")], rows,
                         row_cls=["declared" if x["status"] != "verified" else "" for x in ec["preconditions"]]))
    else:
        out.append(p(ctx, t("pre_none"), cls="note"))

    out.append(f'<h3>{html.escape(t("axes"))}</h3>')
    rows = [[enum(ctx, "ax_", a), enum(ctx, "ar_", vd["axes"][a]["result"]),
             v.text(vd["axes"][a]["note"] or "", vd, f"axes.{a}.note")] for a in AXES if a in vd["axes"]]
    out.append(table(ctx, [t("axis"), t("result"), t("note")], rows,
                     row_cls=["ax-" + vd["axes"][a]["result"] for a in AXES if a in vd["axes"]]))

    for title, key in ((t("limits"), "limits"), (t("assumptions"), "assumptions")):
        out.append(f"<h3>{html.escape(title)}</h3>")
        items = [v.text(x, vd, key) for x in vd[key]]
        out.append(ul(ctx, items) if items else p(ctx, t("none_listed"), cls="note"))
    return "".join(out)


# ---------- «чего хватило бы» ----------

def sanction(ctx: Ctx, m: dict, for_question: bool) -> str:
    a = m["availability"]
    if a == "requires_request":
        return ctx.t("sanction_request")
    if a == "requires_audit":
        return ctx.t("sanction_audit")
    if a == "unavailable":
        return ctx.t("sanction_unavailable")
    if for_question and ctx.v.stop == "budget_exhausted":
        return ctx.t("sanction_budget")
    return ctx.t("sanction_repeat") if m["status"] == "executed" else ctx.t("sanction_public")


def need(ctx: Ctx, mid: str, for_question: bool) -> str:
    t, v = ctx.t, ctx.v
    m = v.typed(mid, "measurement")
    if m is None:
        return kv(ctx, [(t("which_msr"), spans(v.ident(mid), " — ", t("o_missing")))], "need")
    return kv(ctx, [
        (t("which_msr"), spans(v.ident(mid), " — ", t("variable").lower(), " ", v.ident(m["variable"], m, "variable"))),
        (t("description"), v.text(m["description"], m, "description")),
        (t("availability"), spans(enum(ctx, "av_", m["availability"]), "; ", enum(ctx, "ms_", m["status"]))),
        (t("sanction"), spans(sanction(ctx, m, for_question))),
        (t("req_note"), v.text(m["legal_note"], m, "legal_note") if m["legal_note"] else None),
    ], "need")


def required_n(ctx: Ctx, vd: dict) -> str:
    t, v = ctx.t, ctx.v
    wws = vd["what_would_suffice"]
    cid = wws["required_n_calculation_id"] if wws is not None and wws["required_n"] is not None else None
    c = v.typed(cid, "calculation") if cid else None
    if c is None:
        return kv(ctx, [(t("records_n"), spans(t("n_not_set")))], "need")
    return kv(ctx, [(t("records_n"), spans(value(ctx, cid), " — ", fn_name(ctx, c["function"]["name"]), ", ",
                                           v.ident(cid)))], "need")


def next_step(ctx: Ctx, vd: dict) -> str:
    """Что нужно для продолжения: какое измерение, сколько записей, чья санкция."""
    t, v = ctx.t, ctx.v
    status = vd["status"]
    if status in DETERMINATE or status == "refuted":
        return p(ctx, t("next_none"))
    if status == "model_rejected":
        return p(ctx, t("next_alarm"))
    if status == "depends_on_reading":
        return p(ctx, t("next_reading"))
    for_question = vd["subject"]["type"] == "question"
    wws = vd["what_would_suffice"]
    if status == "insufficient_evidence":
        ids = wws["measurement_ids"] if wws is not None else []
    else:
        ids = vd["measurements_that_would_identify"]
    out = []
    if wws is not None and wws["description"]:
        out.append(p(ctx, v.text(wws["description"], vd, "what_would_suffice.description")))
    out += [need(ctx, mid, for_question) for mid in ids]
    if not ids and status == "non_identifiable":
        out.append(p(ctx, t("next_unattainable")))
    out.append(required_n(ctx, vd))
    return "".join(out)


def request_drafts(ctx: Ctx, vd: dict) -> str:
    """Проект запроса сведений для отказа «данные недоступны»: только факты записей, без оценок."""
    t, v = ctx.t, ctx.v
    if vd["subject"]["type"] != "question" or v.stop != "data_unavailable":
        return ""
    q = next((x for x in v.case["questions"] if x["id"] == vd["subject"]["id"]), None)
    remaining = {x["id"] for x in v.of("hypothesis") if x["state"] != "eliminated"}
    period = v.case["period"]
    obj = v.case["market_object"]
    out = []
    for mid in vd["measurements_that_would_identify"]:
        m = v.typed(mid, "measurement")
        if m is None or m["availability"] not in ("requires_request", "requires_audit"):
            continue
        pairs = []
        for d in m["discriminates"]:
            a, b = d["pair"]
            differ = {x[1] for x in v.answer_of.get(a, [])} != {x[1] for x in v.answer_of.get(b, [])}
            if d["separable"] != "no" and a in remaining and b in remaining and differ:
                pairs.append(spans(v.ident(a), " ", t("and"), " ", v.ident(b), " — ",
                                   label(ctx, "sep_", d["separable"]) or None, Tid(" (", v.ident(d["separable"]), ")")))
        body = kv(ctx, [
            (t("req_case"), spans(v.text(v.case["title"], None, "case.title"), Tid(" (", v.ident(v.case["id"]), ")"))),
            (t("req_question"), v.text(q["text"], None, "question.text") if q else None),
            (t("req_msr"), spans(v.ident(mid), " — ", t("variable").lower(), " ", v.ident(m["variable"], m, "variable"))),
            (t("description"), v.text(m["description"], m, "description")),
            (t("product"), spans(v.text(obj["product"], None, "market_object.product"), "; ", t("region"), ": ",
                                 codes(ctx, obj["regions"]))),
            (t("req_period"), spans(v.date(period["start"]), " — ", v.date(period["end"]))),
            (t("availability"), enum(ctx, "av_", m["availability"])),
            (t("req_basis"), v.text(vd["blocking_reason"], vd, "blocking_reason") if vd["blocking_reason"] else None),
            (t("req_note"), v.text(m["legal_note"], m, "legal_note") if m["legal_note"] else None),
        ], "request")
        if pairs:   # ядро по умолчанию не заполняет discriminates: тогда об этом говорит только текст вердикта
            body += f'<p class="sub">{html.escape(t("req_distinguish"))}</p>' + ul(ctx, pairs)
        out.append(f'<div class="draft"><h3>{html.escape(t("req_title"))}: {inline(ctx, v.ident(mid))}</h3>{body}</div>')
    if not out:
        return ""
    return p(ctx, t("req_intro"), cls="note") + "".join(out)


# ---------- «Расследование» ----------

def select(ctx: Ctx, param: str, options: list[tuple[str, str]], current: str, title) -> str:
    """Выбор из объявленного списка: значения — ключи белого списка, произвольного ввода нет."""
    opts = "".join(f'<option data-v="{html.escape(k)}"{" selected" if k == current else ""}>{html.escape(text)}</option>'
                   for k, text in options)
    changed = " changed" if options and current != options[0][0] else ""
    return (f'<label class="ctl{changed}"><span class="ctl-name">{inline(ctx, title)}</span>'
            f'<select data-param="{html.escape(param)}">{opts}</select></label>')


def controls_panel(state: State, ctx: Ctx, case, selection: dict) -> str:
    t, lang = ctx.t, ctx.lang
    out = [h(ctx, 2, t("inv_controls")),
           p(ctx, strong(case.title[lang]), cls="case-title"), p(ctx, case.summary[lang], cls="note")]
    out.insert(1, case_picker(state, ctx, case))
    out.append(f'<h3>{html.escape(t("inv_availability"))}</h3>')
    for mid in MEASUREMENT_IDS:
        options = case.availability[mid]
        if len(options) == 1:
            out.append(f'<p class="ctl fixed"><span class="ctl-name">{inline(ctx, [Code(mid)])}</span>'
                       f'<span>{html.escape(t("av_" + options[0]))}</span></p>')
        else:
            out.append(select(ctx, f"av.{mid}", [(o, t("av_" + o)) for o in options], selection[f"av.{mid}"],
                              [Code(mid)]))
    out.append(f'<h3>{html.escape(t("inv_budget"))}</h3>')
    out.append(select(ctx, "budget", [(o["key"], o["title"][lang]) for o in case.budgets], selection["budget"],
                      [t("inv_budget")]))
    i = case.option_index("budget", selection["budget"])
    source = {"doc": case.doc, "rel": case.rel, "sha256": case.sha256}
    amount = json_number(ctx, f"case-{case.id}", source, f"controls.budget.{i}.amount")
    out.append(p(ctx, t("budget_amount"), ": ", amount, cls="note") if amount is not None
               else p(ctx, t("budget_unlimited"), cls="note"))
    out.append(f'<h3>{html.escape(t("inv_obs"))}</h3>')
    out.append(select(ctx, "obs", [(o["key"], o["title"][lang]) for o in case.observations], selection["obs"],
                      [t("inv_obs")]))
    out.append(select(ctx, "noise", [(o["key"], o["title"][lang]) for o in case.noises], selection["noise"],
                      [t("inv_noise")]))
    out.append(f'<button type="button" class="reset" data-reset="case">{html.escape(t("inv_reset"))}</button>')
    out.append(p(ctx, t("inv_live"), cls="note"))
    out.append(p(ctx, t("cost_note"), cls="note"))
    return "".join(out)


def step_observed(ctx: Ctx, q: dict | None) -> str:
    t, v = ctx.t, ctx.v
    obj, period = v.case["market_object"], v.case["period"]
    facts = kv(ctx, [
        (t("question"), strong(v.text(q["text"], None, "question.text")) if q else None),
        (t("product"), spans(v.text(obj["product"], None, "market_object.product"), "; ", t("region"), ": ",
                             codes(ctx, obj["regions"]))),
        (t("period"), spans(v.date(period["start"]), " — ", v.date(period["end"]))),
    ])
    rows = []
    for o in v.of("observation"):
        per = o["observed_period"]
        rows.append([v.ident(o["id"]), v.ident(o["variable"], o, "variable"),
                     spans(v.date(per["start"]), " — ", v.date(per["end"])), value(ctx, o["id"])])
    body = facts + table(ctx, [t("observation"), t("variable"), t("period"), t("value")], rows, numeric=(3,), cls="data")
    return section(ctx, t("step_observed"), body, numbered=True)


def step_hypotheses(ctx: Ctx, q: dict | None) -> str:
    t, v = ctx.t, ctx.v
    rows, classes = [], []
    for x in v.of("hypothesis"):
        answers = [v.answers[k] for k in v.answer_of.get(x["id"], []) if q is None or k[0] == q["id"]]
        by = x["eliminated_by"]
        rows.append([v.ident(x["id"]), v.text(x["label"], x, "label"),
                     _joined([v.text(a["text"], None, "answer.text") for a in answers]),
                     spans(label(ctx, "st_", x["state"]) or None, Tid(" (", v.ident(x["state"]), ")")),
                     v.text(by["reason"], x, "eliminated_by.reason") if by else []])
        classes.append("st-" + x["state"])
    body = table(ctx, [t("hyp"), t("name"), t("answer_class"), t("state"), t("eliminated_by")], rows, row_cls=classes)
    return section(ctx, t("step_hyps"), body, numbered=True)


def step_measurements(ctx: Ctx) -> str:
    t, v = ctx.t, ctx.v
    order = []
    for j in v.journal:
        if j["action"] == "measurement_executed":
            order += [x for x in j["refs"] if v.typed(x, "measurement") is not None and x not in order]
    executed = [v.recs[x] for x in order if v.recs[x]["status"] == "executed"]
    executed += [m for m in v.of("measurement") if m["status"] == "executed" and m not in executed]
    out = []
    rules = {m["selection_basis"]["rule"] for m in executed if m["selection_basis"]}
    if len(rules) == 1:
        m0 = next(m for m in executed if m["selection_basis"])
        out.append(f'<details class="rule"><summary>{html.escape(t("rule"))}</summary>'
                   f'<p>{inline(ctx, v.text(m0["selection_basis"]["rule"], m0, "selection_basis.rule"))}</p></details>')
    if not executed:
        out.append(p(ctx, t("no_measurements")))
    for m in executed:
        sb, oc_ref = m["selection_basis"], m["outcome"]
        oc = v.typed(oc_ref["calculation_id"], "calculation") if oc_ref else None
        change = oc["inputs"][0] if oc is not None and oc["inputs"] else None
        results = set(m["result_observation_ids"])
        gone = [x for x in v.of("hypothesis")
                if x["eliminated_by"] and results and set(x["eliminated_by"]["observation_ids"]) <= results]
        labels = oc_ref["labels"] if oc_ref else []
        rows = [
            (t("reason"), v.text(sb["reason"], m, "selection_basis.reason") if sb else None),
            (t("rule"), v.text(sb["rule"], m, "selection_basis.rule") if sb and len(rules) != 1 else None),
            (t("alternatives"), codes(ctx, sb["alternatives"]) if sb and sb["alternatives"] else None),
            (t("change"), spans(value(ctx, change), " — ", v.ident(change)) if change else None),
            (t("outcome"), spans(strong(codes(ctx, labels)), spans(" — ", t("ambiguous")) if len(labels) > 1 else None,
                                 spans("; ", t("thresholds"), ": ", params(ctx, oc)) if oc is not None and oc["params"]
                                 else None) if oc_ref else None),
            (t("eliminated"), _joined([spans(v.ident(x["id"]), " — ", v.text(x["label"], x, "label")) for x in gone],
                                      "; ") if gone else spans(t("eliminated_none"))),
        ]
        rows.insert(0, (t("description"), v.text(m["description"], m, "description")))
        head = spans(v.ident(m["id"]), " — ", t("variable").lower(), " ", v.ident(m["variable"], m, "variable"))
        out.append(f'<div class="msr"><h3>{inline(ctx, head)}</h3>{kv(ctx, rows)}</div>')
    rest = [m for m in v.of("measurement") if m["status"] != "executed"]
    if rest:
        rows = [[v.ident(m["id"]), v.ident(m["variable"], m, "variable"), enum(ctx, "av_", m["availability"]),
                 enum(ctx, "ms_", m["status"])] for m in rest]
        out.append(f'<h3>{html.escape(t("not_executed"))}</h3>')
        out.append(table(ctx, [t("measurement"), t("variable"), t("availability"), t("state")], rows))
    return section(ctx, t("step_measurements"), "".join(out), numbered=True)


def case_picker(state: State, ctx: Ctx, case) -> str:
    """Выбор случая: реальные данные и синтетические учебные случаи. Смена случая сбрасывает остальной выбор."""
    t, lang = ctx.t, ctx.lang
    options = ([(state.real.id, t("case_real"))] if state.real is not None else []) \
        + [(c.id, c.title[lang]) for c in state.cases.values()]
    picks = "".join(f'<button type="button" class="pick{" on" if k == case.id else ""}" data-param="case" '
                    f'data-v="{html.escape(k)}">{html.escape(text)}</button>' for k, text in options)
    return f'<h3>{html.escape(t("inv_case"))}</h3><div class="picks col">{picks}</div>'


def real_controls(state: State, ctx: Ctx, real: RealCases, selection: dict) -> str:
    t = ctx.t
    out = [h(ctx, 2, t("inv_controls")), case_picker(state, ctx, real), f'<h3>{html.escape(t("real_pair"))}</h3>']
    picks = []
    for pid in real.windows:
        pair = real.pairs[pid]
        text = inline(ctx, spans(name(pair["product"]), " ← ", name(pair["input"])))
        picks.append(f'<button type="button" class="pick{" on" if pid == selection["pair"] else ""}" data-param="pair" '
                     f'data-v="{html.escape(pid)}" data-drop="t1">{text}</button>')
    out.append(f'<div class="picks col">{"".join(picks)}</div>')
    out.append(f'<h3>{html.escape(t("real_month"))}</h3>')
    months = "".join(f'<button type="button" class="pick mo{" on" if m == selection["t1"] else ""}" data-param="t1" '
                     f'data-v="{m}"><time>{m}</time></button>' for m in reversed(real.windows[selection["pair"]]))
    out.append(f'<div class="picks months">{months}</div>')
    out.append(p(ctx, t("real_all_windows"), cls="note"))
    return "".join(out)


def real_notes(ctx: Ctx, real: RealCases) -> str:
    """Что обязательно сказать о реальном случае — крупно и до вердикта. Тексты пометок — из real_pairs.json."""
    t, cfg = ctx.t, real.config
    head = (f'<p class="big"><span class="badge real">{html.escape(t("real_badge"))}</span> '
            f'{inline(ctx, spans(name(cfg["source"]), ". ", t("real_method")))}</p>')
    items = [spans(strong(t("real_proxy")), " ", name(cfg["proxy_note"])),
             spans(strong(t("real_noise")), " ", name(cfg["noise_note"])),
             spans(strong(t("real_honest")), " ", name(cfg["honest_note"])),
             spans(strong(t("real_no_cause")))]
    foot = p(ctx, name(cfg["availability_note"]), " ", name(cfg["rule"]), " ", name(cfg["window_rule"]), " ",
             t("q_source"), ": ", code(real.pairs_source["rel"]), " ", code("sha256:" + real.pairs_sha256), cls="note")
    return f'<section class="panel realnotes">{head}{ul(ctx, items, "big")}{foot}</section>'


def windows_summary(ctx: Ctx, real: RealCases, pair: str) -> str:
    """Сколько окон — какой исход: сводка прогона по всем полным окнам. Блока нет, если нет файла сводки."""
    src = real.windows_source
    if src is None:
        return ""
    t, doc = ctx.t, src["doc"]

    def n(path: str):
        try:
            return json_number(ctx, "windows", src, path)
        except (KeyError, IndexError, TypeError, ValueError):
            return None

    rows = []
    for i, r in enumerate(doc.get("by_status") if isinstance(doc.get("by_status"), list) else []):
        count = n(f"by_status.{i}.windows")
        if not isinstance(r, dict) or count is None:
            continue
        status, stop = str(r.get("status")), str(r.get("stop_condition"))
        mine = n(f"by_pair.{pair}.{status}/{stop}")
        words = t("real_withheld_short") if status in DETERMINATE else status_text(ctx, status, stop)
        rows.append([spans(words), code(status), code(stop), [count],
                     [mine] if mine is not None else spans(t("none"))])
    if not rows:
        return ""
    total, ok, failed = n("windows"), n("both_checkers_ok"), n("core_failures")
    facts = kv(ctx, [(t("win_total"), [total] if total is not None else None),
                     (t("win_checked"), [ok] if ok is not None else None),
                     (t("win_failures"), [failed] if failed is not None else None),
                     (t("q_source"), spans(code(src["rel"]), " ", code("sha256:" + src["sha256"])))], "inlinekv")
    reading = p(ctx, name(doc["reading"]), cls="note") if isinstance(doc.get("reading"), str) else ""
    body = reading + facts + table(ctx, [t("outcome"), t("status"), t("stop"), t("win_all"), t("win_pair")], rows,
                                   numeric=(3, 4), cls="data")
    return section(ctx, t("win_title"), body)


# ---------- разбор на реальных данных: сигнал → оставшиеся гипотезы → ограничения → какие данные нужны ----------

W7_NOTES = ("w7_overlap", "w7_nominal", "w7_base", "w7_mapping")


def executed_measurements(v) -> list[dict]:
    order = []
    for j in v.journal:
        if j["action"] == "measurement_executed":
            order += [x for x in j["refs"] if v.typed(x, "measurement") is not None and x not in order]
    out = [v.recs[x] for x in order if v.recs[x]["status"] == "executed"]
    return out + [m for m in v.of("measurement") if m["status"] == "executed" and m not in out]


def screening_line(state: State, ctx: Ctx, pid: str) -> str:
    """Сигнал скрининга по этой паре — только из настоящего файла сигналов; пример формата сюда не попадает."""
    t = ctx.t
    for f in state.signals:
        if f.example or f.error:
            continue
        for i, s in enumerate(f.doc["signals"]):
            if s["pair_id"] != pid:
                continue
            base = f"signals.{i}"
            viewed = isinstance(f.doc.get("source"), dict) and f.doc["source"].get("viewed_before_declaration") is True
            return (f'<h3>{html.escape(t("sig_title"))}</h3>'
                    + kv(ctx, [
                        (t("sig_status"), spans(strong(t("sig_" + s["status"])), Tid(" (", code(s["status"]), ")"))),
                        (t("sig_asym"), scalar(ctx, f, f"{base}.asymmetry", s.get("asymmetry"))),
                        (t("sig_p_adj"), scalar(ctx, f, f"{base}.p_adjusted", s.get("p_adjusted"))),
                        (t("file"), spans(code(f.rel), " ", code("sha256:" + f.sha256), "; ", t("sig_hash"), " ",
                                          t("sig_hash_ok" if f.hash_ok else "sig_hash_bad"))),
                    ], "inlinekv")
                    + p(ctx, strong(t("sig_caption")), spans(" ", t("sig_viewed")) if viewed else None, cls="note"))
    return ""


def real_signal(state: State, ctx: Ctx, pid: str) -> str:
    """Что наблюдается: изменения по выполненным измерениям простыми словами. Заместитель помечен."""
    t, v = ctx.t, ctx.v
    rows = []
    for m in executed_measurements(v):
        out = m["outcome"]
        oc = v.typed(out["calculation_id"], "calculation") if out else None
        change = oc["inputs"][0] if oc is not None and oc["inputs"] else None
        labels = out["labels"] if out else []
        words = label(ctx, "out_", labels[0]) if len(labels) == 1 else t("out_ambiguous")
        if m.get("indicator") == "proxy":
            mark = spans(strong(t("proxy_mark")))
        elif m["variable"] == "upstream_cost":
            mark = spans(t("proxy_declared"))
        else:
            mark = []
        rows.append([spans(strong(label(ctx, "var_", m["variable"]) or None),
                           Tid(" (", v.ident(m["variable"], m, "variable"), ")")),
                     spans(strong(words or None), Tid(" (", codes(ctx, labels), ")")),
                     value(ctx, change) if change else spans(t("no_value")), mark])
    body = table(ctx, [t("variable"), t("outcome"), t("change"), t("note")], rows, numeric=(2,)) if rows \
        else p(ctx, t("no_measurements"))
    body += p(ctx, strong(t("real_signal_note")), cls="big")
    return section(ctx, t("real_signal_title"), body + screening_line(state, ctx, pid), numbered=True)


def real_hypotheses(ctx: Ctx, q: dict | None) -> str:
    """Объяснения, не исключённые выполненными измерениями; исключённые — в раскрытии."""
    t, v = ctx.t, ctx.v

    def answers(x):
        found = [v.answers[k] for k in v.answer_of.get(x["id"], []) if q is None or k[0] == q["id"]]
        return _joined([v.text(a["text"], None, "answer.text") for a in found])

    left = [x for x in v.of("hypothesis") if x["state"] != "eliminated"]
    gone = [x for x in v.of("hypothesis") if x["state"] == "eliminated"]
    body = p(ctx, t("real_hyps_note"), cls="note")
    body += table(ctx, [t("hyp"), t("name"), t("answer_class")],
                  [[v.ident(x["id"]), v.text(x["label"], x, "label"), answers(x)] for x in left])
    if gone:
        rows = [[v.ident(x["id"]), v.text(x["label"], x, "label"),
                 v.text(x["eliminated_by"]["reason"], x, "eliminated_by.reason") if x["eliminated_by"] else []]
                for x in gone]
        body += (f'<details class="rule"><summary>{html.escape(t("real_hyps_gone"))}</summary>'
                 + table(ctx, [t("hyp"), t("name"), t("eliminated_by")], rows) + "</details>")
    return section(ctx, t("real_hyps_title"), body, numbered=True)


def definite(vd: dict | None) -> bool:
    return vd is not None and (vd["status"] in DETERMINATE or vd["answer"] is not None)


def real_limits(state: State, ctx: Ctx, vd: dict | None, checked: Checked) -> str:
    """Почему определённого вывода нет и в каких пределах верно показанное."""
    t, v = ctx.t, ctx.v
    out = []
    if vd is None:
        out.append(p(ctx, strong(t("no_verdict")), cls="big"))
    elif definite(vd):
        out.append(p(ctx, strong(t("real_withheld")), cls="big"))
    else:
        stop = v.stop or ""
        out.append(p(ctx, strong(t("real_no_conclusion"), ": ", label(ctx, "stop_", stop) or None),
                     spans(Tid(" (", v.ident(stop), ")")) if stop else None, cls="big"))
        if vd["blocking_reason"]:
            out.append(p(ctx, v.text(vd["blocking_reason"], vd, "blocking_reason")))
    out.append(check_line(ctx, checked))
    if vd is not None and not definite(vd):
        for title, key in ((t("limits"), "limits"), (t("assumptions"), "assumptions")):
            items = [v.text(x, vd, key) for x in vd[key]]
            if items:
                out.append(f"<h3>{html.escape(title)}</h3>" + ul(ctx, items))
    notes = [spans(t(k)) for k in W7_NOTES]
    reason = state.monitor.declared.get("index", {}).get("window_reason") if state.monitor is not None else None
    if isinstance(reason, str) and reason:   # дословная пометка объявления набора: откуда известно о расчётной базе
        notes[W7_NOTES.index("w7_base")] += spans(" ", name(reason))
    out.append(f'<h3>{html.escape(t("w7_title"))}</h3>' + ul(ctx, notes))
    return section(ctx, t("real_limits_title"), "".join(out), cls="reallimits", numbered=True)


def real_needs(ctx: Ctx, vd: dict | None) -> str:
    """Какие данные нужны: список измерений из записи вердикта простыми словами."""
    t, v = ctx.t, ctx.v
    out = []
    if v.stop == "proxy_limited" or any(m.get("indicator") == "proxy" for m in v.of("measurement")):
        out.append(p(ctx, strong(t("need_proxy")), cls="big"))
    if vd is not None and not definite(vd):
        wws = vd["what_would_suffice"]
        ids = list(wws["measurement_ids"]) if wws is not None else []
        ids += [x for x in vd["measurements_that_would_identify"] if x not in ids]
        items = []
        for mid in ids:
            m = v.typed(mid, "measurement")
            if m is None:
                items.append(spans(v.ident(mid), " — ", t("o_missing")))
                continue
            if m.get("indicator") == "proxy":   # в записи измерения доступность относится к заместителю, а не к прямым данным
                items.append(spans(strong(label(ctx, "need_", m["variable"], "need_other")), " — ", v.ident(mid), "; ",
                                   t("need_proxy_row")))
                continue
            items.append(spans(strong(label(ctx, "need_", m["variable"], "need_other")), " — ", v.ident(mid), "; ",
                               enum(ctx, "av_", m["availability"]), "; ", sanction(ctx, m, True)))
        if items:
            out.append(p(ctx, t("real_needs_note"), cls="note") + ul(ctx, items, "big"))
        else:
            out.append(p(ctx, t("next_unattainable")))
        if wws is not None and wws["description"]:
            out.append(p(ctx, v.text(wws["description"], vd, "what_would_suffice.description"), cls="note"))
        out.append(request_drafts(ctx, vd))
    return section(ctx, t("real_needs_title"), "".join(out), numbered=True)


def real_main(state: State, ctx: Ctx, real: RealCases, selection: dict, checked: Checked) -> str:
    t, v = ctx.t, ctx.v
    q = v.case["questions"][0] if v.case["questions"] else None
    vd = next((x for x in v.live if q is not None and x["subject"] == {"type": "question", "id": q["id"]}), None)
    # блоки собираются в порядке показа: номера шагов идут подряд
    parts = [real_notes(ctx, real), real_signal(state, ctx, selection["pair"]), real_hypotheses(ctx, q),
             real_limits(state, ctx, vd, checked), real_needs(ctx, vd)]
    record = step_observed(ctx, q) + step_measurements(ctx)
    if vd is not None and not definite(vd):   # определённый ответ на реальных данных не показывается и здесь
        record += section(ctx, t("step_verdict"), verdict_details(ctx, vd), numbered=True)
    parts.append(f'<details class="record"><summary>{html.escape(t("real_record_title"))}</summary>{record}</details>')
    parts.append(windows_summary(ctx, real, selection["pair"]))
    return "".join(parts)


def investigation_view(state: State, lang: str, case, selection: dict) -> str:
    real = case if isinstance(case, RealCases) else None
    checked = run_variant(case, selection)
    if checked.bundle is None:
        ctx = Ctx(lang)
        main = failure(ctx, checked)
    elif real is not None:
        pair = real.pairs[selection["pair"]]
        ctx = Ctx(lang, DemoView(checked.bundle, names=(pair["product"], pair["input"])))
        main = real_main(state, ctx, real, selection, checked)
    else:
        ctx = Ctx(lang, DemoView(checked.bundle))
        t, v = ctx.t, ctx.v
        q = v.case["questions"][0] if v.case["questions"] else None
        vd = next((x for x in v.live if q is not None and x["subject"] == {"type": "question", "id": q["id"]}), None)
        parts = [synthetic_banner(ctx, v), hero(ctx, vd, checked), step_observed(ctx, q), step_hypotheses(ctx, q),
                 step_measurements(ctx)]
        if vd is not None:
            parts.append(section(ctx, t("step_verdict"), hero(ctx, vd, small=True) + verdict_details(ctx, vd),
                                 numbered=True))
            parts.append(section(ctx, t("step_next"), next_step(ctx, vd) + request_drafts(ctx, vd), numbered=True))
        main = "".join(parts)
    controls = real_controls(state, ctx, real, selection) if real is not None \
        else controls_panel(state, ctx, case, selection)
    return (f'<div class="inv"><aside class="controls panel">{controls}</aside><div class="steps">{main}</div></div>'
            + ctx.origins(record_origin))


# ---------- «Проверка утверждения» и «Слепая зона» ----------

def claimed_value(ctx: Ctx, claim: dict, vd: dict) -> list:
    """Заявленное число показывается, только если оно равно значению расчёта основания; иначе — не выводится."""
    v = ctx.v
    x = claim["formal"]["value"]
    if not is_number(x):
        return spans(ctx.t("not_shown"))
    allowed = [s for s in v.candidates([claim, vd])
               if s.field.startswith("params.") or (s.field == "output.value" and s.id == claim["calculation_id"])]
    d = to_decimal(x)
    token = str(int(d)) if d == d.to_integral_value() else format(d.normalize(), "f")
    found = match_token(token, allowed)
    return [found] if found is not None else spans(ctx.t("not_shown"))


def claim_panel(ctx: Ctx, claim: dict, vd: dict) -> str:
    t, v = ctx.t, ctx.v
    f = claim["formal"]
    by = claim["stated_by"]
    rows = [
        (t("claim"), spans(strong(v.text(claim["text"], claim, "text", also=[vd])),
                           Tid(" (", v.ident(claim["id"]), ")"))),
        (t("author"), spans(label(ctx, "au_", by["kind"]) or None, ": ", v.text(by["name"], claim, "stated_by.name"),
                            "; ", t("stated"), " ", v.date(claim["stated_at"]))),
    ]
    if f is not None:
        rows.append((t("formal"), spans(
            t("metric"), " ", v.ident(f["metric"], claim, "formal.metric"), "; ", t("population"), ": ",
            v.text(f["population"], claim, "formal.population") if f["population"] else t("none"), "; ",
            t("condition"), ": ",
            label(ctx, "op_", f["operator"]) or None, Tid(" (", v.ident(f["operator"]), ")"))))
        rows.append((t("claimed"), spans(claimed_value(ctx, claim, vd), " ",
                                         v.text(f["unit"], claim, "formal.unit") if f["unit"] else None)))
    if claim["calculation_id"]:
        rows.append((t("calc"), spans(v.ident(claim["calculation_id"]), ": ", value(ctx, claim["calculation_id"]))))
    return kv(ctx, rows, "claim")


def _period(p) -> tuple[date, date] | None:
    try:
        return date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
    except (KeyError, TypeError, ValueError):
        return None


def covered(period, observed: list) -> bool:
    """Каждый день периода покрыт объединением периодов наблюдений, целиком лежащих в нём (правило об области)."""
    span = _period(period)
    if span is None:
        return False
    cursor = span[0]
    for start, end in sorted(x for x in observed if x[0] >= span[0] and x[1] <= span[1]):
        if start > cursor:
            return False
        cursor = max(cursor, end + timedelta(days=1))
    return cursor > span[1]


def scope_panel(ctx: Ctx, claim: dict, vd: dict) -> str:
    """Область утверждения: что заявлено (запись scope) против того, что покрывают наблюдения основания вердикта."""
    t, v = ctx.t, ctx.v
    obs = [v.recs[x] for x in v.closure(v.seeds(vd)) if v.recs[x]["type"] == "observation"]
    scope = (claim["formal"] or {}).get("scope") if claim.get("formal") else None

    def periods(rows) -> list:
        seen, out = set(), []
        for o in sorted(rows, key=lambda o: (o["observed_period"]["start"], o["observed_period"]["end"])):
            key = (o["observed_period"]["start"], o["observed_period"]["end"])
            if key not in seen:
                seen.add(key)
                out.append(spans(v.date(key[0]), " — ", v.date(key[1])))
        return _joined(out, "; ") if out else spans(t("none"))

    def uniq(values, fld) -> list:
        items = sorted({x for x in values if isinstance(x, str)})
        return _joined([v.ident(x) if fld != "product" else v.text(x, None, "entity.product") for x in items]) \
            if items else spans(t("none"))

    variables = [o["variable"] for o in obs]
    products = [o["entity"]["product"] for o in obs]
    regions = [o["entity"]["region"] for o in obs]
    if not isinstance(scope, dict):
        rows = [[spans(t("variable")), uniq(variables, "variable")], [spans(t("product")), uniq(products, "product")],
                [spans(t("region")), uniq(regions, "region")], [spans(t("cov_data")), periods(obs)]]
        return (f'<h3>{html.escape(t("scope_title"))}</h3>'
                + p(ctx, strong(t("scope_none")), ". ", t("scope_none_note"), cls="check bad")
                + table(ctx, [t("scope_field"), t("scope_data")], rows))

    def inside(o, period) -> bool:
        a, b = _period(o["observed_period"]), _period(period)
        return a is not None and b is not None and a[0] >= b[0] and a[1] <= b[1]

    def coverage(period) -> bool:
        return all(covered(period, [_period(o["observed_period"]) for o in obs
                                    if o["entity"]["region"] == region and inside(o, period)])
                   for region in scope["regions"])

    flags: list[bool] = []

    def same(flag: bool) -> list:
        flags.append(bool(flag))
        return spans(strong(t("yes") if flag else t("no")))

    base = scope.get("base_period")
    in_period = [o for o in obs if inside(o, scope["period"])]
    in_base = [o for o in obs if base and inside(o, base)]
    outside = [o for o in obs if o not in in_period and o not in in_base]
    rows = [
        [spans(t("variable")), v.ident(scope["variable"], claim, "formal.scope.variable"), uniq(variables, "variable"),
         same(set(variables) <= {scope["variable"]})],
        [spans(t("product")), v.text(scope["product"], claim, "formal.scope.product") if scope["product"]
         else spans(t("scope_any_product")), uniq(products, "product"),
         same(scope["product"] is None or set(products) <= {scope["product"]})],
        [spans(t("region")), _joined([v.ident(x) for x in scope["regions"]]), uniq(regions, "region"),
         same(set(regions) <= set(scope["regions"]))],
        [spans(t("period")), spans(v.date(scope["period"]["start"]), " — ", v.date(scope["period"]["end"])),
         periods(in_period), same(not outside)],
        [spans(t("scope_base")), spans(v.date(base["start"]), " — ", v.date(base["end"])) if base
         else spans(t("scope_no_base")), periods(in_base) if base else spans(t("none")), same(not outside)],
        [spans(t("scope_coverage")), spans(t("period")),
         spans(t("cov_full") if coverage(scope["period"]) else t("cov_partial")), same(coverage(scope["period"]))],
    ]
    if base:
        rows.append([spans(t("scope_coverage")), spans(t("scope_base")),
                     spans(t("cov_full") if coverage(base) else t("cov_partial")), same(coverage(base))])
    marks = ["" if ok else "ax-fail" for ok in flags]
    return (f'<h3>{html.escape(t("scope_title"))}</h3>'
            + table(ctx, [t("scope_field"), t("scope_claimed"), t("scope_data"), t("scope_same")], rows, row_cls=marks)
            + p(ctx, t("scope_human"), cls="note"))


def bundle_plaque(ctx: Ctx) -> str:
    """Плашка пакета: синтетические данные, если так помечен кейс или хотя бы одно наблюдение, иначе реальные."""
    return plaque(ctx, "synthetic", ctx.t("syn_bundle")) if ctx.v.synthetic else plaque(ctx, "real", ctx.t("real_bundle"))


def engine_blocks(lang: str, checked: Checked, engine: str, ns: str, scope: bool) -> str:
    """Вердикты одного механизма в одном пакете: утверждение, область, итог, расчёты, прежние прогоны."""
    if checked.bundle is None:
        return failure(Ctx(lang), checked)
    ctx = Ctx(lang, DemoView(checked.bundle), ns=ns)
    t, v = ctx.t, ctx.v
    sources = _joined([spans(code(s["file"]), " ", code("sha256:" + s["sha256"])) for s in checked.sources], " · ")
    out = [bundle_plaque(ctx)]
    live = [x for x in v.live if x["computed_by"]["engine"] == engine]
    if not live:
        out.append(p(ctx, t("no_engine_verdict")))
    for vd in live:
        claim = v.typed(vd["subject"]["id"], "claim")
        head = claim_panel(ctx, claim, vd) if claim is not None else ""
        if claim is not None and scope:
            head += scope_panel(ctx, claim, vd)
        out.append(section(ctx, t("claim"), head + hero(ctx, vd, checked)))
        out.append(section(ctx, spans(t("run_live"), ": ", v.ident(vd["id"])), verdict_details(ctx, vd)))
        out.append(section(ctx, t("wws"), next_step(ctx, vd)))
        prev = vd["supersedes"]
        seen = set()
        while prev and prev not in seen:
            seen.add(prev)
            old = v.typed(prev, "verdict")
            if old is None:
                break
            title = spans(t("run_earlier"), ": ", v.ident(prev), " — ", t("superseded"))
            body = hero(ctx, old, small=True) + verdict_details(ctx, old)
            body += f'<h3>{html.escape(t("wws"))}</h3>' + next_step(ctx, old)
            out.append(section(ctx, title, body, cls="superseded"))
            prev = old["supersedes"]
    out.append(p(ctx, t("static_source"), " ", sources, cls="note files"))
    return "".join(out) + ctx.origins(record_origin)


def engine_view(state: State, lang: str, engine: str) -> str:
    """Экран механизма. Для PROOF ENGINE сначала идут пакеты реальных утверждений (если есть), затем синтетический."""
    out = []
    if engine == "proof_engine":
        t = Ctx(lang).t
        if state.claims:
            out.append(f'<h2 class="group">{html.escape(t("claims_real_title"))}</h2>')
            out += [engine_blocks(lang, checked, engine, f"r{i}x", True) for i, checked in enumerate(state.claims)]
        else:
            out.append(f'<p class="note">{html.escape(t("claims_real_none"))}</p>')
    out.append(engine_blocks(lang, state.static, engine, "o", engine == "proof_engine"))
    return "".join(out)
