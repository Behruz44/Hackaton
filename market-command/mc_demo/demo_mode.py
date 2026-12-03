"""Режим демонстрации для жюри: шесть шагов четырёхминутного сценария на тех же вычислениях, что рабочее место.

    /?screen=workbench&w.fn=demo&w.step=1..6   (+ контекст: w.pair, w.len, w.end, w.from, w.to, данные, w.c.text)

  1  Реальный товар: ряд набора siat 1329 из каталога F1 — источник, sha256 снимка, месяцы, наблюдения, график цены.
  2  Ценовой сигнал F3 по паре: статус, p, p с поправкой в своей семье и по всем парам таблицы, асимметрия; график
     цен товара и входа за окно — ровно те ряды, которые получил mc_screen (sha256 входа сверяется с ответом F3).
  3  Расследование F4 той же пары, годовое окно: вердикт или отказ ядра, живые гипотезы, «что поможет» и стоимость.
  4  Специалист вводит данные (объём, маржа): entered_changes и observed_changes, ответ до и после.
  5  Проверка утверждения F5 текстом (w.c.text): разбор и вердикт с числом пересчёта.
  6  Дело: шаги 2–5 этой демонстрации в деле сервера, ссылки на /case.html и /case.json.

Записанных заранее результатов нет: каждый шаг вызывает функции mc_mvp тем же путём, что страница рабочего места
(mc_demo.workbench.compute с формой из того же белого списка), числа страницы — поля этих ответов с источником
json:<документ>:<путь>. Введённые на шагах 4 и 5 значения — вход специалиста, а не результат: они показаны как ввод.
Синтетики в демонстрации нет; если ответ функции помечен синтетическим, шаг показывает плашку «синтетические».
Без сценариев страницы и внешних ресурсов: переходы — обычные ссылки.
"""
from __future__ import annotations

import html

from mc_contracts.hashing import canonical, sha256_hex
from mc_report.doc import Date, spans, strong

from .render import Ctx, hero_flag, inline, line_chart, name, p

STEPS = 6
PAIR = "bread_flour1"
# вход специалиста шага 4 (как в сценарии investigate_entered): объём продаж и доля маржи в начале и конце окна
DEMO_VALUES = {"volume": ("1200", "1100"), "margin": ("0.2", "0.3")}
MONTHS_LOC = ("январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре",
              "ноябре", "декабре")
MONTHS_DAT = ("январю", "февралю", "марту", "апрелю", "маю", "июню", "июлю", "августу", "сентябрю", "октябрю",
              "ноябрю", "декабрю")


def default_text(product: str, start: str, end: str) -> str:
    """Текст утверждения шага 5 по умолчанию — ввод специалиста о том же товаре и тех же месяцах, что окно F4.
    Величина «более чем на 1%» — утверждение, которое проверяется, а не ответ."""
    a, b = int(end[5:]) - 1, int(start[5:]) - 1
    return (f"{product} подорожал более чем на 1% в {MONTHS_LOC[a]} {end[:4]} года "
            f"к {MONTHS_DAT[b]} {start[:4]} года.")


def _w():
    from . import workbench
    return workbench


# ---------- вычисление: те же вызовы, что у страниц рабочего места ----------

def sub_queries(form: dict) -> dict:
    """Адреса форм рабочего места, которыми считается каждый шаг (белый список parse_form)."""
    w = _w()
    cat = {p["id"]: p for p in w.wb.call("F1", "pairs").get("items") or []}
    pair = cat.get(form["pair"]) or {}
    from mc_model.real_case import _shift
    end = form["end"]
    start4 = _shift(end, int(form["len"]))
    values = dict(form["values"]) if form["values"] else {k: tuple(float(x) for x in v) for k, v in DEMO_VALUES.items()}
    data_q = {}
    for k, (v0, v1) in sorted(values.items()):
        data_q.update({f"w.{k}": "1", f"w.{k}0": _plain(v0), f"w.{k}1": _plain(v1)})
    text = (form.get("claim_text") or {}).get("text") or default_text(pair.get("output_name_ru", ""), start4, end)
    return {
        "f3": {"w.fn": "screen", "w.in": pair.get("input_id", ""), "w.out": pair.get("output_id", ""),
               "w.from": form["from"], "w.to": form["to"]},
        "f4": {"w.fn": "inv", "w.pair": form["pair"], "w.len": form["len"], "w.end": end},
        "f4d": {"w.fn": "inv", "w.pair": form["pair"], "w.len": form["len"], "w.end": end, **data_q},
        "f5": {"w.fn": "claim", "w.c.text": text},
    }


