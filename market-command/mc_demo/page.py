"""Страница рабочего места: оболочка, стили и сценарий — всё внутри одного документа, без внешних адресов.

Страница собирается на сервере целиком для состояния из адресной строки (экран, язык, выбор варианта), поэтому
любое состояние открывается ссылкой. Сценарий в браузере только подменяет фрагмент экрана при смене выбора,
показывает блок «откуда» и переключает тему; чисел он не создаёт.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import re
from pathlib import Path
from urllib.parse import urlencode

from .cases import Rejected
from .i18n import LANGS, tr
from .views import SCREENS, State, parse, render

THEMES = ("auto", "light", "dark")   # accepted in addresses; the design has one light theme

# Design: the owner's accepted interface snapshot (lab/ref/design_snapshot, version 1796131629-29db). Its style sheet
# and page script are kept as files next to the fonts; fonts are served by this server only (font-src 'self').
STATIC = Path(__file__).resolve().parent / "static"
APP_CSS = (STATIC / "app.css").read_text(encoding="utf-8")
SABAB_CSS = (STATIC / "sabab.css").read_text(encoding="utf-8")   # SABAB style over the design snapshot (owner, 03.12)
FONTS = tuple(re.findall(r"url\(/static/fonts/([a-z0-9-]+)\.woff2\)", APP_CSS + SABAB_CSS))   # one per @font-face
DISPLAY = '"Onest",system-ui,sans-serif'
SANS = '"Onest","Noto Sans","DejaVu Sans",system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif'
EASE = "cubic-bezier(.23,1,.32,1)"        # strong ease-out: entry and response

# Demo mode for the jury (w.fn=demo) is not part of the snapshot; its rules keep the earlier token names, mapped
# here onto the design tokens inside .demo only.
DEMO_TOKENS = (".demo{--panel:var(--surface);--line:var(--border3);--ink:var(--text);--ink2:var(--text2);"
               "--lapis:var(--primary);--turq:var(--primary);--turq-ink:var(--primary-text);--saff:var(--warning);"
               "--on-hero:var(--text);--on-hero2:var(--text2)}")   # result tiles are light in the design

DEMO_CSS = """
.demo{max-width:none;margin:0 auto;padding:var(--s5) 0 2rem}
.dsteps{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:.4rem;margin:0 0 1.6rem}
.dsteps a{display:flex;align-items:center;gap:.55rem;padding:.75rem .9rem;border-radius:3px;text-decoration:none;
 background:var(--panel);color:var(--ink2);border:2px solid var(--line);font-weight:700;font-size:clamp(.85rem,1.05vw,1.15rem);
 line-height:1.15;min-height:3.2rem}