def _plain(v) -> str:
    s = repr(float(v))
    return s[:-2] if s.endswith(".0") else s


STEP_CALLS = {1: (), 2: ("f3",), 3: ("f4",), 4: ("f4", "f4d"), 5: ("f5",), 6: ()}


def compute(state, form: dict) -> dict:
    """Результат шага: документы экрана (числа — с источником) и вызовы, которые сервер журналирует как шаги работы."""
    w = _w()
    step = form["step"]
    qs = sub_queries(form)
    out = {"result": {"status": "ok", "step": step}, "bundle": None, "checked": None,
           "docs": {"wbreg": {"functions": w.wb.FUNCTIONS, "modules": w.wb.modules(), "screen": w.FUNCTION}},
           "calls": []}
    demo = {"step": step, "steps": STEPS, "pair": form["pair"]}
    if step in (1, 2):
        cat_q = {"w.fn": "catalog"}
        cat = w.compute(state, w.parse_form(cat_q))["result"]       # тот же вызов, что страница каталога F1
        series = cat["series"]
        items = {s["id"]: s for s in series.get("items") or []}
        f3 = qs["f3"]
        demo["output_series"] = items.get(f3["w.out"])
        demo["input_series"] = items.get(f3["w.in"])
        demo["prices"] = _prices(form, f3)
        out["calls"].append(("f1", "catalog", cat_q, cat))
    for key in STEP_CALLS[step]:
        q = qs[key]
        sub = w.parse_form(q)
        res = w.compute(state, sub)
        out["calls"].append((key, sub["fn"], q, res["result"]))
        for k, v in res["docs"].items():
            if k in ("wbreg",):
                continue
            out["docs"][k + ("0" if key == "f4" and step == 4 else "")] = v
        if key == "f3":
            ovr = res["docs"].get("wbovr") or {}
            demo["f3_same_input"] = (demo.get("prices") or {}).get("input_sha256") == \
                ((res["result"].get("provenance") or {}).get("params") or {}).get("core_input_sha256")
            demo["f3_row"] = next((i for i, r in enumerate(ovr.get("rows") or [])
                                   if r.get("pair_id") == form["pair"]), None)
    if step == 6:
        c = w.case_build(state)
        out["docs"]["wbcase"] = w._case_doc(c)
        demo["case_status"] = c["status"]
    demo["queries"] = qs
    out["docs"]["wbdemo"] = demo
    return out


def _prices(form: dict, f3: dict) -> dict:
    """Ряды цен товара и входа за окно F3 — тот же вход mc_screen, что получает F3 (тот же путь mc_data)."""
    from mc_mvp import screening_live as sl
    snap = sl._snapshot()
    declared = sl._declared_pairs()
    doc = sl._family_doc(declared, snap["observations"], form["from"], form["to"])
    pair = next(p for p in doc["pairs"] if p["pair_id"] == form["pair"])
    return {"months": pair["months"], "output_price": pair["output_price"], "input_price": pair["input_price"],
            "output_name": pair["output_name"], "input_name": pair["input_name"],
            "input_sha256": "sha256:" + sha256_hex(canonical(doc)), "source": doc["source"]}


# ---------- переходы ----------

def context(form: dict, step: int) -> dict:
    """Параметры ссылки на шаг step: тот же контекст (пара, окна, введённые данные, текст утверждения)."""
    q = {"w.fn": "demo", "w.step": str(step), "w.pair": form["pair"], "w.len": form["len"], "w.end": form["end"],
         "w.from": form["from"], "w.to": form["to"]}
    if step >= 4:
        values = form["values"] or {k: tuple(float(x) for x in v) for k, v in DEMO_VALUES.items()}
        for k, (v0, v1) in sorted(values.items()):
            q.update({f"w.{k}": "1", f"w.{k}0": _plain(v0), f"w.{k}1": _plain(v1)})
    if step >= 5 and (form.get("claim_text") or {}).get("text"):
        q["w.c.text"] = form["claim_text"]["text"]
    return q


def nav(ctx: Ctx, form: dict) -> str:
    w, t, step = _w(), ctx.t, form["step"]
    dots = []
    for k in range(1, STEPS + 1):
        cur = ' aria-current="step"' if k == step else ""
        dots.append(f'<a class="dstep{" on" if k == step else ""}{" done" if k < step else ""}"{cur} '
                    f'href="{w.wb_href(ctx, **context(form, k))}"><span class="dn" aria-hidden="true"></span>'
                    f'{html.escape(t(f"dm_s{k}"))}</a>')
    out = f'<nav class="dsteps" aria-label="{html.escape(t("dm_steps"))}">{"".join(dots)}</nav>'
    return out


def next_link(ctx: Ctx, form: dict) -> str:
    w, t, step = _w(), ctx.t, form["step"]
    parts = []
    if step > 1:
        parts.append(f'<a class="go dprev" data-go="demo-prev" href="{w.wb_href(ctx, **context(form, step - 1))}">'
                     f'{html.escape(t("dm_prev"))}</a>')
    if step < STEPS:
        nxt = context(form, step + 1)
        if step == 4 and "w.c.text" not in nxt:   # на шаг 5 — текст утверждения о том же товаре и окне F4
            nxt["w.c.text"] = sub_queries(form)["f5"]["w.c.text"]
        parts.append(f'<a class="go dnext" data-go="demo-next" href="{w.wb_href(ctx, **nxt)}">'
                     f'{html.escape(t("dm_next"))} <span aria-hidden="true">→</span> '
                     f'{html.escape(t(f"dm_s{step + 1}"))}</a>')
    return f'<div class="dgo">{"".join(parts)}</div>'


# ---------- элементы ----------

def _num(ctx, key, doc, path, what, decimals=None):
    return _w()._num(ctx, key, doc, path, what, decimals)


def tile(ctx: Ctx, label: str, value: list, note: list | None = None, cls: str = "", vcls: str = "") -> str:
    return (f'<div class="dtile {cls}"><div class="dlabel">{html.escape(label)}</div>'
            f'<div class="dval {vcls}">{inline(ctx, value)}</div>'
            + (f'<div class="dnote">{inline(ctx, note)}</div>' if note else "") + "</div>")


def source_line(ctx: Ctx, s: dict, key: str, doc: dict, base: str) -> str:
    t, what = ctx.t, "catalog.list_series"
    return p(ctx, strong(t("dm_source")), " ", *name(s.get("source") or ""), " · ", *name(s.get("source_url") or ""),
             " · ", t("dm_snapshot"), " ", *name("sha256:" + (s.get("snapshot_sha256") or "")), " · ",
             t("dm_retrieved"), " ", *name(s.get("retrieved_at") or ""), cls="dsrc")


def price_chart(ctx: Ctx, doc: dict, single: bool = False) -> str:
    w, t = _w(), ctx.t
    pr = doc.get("prices") or {}
    months = pr.get("months") or []
    series = []
    for col, title in (("output_price", pr.get("output_name")), ("input_price", pr.get("input_name"))):
        pts = {}
        for i, m in enumerate(months):
            n = w.live_number(ctx, "wbdemo", doc, f"prices.{col}.{i}", "mc_data → вход mc_screen")
            if n is not None:
                pts[m] = n
        series.append((title or col, pts))
        if single:
            break
    chart = line_chart(ctx, months, series, t("dm_chart_label"), t("dm_chart_cap"))
    return f'<figure class="dchart panel">{chart}</figure>'