.dsteps a .dn{flex:none;width:.8rem;height:.8rem;border-radius:50%;border:3px solid var(--turq);background:transparent}
.dsteps a.done{border-color:var(--turq);color:var(--ink)}
.dsteps a.done .dn{background:var(--turq)}
.dsteps a.on{background:var(--lapis);border-color:var(--lapis);color:#ffffff}
.dsteps a.on .dn{border-color:#ffffff;background:#f0b243}
.dsteps a:focus-visible{outline:3px solid var(--focus);outline-offset:2px}
.dlead .eyebrow{margin:0 0 .3rem;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:var(--turq-ink);
 font-size:clamp(.85rem,1vw,1.1rem)}
.dlead .dq{font-family:""" + DISPLAY + """;font-weight:800;font-size:clamp(1.6rem,2.4vw,2.7rem);line-height:1.08;
 letter-spacing:-.025em;margin:0 0 1.4rem;max-width:30em;text-wrap:balance}
.dbody{display:grid;gap:1.25rem}
.hero.dhero{margin:0;padding:1.6rem 10rem 1.6rem 2rem}
.hero.dhero .dlabel{font-weight:800;letter-spacing:.08em;text-transform:uppercase;font-size:clamp(.8rem,.95vw,1.05rem);
 color:var(--on-hero2)}
.hero.dhero .dstatus{font-family:""" + DISPLAY + """;font-weight:800;font-size:clamp(1.9rem,3.2vw,3.6rem);line-height:1.04;
 letter-spacing:-.03em;margin:.25rem 0 .5rem;text-wrap:balance}
.hero.dhero .dnotice{margin:.4rem 0 0;font-size:clamp(1rem,1.25vw,1.35rem);max-width:60rem;color:var(--on-hero)}
.hero.dhero .dalive{font-size:clamp(1.1rem,1.5vw,1.6rem);font-weight:700}
.hero.dhero .dbig button.num,.hero.dhero .dbig{font-family:""" + DISPLAY + """;font-size:clamp(2.6rem,4.6vw,5rem);
 font-weight:800;color:inherit;line-height:1}
.dtiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1rem}
.dtile{background:var(--panel);border:2px solid var(--line);border-top:6px solid var(--lapis);border-radius:3px;
 padding:1rem 1.2rem 1.1rem;min-width:0}
.dtile.key{border-top-color:var(--saff)}
.dtile .dlabel{font-weight:800;text-transform:uppercase;letter-spacing:.06em;color:var(--ink2);
 font-size:clamp(.78rem,.9vw,1rem);line-height:1.25}
.dtile .dval{font-family:""" + SANS + """;font-weight:800;font-size:clamp(2rem,3.4vw,3.8rem);line-height:1.05;
 font-variant-numeric:tabular-nums;margin:.35rem 0 .15rem;overflow-wrap:anywhere}
.dtile .dval button.num{font:inherit;color:var(--ink)}
.dtile .dnote{color:var(--ink2);font-size:clamp(.85rem,1vw,1.05rem)}
.dchart{margin:0;padding:1rem 1.2rem .6rem}
.dchart svg.chart{width:100%;height:auto;max-height:52vh}
.dchart .ln{stroke-width:3.5}
.dchart .lg{font-size:1.05rem}
.dhead .dtitle{font-family:""" + DISPLAY + """;font-weight:800;font-size:clamp(2rem,3.4vw,3.8rem);line-height:1.04;
 letter-spacing:-.03em;margin:.5rem 0 .3rem;text-wrap:balance}
.dhead .dbadge{display:inline-block;font-size:1rem;padding:.35rem .8rem}
.dtile .dval.dates{font-size:clamp(1.3rem,2vw,2.2rem)}
.hero.dhero .dnotice.small{font-size:clamp(.95rem,1.05vw,1.15rem);opacity:.95}
details.dmore{font-size:clamp(.85rem,.95vw,1.05rem);color:var(--ink2)}
details.dmore summary{cursor:pointer;font-weight:700;color:var(--turq-ink)}
.dsub{font-size:clamp(1rem,1.25vw,1.35rem);color:var(--ink2);margin:0}
.dsrc{font-size:clamp(.85rem,.95vw,1.05rem);color:var(--ink2);margin:0;max-width:90rem}
.dsrc code{font-size:.95em}
.dh3{font-family:""" + DISPLAY + """;font-weight:700;font-size:clamp(1.2rem,1.7vw,1.9rem);margin:.3rem 0 0}
.dsets{display:grid;grid-template-columns:repeat(auto-fit,minmax(16rem,1fr));gap:1rem}
.dset{background:var(--panel);border:2px solid var(--line);border-left:8px solid var(--turq);border-radius:3px;
 padding:1rem 1.2rem}
.dset.obs{border-left-color:var(--lapis)}
.dset .dsetname{font-weight:800;font-size:clamp(1rem,1.2vw,1.3rem)}
.dset .dval{font-weight:800;font-size:clamp(1.6rem,2.6vw,2.9rem);font-variant-numeric:tabular-nums;line-height:1.1;
 margin:.3rem 0}
.dset .dval button.num{font:inherit;color:var(--ink)}
.dset .dunit{font-weight:600;color:var(--ink2);font-size:.75em}
.dset .dnote{color:var(--ink2)}
.dpair{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,1fr);gap:1rem;align-items:stretch}
.dpair .hero.dhero{padding-right:8.5rem}
.dpair .hero.dhero .dstatus{font-size:clamp(1.6rem,2.6vw,3rem)}
.darrow{align-self:center;font-family:""" + DISPLAY + """;font-size:3rem;color:var(--turq-ink);font-weight:800}
.dquote{margin:0;padding:1.2rem 1.6rem;background:var(--panel);border-left:10px solid var(--turq);border-radius:3px;
 font-size:clamp(1.3rem,2vw,2.2rem);font-weight:600;line-height:1.3}