def real_badge(ctx: Ctx, synthetic: bool) -> str:
    t = ctx.t
    if synthetic:
        return f'<span class="badge syn dbadge">{html.escape(t("synthetic"))}</span>'
    return f'<span class="badge real dbadge">{html.escape(t("real_badge"))}</span>'


# ---------- шаги ----------

def step1(ctx: Ctx, res: dict) -> str:
    t, doc = ctx.t, res["docs"]["wbdemo"]
    s = doc.get("output_series") or {}
    i = doc.get("input_series") or {}
    what = "catalog.list_series"
    tiles = (tile(ctx, t("dm_unit"), name(s.get("unit") or ""))
             + tile(ctx, t("dm_period"), spans(Date(s["periods"][0]), " — ", Date(s["periods"][1])) if s.get("periods")
                    else spans("—"), vcls="dates")
             + tile(ctx, t("dm_nobs"), _num(ctx, "wbdemo", doc, "output_series.n_obs", what))
             + tile(ctx, t("dm_missing"), _num(ctx, "wbdemo", doc, "output_series.missing", what)))
    head = (f'<div class="dhead"><p class="dbadgeline">{real_badge(ctx, False)}</p><h2 class="dtitle">{inline(ctx, name(s.get("name_ru") or ""))}</h2>'
            f'<p class="dsub">{inline(ctx, spans(*name(s.get("variable_ru") or ""), " · ", *name(s.get("region") or "")))}</p></div>')
    inp = p(ctx, strong(t("dm_input")), " ", *name(i.get("name_ru") or ""), " · ", t("dm_nobs"), " ",
            *_num(ctx, "wbdemo", doc, "input_series.n_obs", what), cls="dsub")
    return (head + f'<div class="dtiles">{tiles}</div>' + price_chart(ctx, doc, single=True) + inp
            + source_line(ctx, s, "wbdemo", doc, "output_series"))


def step2(ctx: Ctx, res: dict) -> str:
    t, docs = ctx.t, res["docs"]
    doc, r = docs["wbdemo"], docs.get("wbscr") or {}
    ovr = docs.get("wbovr") or {}
    if r.get("schema") != "mc_mvp.screening_live/0.1":
        return f'<div class="hero refusal small"><div class="status">{html.escape(t("dm_no_module"))}</div></div>'
    what = "screening_live.run"
    status = r["status"]
    idx = doc.get("f3_row")
    fam = (r.get("holm") or {}).get("family_size")
    big = {"signal": "dm_sig_signal", "no_signal": "dm_sig_none", "refused": "dm_sig_refused"}[status]
    hero = (f'<div class="hero {"refusal" if status == "refused" else "result"} dhero" data-status="{status}">'
            f'{hero_flag(ctx, "refusal" if status == "refused" else "result")}'
            f'<div class="dlabel">{html.escape(t("dm_f3_status"))}</div>'
            f'<div class="dstatus">{html.escape(t(big))}</div>'
            f'<p class="dnotice">{inline(ctx, name(r.get("notice") or ""))}</p></div>')
    tiles = (tile(ctx, t("wb_ov_col_p"), _num(ctx, "wbscr", r, "p_value", what), cls="key")
             + tile(ctx, t("wb_ov_col_p_family"), _num(ctx, "wbscr", r, "p_adjusted", what),
                    spans(t("dm_family_of"), " ", *_num(ctx, "wbscr", r, "holm.family_size", what), " ",
                          t("wb_ov_family_size")) if fam else None, cls="key")
             + tile(ctx, t("wb_ov_col_p_table"),
                    _num(ctx, "wbovr", ovr, f"rows.{idx}.p_holm_table", "screening_live.run_all") if idx is not None
                    else spans("—"),
                    spans(*_num(ctx, "wbovr", ovr, "table_wide.size", "screening_live.run_all"), " ",
                          t("wb_ov_table_pairs"), " · ", t("dm_reference")) if idx is not None else None)
             + tile(ctx, t("dm_asym"), _num(ctx, "wbscr", r, "statistics.asymmetry", what, 2),
                    spans(t("dm_cpt"), " ", *_num(ctx, "wbscr", r, "statistics.cpt_up", what, 2), " / ",
                          *_num(ctx, "wbscr", r, "statistics.cpt_down", what, 2))))
    same = doc.get("f3_same_input")
    note = p(ctx, t("dm_same_input_yes" if same else "dm_same_input_no"), " ",
             *name((doc.get("prices") or {}).get("input_sha256") or ""), cls="dsrc")
    return (hero + f'<div class="dtiles">{tiles}</div>' + price_chart(ctx, doc) + note
            + p(ctx, t("dm_f3_limits"), cls="dsrc"))


def _inv_block(ctx: Ctx, key: str, r: dict, title: str) -> str:
    t, what = ctx.t, "investigate.run"
    if r.get("status") == "ok":
        vd = (r.get("verdict") or {}).get("status")
        label = t("v_" + vd) if vd and ("v_" + vd) in _w()._keys() else (vd or "—")
        kind = "refusal" if vd in ("insufficient_evidence", "non_identifiable", "depends_on_reading") else "result"
        alive = _num(ctx, key, r, "summary.alive_hypotheses", what)
        return (f'<div class="hero {kind} dhero">{hero_flag(ctx, kind)}<div class="dlabel">{html.escape(title)}</div>'
                f'<div class="dstatus">{html.escape(label)}</div>'
                f'<div class="dalive"><span class="dbig">{inline(ctx, alive)}</span> {html.escape(t("dm_alive"))}</div></div>')
    reason = r.get("refusal_reason") or ""
    head, _, rest = reason.partition("; сообщение ядра")   # главное — на плитке, сообщение ядра целиком — ниже
    more = (f'<details class="dmore"><summary>{html.escape(t("dm_core_message"))}</summary>'
            f'<p>{inline(ctx, name(reason))}</p></details>' if rest else "")
    return (f'<div><div class="hero refusal dhero">{hero_flag(ctx, "refusal")}'
            f'<div class="dlabel">{html.escape(title)}</div>'
            f'<div class="dstatus">{html.escape(t("dm_core_refused"))}</div>'
            f'<p class="dnotice small">{inline(ctx, name(head))}</p></div>{more}</div>')


def step3(ctx: Ctx, res: dict) -> str:
    t, docs = ctx.t, res["docs"]
    r = docs.get("wbinv") or {}
    w = _w()
    out = [_inv_block(ctx, "wbinv", r, t("dm_f4_status"))]
    win = r.get("window") or {}
    if win:
        out.append(p(ctx, strong(t("wb_window")), " ", Date(win["start"]), " — ", Date(win["end"]), " · ",
                     *_num(ctx, "wbinv", r, "window.months", "investigate.run"), " ", t("wb_months"), cls="dsub"))
    plan = r.get("plan") or {}
    if plan.get("sets"):
        cards = []
        for i, s in enumerate(plan["sets"][:3]):
            items = " · ".join(html.escape(t("wb_data_" + (x["data"] or "other"))) for x in s["items"])
            cards.append(f'<div class="dset"><div class="dsetname">{items}</div>'
                         f'<div class="dval">{inline(ctx, _num(ctx, "wbinv", r, f"plan.sets.{i}.cost_to_obtain", "investigate.run"))}'
                         f' <span class="dunit">{inline(ctx, name(plan.get("unit") or ""))}</span></div></div>')
        out.append(f'<h3 class="dh3">{html.escape(t("dm_helps"))}</h3><div class="dsets">{"".join(cards)}</div>')
        out.append(p(ctx, t("wb_budget"), " ", *_num(ctx, "wbinv", r, "plan.budget", "investigate.run"), " · ",
                     t("wb_remaining"), " ", *_num(ctx, "wbinv", r, "plan.remaining", "investigate.run"), " ",
                     *name(plan.get("unit") or ""), cls="dsub"))
    if plan.get("real_data_note"):
        out.append(p(ctx, name(plan["real_data_note"]), cls="dsrc"))
    out.append(w.step_hash_line(ctx, docs.get("wbstep")))
    return "".join(out)