.dquote footer{margin-top:.6rem;font-size:clamp(.85rem,1vw,1.05rem);font-weight:500;color:var(--ink2)}
.dfields{display:grid;grid-template-columns:repeat(auto-fit,minmax(13rem,1fr));gap:.6rem}
.dfield{display:flex;flex-direction:column;gap:.15rem;background:var(--panel);border:2px solid var(--line);
 border-radius:3px;padding:.6rem .8rem;font-size:clamp(1rem,1.2vw,1.3rem);font-weight:700}
.dfield .dlabel{font-weight:700;font-size:.75em;color:var(--ink2);text-transform:uppercase;letter-spacing:.05em}
.dlist{margin:0;padding:0;list-style:none;font-size:clamp(1rem,1.25vw,1.35rem);display:grid;gap:.45rem}
.dlist li{display:flex;gap:.8rem;align-items:baseline;overflow-wrap:anywhere}
.dlist .dix{flex:none;min-width:2rem;font-weight:800;color:var(--turq-ink)}
.dbadgeline{margin:0}
.dgo{display:flex;flex-wrap:wrap;gap:1rem;margin:1.8rem 0 .6rem}
.dgo>:first-child{margin-left:auto}
.dgo a.go{display:inline-flex;align-items:center;gap:.6rem;padding:1rem 1.6rem;border-radius:3px;font-weight:800;
 font-size:clamp(1.05rem,1.35vw,1.5rem);text-decoration:none;min-height:3.6rem}