def step4(ctx: Ctx, res: dict) -> str:
    t, docs, w = ctx.t, res["docs"], _w()
    before, after = docs.get("wbinv0") or {}, docs.get("wbinv") or {}
    out = [f'<div class="dpair">{_inv_block(ctx, "wbinv0", before, t("dm_before"))}'
           f'<div class="darrow" aria-hidden="true">→</div>{_inv_block(ctx, "wbinv", after, t("dm_after"))}</div>']
    rows = []
    for i, e in enumerate(after.get("entered_changes") or []):
        base = f"entered_changes.{i}"
        rows.append(f'<div class="dset"><div class="dsetname">{html.escape(t("wb_data_" + e["data"]))} '
                    f'<span class="dunit">{html.escape(t("dm_entered"))}</span></div><div class="dval">'
                    + inline(ctx, spans(*_num(ctx, "wbinv", after, base + ".start_value", "investigate.run"), " → ",
                                        *_num(ctx, "wbinv", after, base + ".end_value", "investigate.run")))
                    + f'</div><div class="dnote">{inline(ctx, spans(t("wb_ent_change"), " ", *_num(ctx, "wbinv", after, base + ".change.value", "investigate.run", 2), " ", *name((e.get("change") or {}).get("unit") or "")))}</div></div>')
    for i, e in enumerate(after.get("observed_changes") or []):
        base = f"observed_changes.{i}"
        rows.append(f'<div class="dset obs"><div class="dsetname">{inline(ctx, name(e.get("label_ru") or e.get("data") or ""))} '
                    f'<span class="dunit">{html.escape(t("dm_observed"))}</span></div><div class="dval">'
                    + inline(ctx, spans(*_num(ctx, "wbinv", after, base + ".start_value", "investigate.run"), " → ",
                                        *_num(ctx, "wbinv", after, base + ".end_value", "investigate.run")))
                    + f'</div><div class="dnote">{inline(ctx, name(e.get("unit") or ""))}</div></div>')
    if rows:
        out.append(f'<div class="dsets">{"".join(rows)}</div>')
    out.append(p(ctx, t("dm_input_note"), cls="dsrc"))
    out.append(w.step_hash_line(ctx, docs.get("wbstep")))
    return "".join(out)


def step5(ctx: Ctx, res: dict) -> str:
    t, docs, w = ctx.t, res["docs"], _w()
    txt, r = docs.get("wbtxt") or {}, docs.get("wbclm") or {}
    out = [f'<blockquote class="dquote">{inline(ctx, name(txt.get("text") or ""))}'
           f'<footer>{html.escape(t("dm_text_input"))}</footer></blockquote>']
    vd = (r.get("verdict") or {}).get("status") if isinstance(r.get("verdict"), dict) else r.get("status")
    label = t("v_" + vd) if vd and ("v_" + vd) in w._keys() else (vd or "—")
    kind = "result" if vd in ("supported_within_limits", "refuted") else "refusal"
    rec = r.get("recomputed") or {}
    out.append(f'<div class="hero {kind} dhero">{hero_flag(ctx, kind)}'
               f'<div class="dlabel">{html.escape(t("dm_f5_status"))}</div>'
               f'<div class="dstatus">{html.escape(label)}</div>'
               + (f'<div class="dalive"><span class="dbig">{inline(ctx, _num(ctx, "wbclm", r, "recomputed.value", "claims_live.check", 2))}</span> '
                  f'{inline(ctx, name(rec.get("unit") or ""))} · {html.escape(t("dm_recomputed"))}</div>' if rec else "")
               + "</div>")
    fields = (txt.get("fields") or {}) if isinstance(txt.get("fields"), dict) else {}
    labels = {f["id"]: f[ctx.lang] for f in w._fields("claim")}
    if fields:
        cells = "".join(f'<div class="dfield"><span class="dlabel">{inline(ctx, name(labels.get(k, k)))}</span>'
                        f'<span>{inline(ctx, w.scalar(ctx, "wbtxt", txt, v, f"fields.{k}"))}</span></div>'
                        for k, v in fields.items())
        out.append(f'<h3 class="dh3">{html.escape(t("dm_parsed"))}</h3><div class="dfields">{cells}</div>')
    out.append(w.step_hash_line(ctx, docs.get("wbstep")))
    return "".join(out)