.dgo a.dnext{background:var(--lapis);color:#ffffff;border:3px solid var(--lapis)}
.dgo a.dprev{background:transparent;color:var(--ink);border:3px solid var(--line)}
.dgo.dexport{margin-top:.4rem}
.dgo.dexport>:first-child{margin-left:0}
.dfoot{color:var(--ink2);font-size:clamp(.85rem,.95vw,1.05rem);text-align:right;margin:0}
/* демонстрация до 1600px: панель «Откуда число» не занимает колонку, пока пуста; число раскрывает её как обычно */
@media (max-width:1600px){.shell.with-origin.is-demo,.shell.with-origin:has(.demo){grid-template-columns:minmax(0,1fr)}
 .shell.with-origin.is-demo.open,.shell.with-origin.open:has(.demo){grid-template-columns:minmax(0,1fr) 20rem}
 .shell.is-demo #origin.empty,.shell:has(.demo) #origin.empty{display:none}}
@media (max-width:1100px){.dtiles{grid-template-columns:repeat(2,minmax(0,1fr))}
 .dsteps{grid-template-columns:repeat(3,minmax(0,1fr))}.dpair{grid-template-columns:minmax(0,1fr)}.darrow{display:none}}
@media (prefers-reduced-motion:no-preference){.demo .dbody>*{animation:mc-rise .3s """ + EASE + """ both}
 .demo .dbody>:nth-child(2){animation-delay:60ms}.demo .dbody>:nth-child(3){animation-delay:110ms}
 .demo .dbody>:nth-child(n+4){animation-delay:150ms}
 .dgo a.go{transition:transform .14s """ + EASE + """,background-color .14s ease}
 .dgo a.go:active{transform:scale(.97)}}
@media (forced-colors:active){.dsteps a.on{outline:3px solid Highlight}.dtile,.dset{border:2px solid CanvasText}}
"""
# Projector width 1024x768: the design keeps the parameter panel beside the result down to 980px, which leaves
# the result too narrow next to the side menu (horizontal scroll); below 1180px the panel goes above the result.
LAYOUT_CSS = ("@media (max-width:1180px){.inv{grid-template-columns:minmax(0,1fr)}}"
              # a long pick list scrolls down; with wrapping its rest went into a hidden column on the right
              ".picks.col{flex-wrap:nowrap}"
              # nested record trees: one column, so a value is never squeezed into a sliver (no page scroll)
              "dl.kv.tree dl.kv.tree{grid-template-columns:minmax(0,1fr);gap:0}")
CSS = APP_CSS + SABAB_CSS + LAYOUT_CSS + DEMO_TOKENS + DEMO_CSS

SCRIPT = (STATIC / "app.js").read_text(encoding="utf-8")


def _hash(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def csp() -> str:
    """Политика содержимого: только собственные встроенные стили и сценарий, запросы и шрифты — только с этого сервера."""
    return ("default-src 'none'; "
            f"style-src '{_hash(CSS)}'; script-src '{_hash(SCRIPT)}'; "
            "connect-src 'self'; img-src 'none'; font-src 'self'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")


# Side menu of the design (snapshot README): section, collapsed by default, items (key, screen, workbench function).
# 'Check documents' (EV) sits between 'Check a claim' and 'Case file' (Director, 02.12).
MENU = (
    ("menu_work", False, (("home", "home", None), ("inv", "workbench", "inv"), ("claim", "workbench", "claim"),
                          ("ev", "workbench", "ev"), ("case", "workbench", "case"))),
    ("menu_market", False, (("monitor", "monitor", None), ("signals", "signals", None), ("econ", "workbench", "econ"))),
    ("menu_expert", True, (("screen", "workbench", "screen"), ("overview", "workbench", "overview"),
                           ("catalog", "workbench", "catalog"), ("investigation", "investigation", None),
                           ("proof", "proof", None), ("blindspot", "blindspot", None), ("det", "workbench", "det"),
                           ("journal", "journal", None), ("limits", "limits", None),
                           ("status", "workbench", "status"))),
)
WORKBENCH_DEFAULT = "inv"   # workbench without w.fn opens the price-change investigation (workbench.FNS[0])
LOGO = ('<svg class="logo" viewBox="0 0 28 28" aria-hidden="true" focusable="false"><rect x="7" y="15" width="3" '
        'height="6" rx="1"/><rect x="12.5" y="11" width="3" height="10" rx="1"/><rect class="k" x="18" y="7" '
        'width="3" height="14" rx="1"/></svg>')
HINT_ICON = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M9 4v7"/>'
             '<path d="M5.5 7.5L9 11l3.5-3.5"/><rect x="5" y="14" width="14" height="6" rx="1.5"/></svg>')
ICONS = json.loads((STATIC / "menu_icons.json").read_text(encoding="utf-8"))


def menu_item(screen: str, query: dict[str, str]) -> str | None:
    """The menu key of the current page, or None when the page is not in the menu (demo mode, AI input)."""
    fn = query.get("w.fn") or WORKBENCH_DEFAULT
    for _, _, items in MENU:
        for key, s, f in items:
            if s == screen and (f is None or f == fn):
                return key
    return None


def side_menu(t, lang: str, current: str | None, params: dict[str, str]) -> tuple[str, str, str]:
    """Side menu HTML, the current section label and the current page title (both for crumbs and the title)."""
    out, section, title = [], "", ""
    for skey, folded, items in MENU:
        links = []
        for key, screen, fn in items:
            q = {"screen": screen, "lang": lang}
            if fn is not None:
                q["w.fn"] = fn
            elif screen != "home":
                q.update(params)            # selection of the analysis screens carries over, as the tabs did
            mark = ""
            if key == current:
                mark, section, title = ' aria-current="page"', t(skey), t("menu_" + key)
            links.append(f'<a class="mi" href="/?{html.escape(urlencode(q))}"{mark}>{ICONS[key]}'
                         f'<span>{html.escape(t("menu_" + key))}</span></a>')
        if folded:
            opened = " open" if any(k == current for k, _, _ in items) else ""
            out.append(f'<details class="mx"{opened}><summary class="mh"><span class="pm" aria-hidden="true"></span>'
                       f'{html.escape(t(skey))}</summary>{"".join(links)}</details>')
        else:
            out.append(f'<p class="mh">{html.escape(t(skey))}</p>{"".join(links)}')
    return f'<nav class="menu" aria-label="{html.escape(t("menu_label"))}">{"".join(out)}</nav>', section, title


def page(state: State, query: dict[str, str]) -> tuple[str, str]:
    """Full page for the state in the address. Returns (HTML, content security policy header)."""
    q = dict(query)
    screen = q.pop("screen", SCREENS[0])
    theme = q.pop("theme", THEMES[0])
    if screen not in SCREENS:
        raise Rejected("screen: значение вне объявленного списка")
    if theme not in THEMES:
        raise Rejected("theme: значение вне объявленного списка")
    lang, case, selection, other = parse(state, q)
    t = tr(lang)
    fragment = render(state, screen, q)

    # only values that differ from the defaults go into addresses: they stay short
    base = case.selection({})
    params = {k: v for k, v in selection.items() if v != base[k]}
    if case.id != state.default_case:
        params["case"] = case.id
    params.update(other)
    carried = {k: v for k, v in params.items() if not k.startswith("w.")}

    def href(**extra) -> str:
        return "/?" + html.escape(urlencode({"screen": screen, "lang": lang, "theme": theme, **params, **extra}))

    current = menu_item(screen, query)
    menu, section, title = side_menu(t, lang, current, carried)
    if not title:   # pages outside the menu keep their own names
        title = t("wb_fn_" + query["w.fn"]) if screen == "workbench" and query.get("w.fn") else t("nav_" + screen)
        section = t("menu_work")
    langs = "".join(
        f'<a data-lang="{x}" href="{href(lang=x)}" aria-current="{"true" if x == lang else "false"}">{x.upper()}</a>'
        for x in LANGS)
    state_json = _json({"screen": screen, "lang": lang, "params": params, "failed": t("pipeline_failed"),
                        "loading": t("loading")})
    attr = f' data-theme="{theme}"' if theme != "auto" else ""
    ok = state.selfcheck["result"] == "PASS"
    status = html.escape(urlencode({"screen": "workbench", "lang": lang, "w.fn": "status"}))
    health = (f'<a class="health{"" if ok else " bad"}" href="/?{status}"><span class="led" aria-hidden="true"></span>'
              f'<span class="ht">{html.escape(t("wb_self_pass" if ok else "wb_self_fail"))}</span></a>')
    crumbs = (f'<nav class="crumbs" aria-label="{html.escape(t("menu_label"))}"><span>{html.escape(section)}</span>'
              f'<span class="sep" aria-hidden="true">/</span><b>{html.escape(title)}</b></nav>')
    ids = html.escape(t("ids_label"))
    ids_button = (f'<button type="button" id="ids" class="toggle" aria-pressed="false" aria-label="{ids}">'
                  f'<span class="knob" aria-hidden="true"><i></i></span><span class="lab">{ids}</span></button>')
    home = html.escape(urlencode({"screen": "home", "lang": lang}))
    full_title = f"{title} · SABAB"
    doc = f"""<!DOCTYPE html>
<html lang="{lang}"{attr}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#ffffff">
<meta name="color-scheme" content="light">
<title>{html.escape(full_title)}</title>
<style>{CSS}</style>
</head>
<body>
<a class="skip" href="#view">{html.escape(t("skip"))}</a>
<header class="top">
<a class="brand" href="/?{home}" translate="no">{LOGO}<span class="mark">SABAB</span></a>
{crumbs}
<div class="tools">{health}
<span class="langs" aria-label="{html.escape(t("lang_label"))}">{langs}</span>
{ids_button}
</div>
</header>
<div class="loadbar" aria-hidden="true"><i></i></div>
<div class="app">
<aside class="side">
{menu}
</aside>
<div class="main">
<h1 class="sr">{html.escape(full_title)}</h1>
<main id="view" tabindex="-1">{fragment}</main>
<footer class="foot"><p>{html.escape(t("prep_note"))} {html.escape(t("record_lang_note"))}</p>
<p class="hint">{HINT_ICON}{html.escape(t("num_hint"))}</p></footer>
</div>
</div>
<aside id="origin" class="panel empty" aria-live="polite">
<button type="button" class="close">{html.escape(t("close"))}</button>
<h2>{html.escape(t("origin_title"))}</h2>
<p class="note hint">{html.escape(t("origin_hint"))}</p>
<div id="origin-body"></div>
</aside>
<script type="application/json" id="state">{state_json}</script>
<script>{SCRIPT}</script>
</body>
</html>
"""
    return doc, csp()


def _json(value) -> str:
    """JSON для вставки в документ: знак «<» экранируется, чтобы текст не мог закрыть элемент script."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")