def step6(ctx: Ctx, res: dict) -> str:
    t, docs, w = ctx.t, res["docs"], _w()
    c = docs.get("wbcase") or {}
    if c.get("status") is None or res["docs"]["wbdemo"].get("case_status") == "journal_off":
        return (f'<div class="hero refusal small"><div class="status">{html.escape(t("wb_case_off"))}</div>'
                f'<p class="kind">{html.escape(t("wb_case_off_note"))}</p></div>')
    what = "case_file.build"
    steps = "".join(f'<li><span class="dix">{inline(ctx, _num(ctx, "wbcase", c, f"bundle_steps.{j}.index", what))}</span>'
                    f'<span>{inline(ctx, spans(*name(x["title"]), " · ", *name(x["hash"])))}</span></li>'
                    for j, x in enumerate(c.get("bundle_steps") or []))
    b = c.get("bundle") or {}
    count = inline(ctx, _num(ctx, "wbcase", c, "bundle.step_count", what)) if b else "—"
    out = [(f'<div class="hero result dhero">{hero_flag(ctx, "result")}'
            f'<div class="dlabel">{html.escape(t("dm_case"))}</div>'
            f'<div class="dalive"><span class="dbig">{count}</span> '
            f'{html.escape(t("wb_case_steps_in"))}</div></div>')]
    if steps:
        out.append(f'<ul class="dlist">{steps}</ul>')
    if b.get("bundle_sha256"):
        out.append(p(ctx, strong(t("wb_case_bundle_sha")), " ", *name(b["bundle_sha256"]), cls="dsrc"))
    out.append('<div class="dgo dexport">'
               f'<a class="go dnext" data-go="case-html" href="/case.html">{html.escape(t("wb_case_html"))}</a>'
               f'<a class="go dnext" data-go="case-json" href="/case.json">{html.escape(t("wb_case_json"))}</a></div>')
    out.append(p(ctx, name(b.get("disclaimer") or t("dm_disclaimer")), cls="dsrc"))
    return "".join(out)


RENDER = {1: step1, 2: step2, 3: step3, 4: step4, 5: step5, 6: step6}


def view(state, ctx: Ctx, form: dict, res: dict) -> str:
    t, step = ctx.t, form["step"]
    doc = res["docs"]["wbdemo"]
    eyebrow = inline(ctx, spans(t("dm_title"), " · ", t("dm_step"), " ",
                                *_num(ctx, "wbdemo", doc, "step", "demo_mode"), " ", t("dm_of"), " ",
                                *_num(ctx, "wbdemo", doc, "steps", "demo_mode")))
    body = RENDER[step](ctx, res)
    return (f'<div class="demo" data-step="{step}">{nav(ctx, form)}'
            f'<header class="dlead"><p class="eyebrow">{eyebrow}</p><h2 class="dq">{html.escape(t(f"dm_q{step}"))}</h2>'
            f'</header><div class="dbody">{body}</div>{next_link(ctx, form)}'
            f'<p class="dfoot">{html.escape(t("dm_live"))}</p></div>')
