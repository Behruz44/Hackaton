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
from urllib.parse import urlencode

from . import girih
from .cases import Rejected
from .i18n import LANGS, tr
from .views import SCREENS, State, parse, render

THEMES = ("auto", "light", "dark")
# Цвета рядов графика: категориальная палитра в тонах изразцовой глазури (кобальт, абрикос, бирюза, охра, гранат,
# малахит, марганцевый фиолетовый, киноварь), отдельные ступени для светлой и тёмной поверхности. Порядок слотов —
# часть проверки различимости при дальтонизме. validate_palette.js (навык dataviz) на поверхностях этой страницы
# #fffdf8 и #12223f — все проверки PASS, контраст каждого цвета с поверхностью ≥ 3:1 (evidence/w6/style_wave5.md).
SERIES_LIGHT = ("#2f6bd8", "#e06a2b", "#0e9c97", "#b88204", "#d2477e", "#1f7a33", "#6f4fd6", "#d23c3c")
SERIES_DARK = ("#4f95f2", "#ec7a3c", "#1fb5ae", "#c48c10", "#e8679c", "#3fae4f", "#9b85f2", "#ef6a66")

# Токены по ролям (общий бриф stage/wave4/BRAND.md, та же семья цветов, что в презентации). Смыслы цвета:
# lapis — определённый результат и бренд; turq — бирюза изразца: интерактив, ссылка на источник числа, выбор, фокус;
# saff — шафран: отказ «нужны данные», синтетика, оговорки; terra — терракота: тревога и сбой проверки.
# Реальные данные — сплошная плашка цвета чернил (как в колоде), а не «зелёный успех».
# night — шапка с гирихом: одна и та же в обеих темах, это фирменный момент страницы.
LIGHT = """--bg:#f6f1e7;--panel:#fffdf8;--panel2:#f1ebdf;--ink:#13203a;--ink2:#4a5263;--ink3:#5a6273;--line:#d9d1c1;
--line2:#e8e1d3;--ctl:#7c8292;--rule:#13203a;
--lapis:#1e4fa3;--lapis-ink:#1e4fa3;--lapis-bg:#e6edf9;--lapis-line:#7f9fd6;
--turq:#0e7c7b;--turq-ink:#0b7271;--turq-bg:#dcefec;--on-turq:#fffdf8;--focus:#0b7271;
--saff:#f0b243;--saff-ink:#8a5508;--saff-bg:#fbebc8;--saff-line:#b57a12;--hatch:#f3d38c;
--terra:#b23a22;--terra-ink:#b23a22;--terra-bg:#f8e1da;--terra-line:#d98a78;
--ex:#4a5263;--ex-bg:#f1ebdf;--real:#13203a;--on-real:#f6f1e7;--band:#13203a;--on-band:#f6f1e7;--on-band2:#c3cbdb;
--night:#0b1730;--night2:#0b1730;--shell-ink:#eef1f7;--shell-ink2:#b9c2d4;--shell-line:#6a7fa6;--shell-hover:#1a2d52;"""
DARK = """--bg:#0b1730;--panel:#12223f;--panel2:#0e1c36;--ink:#eef1f7;--ink2:#aeb8cc;--ink3:#9aa6bd;--line:#2a3b5c;
--line2:#1f3050;--ctl:#6e7f9f;--rule:#aeb8cc;
--lapis:#4c7fd9;--lapis-ink:#8fb0ec;--lapis-bg:#16305a;--lapis-line:#4c7fd9;
--turq:#2fb7b5;--turq-ink:#2fb7b5;--turq-bg:#0f3a45;--on-turq:#0b1730;--focus:#2fb7b5;
--saff:#f0b243;--saff-ink:#f0b243;--saff-bg:#33270e;--saff-line:#a77a26;--hatch:#4e3a12;
--terra:#e26a4f;--terra-ink:#ee8468;--terra-bg:#3a1a1a;--terra-line:#b0503c;
--ex:#aeb8cc;--ex-bg:#0e1c36;--real:#eef1f7;--on-real:#0b1730;--band:#1b3157;--on-band:#eef1f7;--on-band2:#b9c4d8;
--night:#060f22;--night2:#060f22;--shell-ink:#eef1f7;--shell-ink2:#aeb8cc;--shell-line:#6a7fa6;--shell-hover:#13254a;"""

# Шрифты страницы (SIL OFL 1.1, файлы лицензий рядом, mc_demo/static/fonts/OFL-*.txt): Unbounded — заголовки и слово-
# логотип, Onest — текст, интерфейс и числа, JetBrains Mono — коды и хеши, Noto Sans — только знаки ⁺ ⁻ (их нет в
# Onest; подпись CPT⁺/CPT⁻ на экране сигналов). Подмножества из полных файлов репозиториев Google Fonts и JetBrains;
# отдаются этим же сервером (mc_demo.serve.font_file), внешних адресов нет.
FONTS = (("Unbounded", "normal", "500 800", "unbounded", ""),
         ("Onest", "normal", "400 800", "onest", ""),
         ("JetBrains Mono", "normal", "400", "jetbrains-mono-400", ""),
         ("Noto Sans", "normal", "400 700", "noto-sans-sup", "U+207A-207B"))
FONT_FACES = "".join(
    f'@font-face{{font-family:"{family}";font-style:{style};font-weight:{weight};font-display:swap;'
    f'src:url(/static/fonts/{name}.woff2) format("woff2")' + (f";unicode-range:{rng}" if rng else "") + "}"
    for family, style, weight, name, rng in FONTS)
DISPLAY = '"Unbounded","Onest",system-ui,sans-serif'
SANS = ('"Onest","Noto Sans","JetBrains Mono",system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif')
MONO = '"JetBrains Mono",ui-monospace,"SF Mono","Cascadia Mono",Consolas,"Liberation Mono",monospace'
EASE = "cubic-bezier(.23,1,.32,1)"        # сильный ease-out: появление и отклик (emil-design-eng)
EASE_IO = "cubic-bezier(.77,0,.175,1)"    # движение по экрану: ход линии графика


def _series(colors) -> str:
    return "".join(f"--s{i}:{c};" for i, c in enumerate(colors))


# Значения в стилях ниже — только из токенов выше; цвета узора гириха для шапки и для блоков итога заданы прямо:
# шапка в обеих темах одна, а блок итога — это плитка своего цвета (лазурит, шафран, терракота) в обеих темах.
CSS = (
    FONT_FACES
    + ":root{" + LIGHT + _series(SERIES_LIGHT) + "color-scheme:light}"
    "@media (prefers-color-scheme:dark){:root:not([data-theme=light]){" + DARK + _series(SERIES_DARK) + "color-scheme:dark}}"
    ":root[data-theme=dark]{" + DARK + _series(SERIES_DARK) + "color-scheme:dark}"
    + "".join(f".ln.s{i}{{stroke:var(--s{i})}}.dot.s{i}{{fill:var(--s{i})}}.sw.s{i}{{background:var(--s{i})}}"
              for i in range(len(SERIES_LIGHT)))
    + """
*{box-sizing:border-box}
html{font-size:16px;-webkit-text-size-adjust:100%;text-size-adjust:100%;scroll-padding-top:4rem;
 -webkit-tap-highlight-color:rgb(14 124 123 / .18)}
@media (min-width:1700px){html{font-size:18px}}
body{margin:0;background:var(--bg);color:var(--ink);line-height:1.5;font-family:""" + SANS + """;
 font-kerning:normal;text-rendering:optimizeLegibility}
::selection{background:var(--turq-bg);color:var(--ink)}
code,.src{font-family:""" + MONO + """;font-size:.84em;font-synthesis:none;font-variant-ligatures:none}
code{overflow-wrap:anywhere;color:inherit}
code.lit{font-family:inherit;font-size:inherit;font-variant-ligatures:normal}
td,th,time,.dt,.tick,.secnum,.legend,dl.kv dd,button.num{font-variant-numeric:tabular-nums lining-nums}
a{color:var(--turq-ink);text-underline-offset:.2em;text-decoration-thickness:1px}
:focus-visible{outline:2px solid var(--focus);outline-offset:2px}
.skip{position:absolute;left:1rem;top:-10rem;z-index:10;padding:.5rem .9rem;background:var(--panel);
 color:var(--turq-ink);
 font-weight:600;border:2px solid var(--focus);border-radius:3px}
.skip:focus{top:.5rem}
#view:focus{outline:none}
a,button,select,summary,.pt,text.num{touch-action:manipulation}
.sr{position:absolute;width:1px;height:1px;margin:-1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}

/* ---- шапка: ночь-лазурит, слово-логотип и полоса гириха ---- */
header.bar{display:flex;align-items:center;gap:.75rem 1.5rem;background:var(--night);color:var(--shell-ink);
 padding:0 1.25rem 0 1.5rem;min-height:4.25rem}
header.bar :focus-visible,nav.tabs :focus-visible{outline-color:#2fb7b5}
.brand{flex:none;display:flex;align-items:baseline;gap:.85rem;white-space:nowrap;padding:.9rem 0}
.brand .mark{font-family:""" + DISPLAY + """;font-weight:800;font-size:1.15rem;line-height:1;letter-spacing:-.01em}
.brand .sub{margin:0;font-weight:400;font-size:.86rem;color:var(--shell-ink2)}
.girih{display:block}
.girih .a,.girih .b{stroke-linejoin:round}
.g-head{flex:1 1 auto;align-self:stretch;min-width:4rem;height:auto;
 -webkit-mask-image:linear-gradient(90deg,transparent,#000 30%,#000 82%,transparent);
 mask-image:linear-gradient(90deg,transparent,#000 30%,#000 82%,transparent)}
.g-head .a{fill:#1e4fa3;stroke:#0b1730;stroke-width:1.6}
.g-head .b{fill:#2fb7b5;stroke:#0b1730;stroke-width:1.6}
.g-head .r{fill:#f0b243}
.tools{flex:none;display:flex;align-items:center;flex-wrap:wrap;gap:.5rem}
.langs{display:inline-flex}
.tools a,.tools button{font:inherit;font-size:.84rem;font-weight:600;line-height:1.4;color:var(--shell-ink);
 background:transparent;border:1px solid var(--shell-line);padding:.3rem .7rem;text-decoration:none;cursor:pointer;
 border-radius:3px}
.langs a{border-radius:0}
.langs a:first-child{border-radius:3px 0 0 3px}
.langs a:last-child{border-radius:0 3px 3px 0}
.langs a + a{margin-left:-1px}
.tools a[aria-current=true],.tools button[aria-pressed=true]{background:var(--shell-ink);color:#0b1730;
 border-color:var(--shell-ink)}
/* вкладки: выбранная — «язычок» цвета страницы, продолжающий содержимое */
nav.tabs{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:.15rem;background:var(--night2);
 padding:.35rem 1rem 0;box-shadow:0 1px 0 var(--night2)}
nav.tabs a{padding:.62rem .95rem .7rem;color:var(--shell-ink2);font-weight:600;font-size:.93rem;text-decoration:none;
 white-space:nowrap;border-radius:4px 4px 0 0}
nav.tabs a[aria-current=page]{background:var(--bg);color:var(--ink);box-shadow:inset 0 3px 0 var(--turq)}
nav.tabs a:focus-visible{outline-offset:-3px}
nav.tabs a[aria-current=page]:focus-visible{outline-color:var(--focus)}

/* ---- раскладка ---- */
.shell{display:grid;grid-template-columns:minmax(0,1fr);gap:1.5rem;padding:1.5rem 1.5rem 1rem;align-items:start}
.shell.with-origin{grid-template-columns:minmax(0,1fr) 22rem}
#view[aria-busy=true]{opacity:.55;cursor:progress}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:3px;padding:1.25rem 1.5rem 1.4rem;
 margin:0 0 1.5rem;position:relative}
.panel:has(>.secnum){border-top:3px solid var(--rule)}
h2{font-family:""" + DISPLAY + """;font-size:1.12rem;font-weight:600;line-height:1.3;letter-spacing:-.01em;
 margin:0 0 1rem;display:inline;text-wrap:balance}
.panel>h2:first-child,.panel>.secnum + h2{display:inline-block}
.panel>h2{margin-bottom:1rem}
h2 .badge{margin-left:.6rem;vertical-align:.2em;font-family:""" + SANS + """}
h2.group{display:block;font-size:1.45rem;font-weight:700;letter-spacing:-.02em;margin:.25rem 0 1rem}
h3{font-size:1rem;font-weight:700;line-height:1.35;margin:1.5rem 0 .5rem;color:var(--ink);text-wrap:balance}
p{margin:.45rem 0}
p,li,dd{text-wrap:pretty}
.secnum{display:inline-block;margin:0 .85rem .25rem 0;font-family:""" + DISPLAY + """;font-weight:800;font-size:2.2rem;
 line-height:1;letter-spacing:-.04em;color:var(--lapis-ink);vertical-align:-.28em}
.note{color:var(--ink2);font-size:.92rem}
.sub{margin:1.25rem 0 .4rem;font-weight:700;font-size:.96rem}
.big{font-size:1.06rem}
ul.big li{margin:.55rem 0}

/* ---- плашки происхождения: форма различается, не только цвет ---- */
.badge{display:inline-block;padding:.12rem .5rem;font-size:.7rem;font-weight:700;letter-spacing:.07em;line-height:1.5;
 white-space:nowrap;border-radius:2px;vertical-align:.12em;color:var(--ink);border:1px solid var(--saff-line);
 background:repeating-linear-gradient(135deg,var(--saff-bg) 0 5px,var(--hatch) 5px 8px)}
.badge.real{color:var(--on-real);background:var(--real);border-color:var(--real)}
.plaque{font-size:1rem;width:fit-content;max-width:100%}
.plaque .badge{font-size:.76rem;padding:.15rem .6rem}
.plaque.ex .badge{color:var(--ex);background:var(--ex-bg);border:1px dashed var(--ex)}
.origin-note{border:1px solid var(--line);background:var(--panel);border-radius:3px;padding:.65rem 1rem;
 margin:0 0 1.25rem;font-weight:500}
.origin-note.plaque:has(strong){font-weight:400}
.origin-note.syn,.origin-note.warn{background:var(--saff-bg);border-color:var(--saff-line)}
/* оговорки «Сигнал для исследования…», «просмотрены до объявления процедуры» — сплошной шафран, как в колоде */
.origin-note.warn.big{background:var(--saff);border-color:var(--saff);color:#13203a;font-size:1.06rem}
.origin-note.warn.big strong{font-weight:700}
/* полоса происхождения мониторинга — тёмная лента; плашка «реальные данные» у экрана — фишка без коробки */
.origin-note.real:not(.plaque){background:var(--band);border-color:var(--band);color:var(--on-band)}
.origin-note.real:not(.plaque) .badge.real{background:var(--on-band);color:var(--band);border-color:var(--on-band)}
.origin-note.real:not(.plaque) .files,.origin-note.real:not(.plaque) code{color:var(--on-band2)}
.origin-note.plaque.real{background:none;border:0;padding:.2rem 0}
.origin-note.ex{background:var(--ex-bg);border:1px dashed var(--ctl)}
.origin-note.big{font-size:1.05rem}
.origin-note .badge{margin-right:.5rem}
.origin-note .files{display:block;font-weight:400;color:var(--ink3);font-size:.8rem;margin-top:.3rem;line-height:1.55}
p.files{color:var(--ink3);font-size:.8rem}
/* «не является официальным ИПЦ» у графика и таблиц */
.cap{caption-side:top;text-align:left;font-weight:700;font-size:.88rem;color:#13203a;background:var(--saff);
 border-radius:2px;padding:.4rem .75rem}
caption.cap{margin-bottom:.4rem}
figcaption.cap{margin-top:.6rem}
.realnotes{padding-top:0;overflow:hidden}
.realnotes>p.big:first-child{margin:0 -1.5rem 1rem;padding:.85rem 1.5rem;background:var(--band);color:var(--on-band);
 font-size:1.1rem;line-height:1.45}
.realnotes>p.big:first-child .badge.real{background:var(--on-band);color:var(--band);border-color:var(--on-band)}
/* итог реального разбора: определённого вывода на реальных данных нет — сплошная полоса отказа */
.reallimits>p.big:first-of-type{margin:.25rem 0 .75rem;padding:.9rem 1.1rem;font-size:1.18rem;line-height:1.35;
 font-weight:600;color:#13203a;background:var(--saff);border-radius:3px;text-wrap:pretty}
.reallimits>p.big:first-of-type strong{font-weight:700}

/* ---- числа: каждое ведёт к источнику ---- */
button.num{font:inherit;color:inherit;background:none;border:0;margin:0 -.1em;padding:0 .1em;border-radius:2px;
 cursor:pointer;font-weight:inherit;text-decoration:underline dotted var(--turq);text-decoration-thickness:1.5px;
 text-underline-offset:.24em}
button.num.on{background:var(--turq-bg);box-shadow:inset 0 0 0 1.5px var(--turq);text-decoration:none}
text.num{cursor:pointer;text-decoration:underline dotted;text-underline-offset:3px}
text.num.on{fill:var(--turq-ink)}
.src{display:none;color:var(--ink3);font-size:.7rem;margin-left:.25rem;padding:0 .3rem;border-radius:2px;
 background:var(--panel2)}
body.ids .src{display:inline-block}
.mask{color:var(--ink3);font-style:italic}
.lbl{font-weight:600}

/* ---- таблицы ---- */
.tw{overflow-x:auto;margin:.6rem 0}
table{border-collapse:collapse;width:100%;font-size:.92rem}
table.narrow{width:auto;min-width:22rem}
th,td{padding:.5rem .7rem;border-bottom:1px solid var(--line2);text-align:left;vertical-align:top}
th{font-size:.78rem;font-weight:700;color:var(--ink2);border-bottom:2px solid var(--rule);white-space:nowrap;
 vertical-align:bottom}
th.r,td.r{text-align:right;white-space:nowrap}
table.data td{white-space:nowrap}
table.data td:last-child{white-space:normal}
table.data.case td{white-space:normal}
table.data.case td:nth-child(3),table.data.case td:nth-child(6),table.data.case td:last-child{white-space:nowrap}
table.data.case td:nth-child(5){word-break:break-all;min-width:8rem;max-width:12rem;font-size:.8rem}
table.data.case tr.in-case>td{background:var(--lapis-bg)}
tr.st-eliminated td{color:var(--ink3)}
tr.st-eliminated td:nth-child(4){text-decoration:line-through}
tr.st-consistent>td{background:var(--lapis-bg)}
tr.st-consistent td:nth-child(4){font-weight:700;color:var(--lapis-ink)}
tr.declared td:nth-child(2),tr.ax-fail td:nth-child(2){font-weight:700;color:var(--saff-ink)}
tr.ax-pass td:nth-child(2){color:var(--lapis-ink);font-weight:700}
section.signals .tw table{font-size:.88rem}
section.signals th,section.signals td{padding:.45rem .5rem}
section.signals th{white-space:normal}
section.signals table.data td{white-space:normal}
section.signals table.data td.r{white-space:nowrap}
section.signals td:first-child{min-width:14rem}
tr.sg-signal>td{background:var(--saff-bg)}
tr.sg-signal td:nth-child(2){color:#13203a;background:var(--saff);font-weight:700}
tr.sg-insufficient_data td{color:var(--ink3)}
table.journal code{font-size:.8em}
#view td:first-child code{white-space:nowrap}
#view td:first-child code wbr{display:none}
table.journal td:nth-child(2){white-space:nowrap}
table.journal td:last-child{min-width:17rem}
table.journal td:nth-child(3){min-width:11rem}
dl.kv{display:grid;grid-template-columns:minmax(9rem,max-content) minmax(0,1fr);gap:.35rem 1.5rem;margin:.6rem 0}
dl.kv dt{color:var(--ink2);font-size:.88rem;padding-top:.08rem}
dl.kv dd{margin:0}
dl.inlinekv{grid-template-columns:max-content minmax(0,1fr)}
ul{margin:.4rem 0;padding-left:1.25rem}
li{margin:.25rem 0}
li::marker{color:var(--ink3)}
ul.claims{list-style:square}
ul.claims li{margin:.5rem 0;font-size:1rem}
ul.claims li::marker{color:var(--saff-ink)}
ul.problems{color:var(--terra-ink)}
details.rule{margin:.4rem 0 .8rem;color:var(--ink2);font-size:.9rem}
details.sig{border-top:1px solid var(--line2);padding:.55rem 0}
details.sig[open]>summary{margin-bottom:.5rem}
details.record{margin:0 0 1.5rem;background:var(--panel);border:1px solid var(--line);border-radius:3px;
 padding:.8rem 1.5rem}
details.record[open]>summary{margin-bottom:.6rem}
details.record .panel{border:0;border-top:1px solid var(--line2);border-radius:0;padding:.9rem 0 .3rem;margin:0}
summary{cursor:pointer;font-weight:700;color:var(--ink)}
summary::marker{color:var(--turq-ink)}
a.go{display:inline-block;font-weight:700;padding:.45rem .9rem;border:1.5px solid var(--turq);border-radius:3px;
 text-decoration:none;color:var(--turq-ink)}

/* ---- расследование: панель выбора — на второй поверхности, отдельно от разбора ---- */
.inv{display:grid;grid-template-columns:19rem minmax(0,1fr);gap:1.5rem;align-items:start}
.controls{position:sticky;top:4.25rem;max-height:calc(100vh - 5.25rem);overflow:auto;margin:0;background:var(--panel2)}
.controls h2{display:block;margin-bottom:.5rem}
.controls h3{margin:1.1rem 0 .4rem;font-size:.84rem;color:var(--ink2)}
.case-title{margin-top:.75rem}
.picks{display:flex;flex-wrap:wrap;gap:.4rem;margin:0 0 .9rem}
.picks.col{flex-direction:column;gap:.35rem}
.picks.months{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:.3rem}
.reset,.pick{font:inherit;font-size:.92rem;line-height:1.3;background:var(--panel);color:var(--ink);
 border:1px solid var(--line);padding:.42rem .7rem;cursor:pointer;border-radius:3px;text-align:left}
.pick.on{background:var(--turq);color:var(--on-turq);border-color:var(--turq);font-weight:700}
.pick.mo{padding:.2rem 0;font-size:.8rem;text-align:center}
.reset{margin:1rem 0 .5rem;width:100%;text-align:center;font-weight:600;border-color:var(--ctl)}
.ctl{display:block;margin:.5rem 0}
.ctl-name{display:block;font-size:.8rem;color:var(--ink2);margin-bottom:.2rem}
.ctl select{width:100%;font:inherit;font-size:.92rem;padding:.38rem .45rem;background:var(--panel);color:var(--ink);
 border:1px solid var(--ctl);border-radius:3px}
.ctl.changed select{border:2px solid var(--saff-line);background:var(--saff-bg);font-weight:700}
.ctl.fixed span:last-child{font-size:.92rem}
dl.audit dd{font-size:1rem}
/* «Качество и границы»: главный объект — итог закрытой оценки (плитка своего цвета) и таблица критериев;
   открытые наборы ниже: таблица по всем сценариям крупнее, таблицы по слоям — справочные */
.panel.final{border-top:3px solid var(--terra)}
.panel.final .hero{margin-bottom:1rem}
.panel.final .hero .status{font-size:3.4rem;letter-spacing:.03em;line-height:1}
.panel.final .hero .kind{margin:.7rem 0 .2rem}
.panel.final .hero ul.failed{margin:.15rem 0 0;padding-left:1.3rem;font-size:1.08rem;font-weight:600}
.panel.final .hero ul.failed li::marker{color:var(--on-hero2)}
.panel.final .hero code{color:var(--on-hero2);font-weight:400}
.panel.final p.facts{font-size:1.05rem;margin:0 0 .5rem}
.panel.final>p.sub{font-size:1.02rem;margin-top:1.5rem}
table.final td{font-size:1rem;vertical-align:baseline}
table.data.final td:first-child{white-space:normal;min-width:15rem}
table.final td.r{font-size:1.22rem;font-weight:600}
table.final small.kd{display:block;font-size:.74rem;font-weight:400;line-height:1.35;color:var(--ink2);margin-top:.1rem}
table.final td:last-child strong{display:inline-block;padding:.05rem .5rem;border:1.5px solid var(--lapis-line);
 border-radius:2px;color:var(--lapis-ink);letter-spacing:.04em}
tr.fin-fail>td{background:var(--terra-bg)}
tr.fin-fail td:last-child strong{color:var(--terra-ink);border-color:var(--terra-line)}
.panel.final table:not(.final){font-size:.9rem}
.panel.quality>.tw:first-of-type td{font-size:1.06rem;vertical-align:baseline}
.panel.quality>.tw:first-of-type td.r{font-size:1.3rem;font-weight:600}
.panel.quality>.tw:not(:first-of-type) table{font-size:.86rem}
.panel.quality>p.sub{font-size:1.02rem;margin-top:1.75rem}

/* ---- итог: крупная плитка своего цвета с краем гириха ---- */
.hero{position:relative;overflow:hidden;border-radius:3px;padding:1.5rem 9.5rem 1.4rem 1.75rem;margin:0 0 1.5rem;
 background:var(--hero);color:var(--on-hero)}
.hero.result{--hero:#1e4fa3;--on-hero:#f6f1e7;--on-hero2:#d3def4;--hero-line:#5f86cc;
 --gk-g:#17418a;--gk-a:#0b1730;--gk-b:#2fb7b5;--gk-s:#f6f1e7;--gk-r:#f0b243}
.hero.refusal{--hero:#f0b243;--on-hero:#13203a;--on-hero2:#3b3423;--hero-line:#b07f22;
 --gk-g:#d6962a;--gk-a:#13203a;--gk-b:#f8d68c;--gk-s:#13203a;--gk-r:#b23a22}
.hero.alarm{--hero:#b23a22;--on-hero:#fffdf8;--on-hero2:#f8ddd4;--hero-line:#d77560;
 --gk-g:#962f1a;--gk-a:#0b1730;--gk-b:#e88a6f;--gk-s:#f6f1e7;--gk-r:#f0b243}
.hero>.g-hero{position:absolute;top:0;right:0;bottom:0;width:7.5rem;height:100%;background:var(--gk-g)}
.g-hero .a{fill:var(--gk-a);stroke:var(--gk-s);stroke-width:2}
.g-hero .b{fill:var(--gk-b);stroke:var(--gk-s);stroke-width:2}
.g-hero .r{fill:var(--gk-r)}
.hero .status{font-family:""" + DISPLAY + """;font-size:2.05rem;font-weight:700;line-height:1.12;letter-spacing:-.025em;
 text-wrap:balance;max-width:44rem}
.hero .kind{color:var(--on-hero2);margin:.6rem 0 .5rem;font-size:1.02rem}
.hero dl.kv dt{color:var(--on-hero2)}
.herokv{font-size:1.05rem}
.hero :focus-visible{outline-color:currentColor}
.hero button.num{text-decoration-color:currentColor}
.hero .check{border-top-color:var(--hero-line)}
.hero .check strong{color:inherit;background:transparent;border-color:currentColor}
.hero .check .parts{color:var(--on-hero2)}
.hero .check.bad strong{color:#b23a22;background:#fffdf8;border-color:#fffdf8}
/* итог внутри шага разбора и прежние итоги — тонированный блок с полной рамкой, без плитки и узора */
.hero.small{padding:.85rem 1.1rem;margin-bottom:.9rem;color:var(--ink);border:2px solid var(--lapis-line);
 background:var(--lapis-bg)}
.hero.small.refusal{border-color:var(--saff-line);background:var(--saff-bg)}
.hero.small.alarm{border-color:var(--terra-line);background:var(--terra-bg)}
.hero.small .status{font-size:1.3rem;color:var(--lapis-ink)}
.hero.small.refusal .status{color:var(--saff-ink)}
.hero.small.alarm .status{color:var(--terra-ink)}
.hero.small .kind,.hero.small dl.kv dt{color:var(--ink2)}
.check{font-size:.95rem;margin:.9rem 0 0;padding-top:.7rem;border-top:1px solid var(--line2)}
.check strong{display:inline-block;padding:.1rem .55rem;font-weight:700;color:var(--ink);background:var(--panel);
 border:1px solid var(--ctl);border-radius:2px}
.check.bad{color:var(--terra-ink)}
.check.bad strong{color:var(--terra-ink);background:var(--terra-bg);border-color:var(--terra-line)}
.check .parts{color:var(--ink2);font-size:.85rem;margin-left:.5rem}
.msr{border-top:1px solid var(--line2);margin-top:.9rem}
.msr h3{font-size:1rem}
.draft{border:1px dashed var(--ctl);border-radius:3px;background:var(--panel2);padding:.3rem 1.1rem .85rem;
 margin:.9rem 0}
.panel.superseded{border:1px dashed var(--ctl);background:var(--panel2)}
section.alarm{border-color:var(--terra-line);background:var(--terra-bg)}

/* ---- графики ---- */
.fig{margin:.3rem 0 .6rem}
.split{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:1.75rem;align-items:start}
.stack>div{margin-bottom:.9rem}
.figpair{display:grid;grid-template-columns:minmax(0,1.8fr) minmax(15rem,1fr);gap:.5rem 2.25rem;align-items:start}
.split .figpair{grid-template-columns:minmax(0,1fr)}
.figpair>div:last-child>.sub:first-child{margin-top:.4rem}
.chart{display:block;width:100%;max-width:60rem;height:auto}
.grid{stroke:var(--line2);stroke-width:1;shape-rendering:crispEdges}
.axis{stroke:var(--ctl);stroke-width:1;shape-rendering:crispEdges}
.ln{fill:none;stroke-width:2.25;stroke-linejoin:round;stroke-linecap:round}
.dot{stroke:var(--panel);stroke-width:2}
.lead{stroke:var(--ink3);stroke-width:1}
.pt{fill:transparent;cursor:pointer}
.pt.on{stroke:var(--turq);stroke-width:2.5}
.pt:focus{outline:none}
.pt:focus-visible{stroke:var(--focus);stroke-width:2.5}
svg text{fill:var(--ink2);font-size:13px;font-family:""" + SANS + """}
svg text.end{fill:var(--ink);font-weight:600}
.legend{display:flex;flex-wrap:wrap;gap:.3rem 1.25rem;font-size:.88rem;color:var(--ink2);margin-bottom:.45rem}
.legend.single{display:none}
.lg{display:inline-flex;align-items:center}
.sw{display:inline-block;width:1.1rem;height:3px;border-radius:2px;margin-right:.45rem}

/* ---- «Откуда число»: карточка ссылки цвета бирюзы ---- */
#origin{position:sticky;top:4.25rem;max-height:calc(100vh - 5.25rem);overflow:auto;margin:0;padding:0;font-size:.9rem;
 border-color:var(--line)}
#origin:not(.empty){border-color:var(--turq)}
#origin h2{display:block;margin:0;padding:.8rem 5.5rem .8rem 1rem;font-size:.95rem;background:var(--panel2);
 border-bottom:1px solid var(--line2)}
#origin:not(.empty) h2{background:var(--turq-bg);border-bottom-color:var(--turq)}
#origin .close{position:absolute;top:.62rem;right:.65rem;font:inherit;font-size:.8rem;background:var(--panel);
 color:var(--ink);border:1px solid var(--ctl);border-radius:3px;cursor:pointer;padding:.12rem .55rem}
#origin .hint,#origin-body{margin:0;padding:.7rem 1rem 1rem}
#origin .hint{display:grid;grid-template-columns:2.25rem minmax(0,1fr);gap:.85rem;align-items:start}
.g-star{width:2.25rem;height:2.25rem;margin-top:.15rem}
.g-star .a{fill:var(--turq);stroke:var(--panel);stroke-width:2}
.g-star .r{fill:var(--saff)}
#origin:not(.empty) .hint{display:none}
#origin .origin + .origin{border-top:1px solid var(--line);margin-top:.7rem;padding-top:.6rem}
#origin dl.kv{grid-template-columns:minmax(0,1fr);gap:.05rem}
#origin dl.kv dt{font-size:.78rem;margin-top:.45rem}
#origin dl.kv dd{margin-bottom:.1rem}
.controls,#origin,.tw{scrollbar-width:thin;scrollbar-color:var(--ctl) transparent}
.controls,#origin{overscroll-behavior:contain}
footer{padding:.25rem 1.5rem 1.75rem;color:var(--ink3);font-size:.82rem}

/* ---- состояния и движение (emil-design-eng): отклик 120–160 мс, появление 260 мс, один авторский момент —
   итог ложится «печатью» слева направо и линии графика прорисовываются при первом показе ---- */
nav.tabs a,.pick,.reset,.tools a,.tools button,a.go,button.num,summary,#origin .close,#origin,#origin h2{
 transition:background-color .14s ease,border-color .14s ease,color .14s ease}
@media (hover:hover) and (pointer:fine){
 nav.tabs a:hover{color:var(--shell-ink);background:var(--shell-hover)}
 nav.tabs a[aria-current=page]:hover{background:var(--bg);color:var(--ink)}
 .tools a:hover,.tools button:hover{border-color:var(--shell-ink)}
 .pick:hover,.reset:hover,#origin .close:hover{border-color:var(--turq);background:var(--turq-bg)}
 .pick.on:hover{background:var(--turq);border-color:var(--turq)}
 a.go:hover{background:var(--turq-bg)}
 button.num:hover{background:var(--turq-bg);text-decoration-style:solid}
 text.num:hover{fill:var(--turq-ink)}
 .pt:hover{stroke:var(--ink);stroke-width:1.5}
 summary:hover{color:var(--turq-ink)}
 a:hover{text-decoration-thickness:2px}
 tbody tr:hover>td{background:var(--panel2)}
 tr.sg-signal:hover>td{background:var(--saff-bg)}
 tr.st-consistent:hover>td{background:var(--lapis-bg)}
 tr.fin-fail:hover>td{background:var(--terra-bg)}
}
@keyframes mc-rise{from{opacity:0;transform:translateY(8px)}}
@keyframes mc-fade{from{opacity:0}}
@keyframes mc-stamp{from{clip-path:inset(0 100% 0 0)}to{clip-path:inset(0 0 0 0)}}
@keyframes mc-draw{from{stroke-dashoffset:1}to{stroke-dashoffset:0}}
@media (prefers-reduced-motion:no-preference){
 #view{transition:opacity .14s linear}
 .pick,.reset,.tools a,.tools button,a.go,#origin .close,nav.tabs a{
  transition:background-color .14s ease,border-color .14s ease,color .14s ease,transform .14s """ + EASE + """}
 .pick:active,.reset:active,.tools a:active,.tools button:active,a.go:active,#origin .close:active,
 nav.tabs a:active{transform:scale(.97)}
 .frag>*,.steps>*{animation:mc-rise .26s """ + EASE + """ both}
 .frag>:nth-child(2),.steps>:nth-child(2){animation-delay:45ms}
 .frag>:nth-child(3),.steps>:nth-child(3){animation-delay:80ms}
 .frag>:nth-child(4),.steps>:nth-child(4){animation-delay:105ms}
 .frag>:nth-child(n+5),.steps>:nth-child(n+5){animation-delay:120ms}
 .frag>.inv,.frag>.origins{animation:none}
 .hero:not(.small){animation:mc-stamp .44s """ + EASE + """ both}
 .steps>.hero:not(.small){animation-delay:60ms}
 #view.swap .panel,#view.swap .origin-note,#view.swap details.record,#view.swap .frag>*,#view.swap .steps>*{
  animation:none}
 #view.swap .hero:not(.small){animation:mc-stamp .36s """ + EASE + """ both}
 .ln{stroke-dasharray:1 1;animation:mc-draw .9s """ + EASE_IO + """ .1s both}
 .ln.s1{animation-delay:.16s}.ln.s2{animation-delay:.2s}.ln.s3{animation-delay:.23s}.ln.s4{animation-delay:.25s}
 .ln.s5,.ln.s6,.ln.s7{animation-delay:.26s}
 .dot{animation:mc-fade .2s ease .85s both}
 #origin-body>*{transition:opacity .18s """ + EASE + """,transform .18s """ + EASE + """}
 @starting-style{#origin-body>*{opacity:0;transform:translateY(4px)}}
}
@media (prefers-reduced-motion:reduce){
 .frag>*,.steps>*,.hero:not(.small){animation:mc-fade .16s ease both}
 .frag>.inv,.frag>.origins,#view.swap .frag>*,#view.swap .steps>*{animation:none}
 #origin-body>*{transition:opacity .12s ease}
 @starting-style{#origin-body>*{opacity:0}}
}

/* ---- «Рабочее место»: меню функций, форма данных, план-карточки (бирюза — выбор, шафран — нужны данные) ---- */
.wb-lead{margin:0 0 1.1rem}
.wb-lead .eyebrow{margin:0;font-size:.78rem;letter-spacing:.14em;text-transform:uppercase;color:var(--turq-ink);
 font-weight:700}
.wb-lead .eyebrow code{display:inline-block;padding:.05rem .4rem;margin-right:.35rem;border-radius:2px;
 background:var(--turq);color:var(--on-turq);letter-spacing:.04em}
.wb-lead h2{font-family:"Unbounded","Onest",system-ui,sans-serif;font-size:2rem;line-height:1.1;margin:.3rem 0 .45rem;
 letter-spacing:-.01em}
.wb-lead .note{max-width:62rem;font-size:1rem}
.controls.wb>h2{font-size:1.05rem}
.fns{gap:.3rem;margin-bottom:1.2rem}
.pick.fn{display:flex;flex-wrap:wrap;align-items:baseline;gap:.15rem .45rem;font-weight:600}
.pick.fn code{font-size:.74rem;padding:0 .3rem;border:1px solid var(--line);border-radius:2px;color:var(--ink2);
 font-weight:400}
.pick.fn.on code{border-color:var(--on-turq);color:var(--on-turq)}
.dev{display:inline-block;font-size:.68rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;
 padding:.05rem .35rem;border-radius:2px;background:var(--saff-bg);color:var(--saff-ink);border:1px dashed var(--saff-line)}
.form h3{margin-top:1.1rem}
.picks.scroll{max-height:15rem;overflow:auto;flex-wrap:nowrap;padding-right:.2rem}
.pick.sm{font-size:.85rem;padding:.3rem .55rem}
.have{border:1px solid var(--line);border-radius:3px;margin:.35rem 0;background:var(--panel)}
.have.on{border-color:var(--turq);box-shadow:inset 3px 0 0 var(--turq)}
.have .pick.tick,.have .pick.tick.on{display:flex;align-items:center;gap:.55rem;width:100%;border:0;background:none;
 color:var(--ink);font-weight:600}
.pick.tick .box{flex:none;width:1.05rem;height:1.05rem;border:2px solid var(--ctl);border-radius:2px;background:var(--panel)}
.pick.tick.on .box{background:var(--turq);border-color:var(--turq);
 box-shadow:inset 0 0 0 2px var(--panel)}
.have .vals{display:grid;grid-template-columns:1fr 1fr;gap:.4rem;padding:0 .6rem}
.have>.note{padding:0 .6rem .5rem;margin:.2rem 0 0;font-size:.8rem}
mark.frag{background:transparent;color:inherit;border-bottom:2px solid var(--turq);padding:0 .05em}
.frag-text{line-height:1.7;overflow-wrap:anywhere}
.num-in input{width:100%;font:inherit;font-size:.95rem;padding:.38rem .45rem;background:var(--panel);color:var(--ink);
 border:1px solid var(--ctl);border-radius:3px;font-variant-numeric:tabular-nums}
.num-in input:focus-visible{outline:2px solid var(--focus);outline-offset:1px}
.num-in input.bad{border:2px solid var(--terra);background:var(--terra-bg)}
.wbhead{border-left:4px solid var(--real)}
.plan .sets{display:grid;grid-template-columns:repeat(auto-fit,minmax(19rem,1fr));gap:1rem;margin:1rem 0}
.plan .set{position:relative;border:1px solid var(--line);border-top:5px solid var(--saff);border-radius:3px;
 background:var(--panel2);padding:.8rem 1rem .9rem}
.plan .set.mine{border-top-color:var(--turq);background:var(--turq-bg)}
.plan .set-head{margin:0 0 .5rem;font-size:1.02rem;line-height:1.35}
.plan .set-head .badge{margin:.25rem .3rem 0 0;vertical-align:.05em}
.badge.mine{background:var(--turq);color:var(--on-turq);border-color:var(--turq)}
.badge.ok{background:var(--lapis-bg);color:var(--lapis-ink);border-color:var(--lapis-line)}
.badge.no{background:var(--saff-bg);color:var(--saff-ink);border-color:var(--saff-line)}
.plan .set ul{padding-left:1.1rem;margin:.3rem 0}
.plan p.cost{margin:.6rem 0 .2rem;font-size:1.05rem;font-weight:600}
.plan p.cost button.num{font-size:1.6rem;font-weight:800}
.plan .set p.sub{font-size:.85rem;color:var(--ink2);margin:.7rem 0 .2rem}
ul.conds{list-style:none;padding:0 !important;font-size:.82rem}
ul.conds li{padding:.15rem 0;border-bottom:1px dotted var(--line)}
dl.tree{margin:.2rem 0}dl.tree dl.tree{padding-left:.8rem;border-left:2px solid var(--line2)}
ul.tree{padding-left:1.1rem;margin:.2rem 0}
.alarmline{border-left:4px solid var(--terra);background:var(--terra-bg)}
.badge.alarm{background:var(--terra);color:#fffdf8;border-color:var(--terra)}

/* ---- ширины ---- */
@media (max-width:1500px){.shell.with-origin{grid-template-columns:minmax(0,1fr)}
 .shell.with-origin.open{grid-template-columns:minmax(0,1fr) 20rem}
 #origin.empty{display:none}}
@media (max-width:1100px){.split,.figpair{grid-template-columns:minmax(0,1fr)}
 nav.tabs{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:thin;scrollbar-color:var(--shell-line) transparent;gap:0;
 padding:.3rem .5rem 0}
 nav.tabs a{padding:.6rem .7rem .65rem;font-size:.9rem}
 .brand .sub{display:none}}
@media (max-width:900px){.inv,.shell.with-origin.open{grid-template-columns:minmax(0,1fr)}
 .controls,#origin{position:static;max-height:none}}
@media (max-width:600px){html{font-size:15px}.shell{padding:.75rem}
 header.bar{flex-wrap:wrap;padding:0 .75rem;gap:.4rem .75rem;min-height:0}
 .brand{padding:.7rem 0 .2rem}
 .tools{margin-left:auto}
 .g-head{order:3;flex:1 0 100%;height:1.6rem;margin:0 -.75rem;-webkit-mask-image:none;mask-image:none}
 .panel{padding:.9rem 1rem 1rem}
 .pick,.reset{min-height:2.75rem;padding:.6rem .75rem}.pick.mo{min-height:2.75rem;padding:.55rem 0}
 .ctl select{min-height:2.75rem}.tools a,.tools button{min-height:2.5rem;padding:.45rem .75rem}
 nav.tabs a{padding:.75rem .7rem .8rem}button.num{padding:.15rem .1em}
 .realnotes>p.big:first-child{margin:0 -1rem .8rem;padding:.7rem 1rem}
 .hero{padding:1.1rem 1.1rem 1rem}.hero>.g-hero{display:none}.hero .status{font-size:1.55rem}
 .secnum{font-size:1.8rem}
 dl.kv,dl.inlinekv{grid-template-columns:minmax(0,1fr);gap:0}dl.kv dt{margin-top:.4rem}table.narrow{min-width:0}}
@media (forced-colors:active){.badge,.check strong{border:1px solid CanvasText}
 .pick.on,.tools a[aria-current=true],.tools button[aria-pressed=true]{outline:2px solid Highlight}
 nav.tabs a[aria-current=page]{outline:2px solid Highlight;outline-offset:-2px}
 .girih{display:none}}
""")

# Режим демонстрации для жюри (T-DEMO-1): крупно для проектора 1280×800 и 1920×1080, тот же бренд (BRAND.md):
# лазурит — определённый результат, шафран — отказ «нужны данные», бирюза — интерактив и шаги, гирих — край итога.
DEMO_CSS = """
.demo{max-width:none;margin:0 auto;padding:0 0 2rem}
.dsteps{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:.4rem;margin:0 0 1.6rem}
.dsteps a{display:flex;align-items:center;gap:.55rem;padding:.75rem .9rem;border-radius:3px;text-decoration:none;
 background:var(--panel);color:var(--ink2);border:2px solid var(--line);font-weight:700;font-size:clamp(.85rem,1.05vw,1.15rem);
 line-height:1.15;min-height:3.2rem}
.dsteps a .dn{flex:none;width:.8rem;height:.8rem;border-radius:50%;border:3px solid var(--turq);background:transparent}
.dsteps a.done{border-color:var(--turq);color:var(--ink)}
.dsteps a.done .dn{background:var(--turq)}
.dsteps a.on{background:var(--lapis);border-color:var(--lapis);color:#f6f1e7}
.dsteps a.on .dn{border-color:#f6f1e7;background:#f0b243}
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
.dgo a.dnext{background:var(--lapis);color:#f6f1e7;border:3px solid var(--lapis)}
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
CSS = CSS + DEMO_CSS

SCRIPT = """
(function () {
  var root = document.documentElement, body = document.body;
  var view = document.getElementById('view'), origin = document.getElementById('origin');
  var originBody = document.getElementById('origin-body');
  var state = JSON.parse(document.getElementById('state').textContent);
  function query(extra) {
    var parts = [], all = {lang: state.lang};
    var k;
    for (k in state.params) { all[k] = state.params[k]; }
    for (k in (extra || {})) { all[k] = extra[k]; }
    for (k in all) { parts.push(encodeURIComponent(k) + '=' + encodeURIComponent(all[k])); }
    return parts.join('&');
  }
  function sync() {
    var theme = root.getAttribute('data-theme') || 'auto';
    var links = document.querySelectorAll('a[data-screen], a[data-lang]');
    for (var i = 0; i < links.length; i++) {
      var a = links[i], extra = {theme: theme};
      extra.screen = a.getAttribute('data-screen') || state.screen;
      if (a.hasAttribute('data-lang')) { extra.lang = a.getAttribute('data-lang'); }
      a.setAttribute('href', '/?' + query(extra));
    }
    try { history.replaceState(null, '', '/?' + query({screen: state.screen, theme: theme})); } catch (e) {}
  }
  function fill() {   // поля чисел формы: значения из адреса подставляет сценарий, в разметке их нет
    var ins = view.querySelectorAll('input[data-param]');
    for (var i = 0; i < ins.length; i++) {
      var v = state.params[ins[i].getAttribute('data-param')];
      ins[i].value = v === undefined ? '' : v;
    }
  }
  function closeOrigin() {
    originBody.innerHTML = '';
    origin.classList.add('empty');
    origin.parentNode.classList.remove('open');
    var on = document.querySelectorAll('.num.on');
    for (var i = 0; i < on.length; i++) { on[i].classList.remove('on'); }
  }
  function load() {
    view.setAttribute('aria-busy', 'true');
    fetch('/view/' + state.screen + '?' + query()).then(function (r) { return r.text(); }).then(function (text) {
      view.classList.add('swap');
      view.innerHTML = text;
      fill();
      view.removeAttribute('aria-busy');
      closeOrigin();
      sync();
      window.scrollTo(0, 0);
    }).catch(function () {
      view.removeAttribute('aria-busy');
      view.textContent = state.failed;
    });
  }
  function openOrigin(el) {
    var on = document.querySelectorAll('.num.on');
    for (var j = 0; j < on.length; j++) { on[j].classList.remove('on'); }
    if (view.contains(el)) { el.classList.add('on'); }
    origin.classList.remove('empty');
    origin.parentNode.classList.add('open');
  }
  function showOrigin(el) {
    var lazy = el.getAttribute('data-lazy');
    if (lazy) {
      var id = (el.getAttribute('data-src') || '').split(';')[0].split(':')[0];
      originBody.textContent = state.loading;
      openOrigin(el);
      fetch('/origin?set=' + encodeURIComponent(lazy) + '&id=' + encodeURIComponent(id) + '&lang=' +
        encodeURIComponent(state.lang)).then(function (r) { return r.text(); }).then(function (text) {
        originBody.innerHTML = text;
      }).catch(function () { originBody.textContent = state.failed; });
      return;
    }
    var keys = (el.getAttribute('data-o') || '').split(';'), parts = [];
    for (var i = 0; i < keys.length; i++) {
      var block = keys[i] ? document.getElementById(keys[i]) : null;
      if (block) { parts.push('<div class="origin">' + block.innerHTML + '</div>'); }
    }
    if (!parts.length) { return; }
    originBody.innerHTML = parts.join('');
    openOrigin(el);
  }
  document.addEventListener('click', function (e) {
    var el = e.target.closest ? e.target.closest('.num') : null;
    if (el) { showOrigin(el); return; }
    var pick = e.target.closest('[data-param][data-v]');
    if (pick && pick.tagName !== 'OPTION') {
      var param = pick.getAttribute('data-param');
      if (param === 'case') { state.params = state.params.product ? {product: state.params.product} : {}; }
      if (pick.hasAttribute('data-drop')) {
        var drops = pick.getAttribute('data-drop').split(' ');
        for (var d = 0; d < drops.length; d++) { delete state.params[drops[d]]; }
      }
      state.params[param] = pick.getAttribute('data-v');
      load();
      return;
    }
    var reset = e.target.closest('[data-reset]');
    if (reset) {
      var keep = {};
      if (state.params.product) { keep.product = state.params.product; }
      if (state.params['case']) { keep['case'] = state.params['case']; }
      if (reset.getAttribute('data-reset') === 'wb' && state.params['w.fn']) { keep['w.fn'] = state.params['w.fn']; }
      state.params = keep;
      load();
      return;
    }
    if (e.target.closest('#origin .close')) { closeOrigin(); return; }
    var toggle = e.target.closest('#ids');
    if (toggle) {
      var shown = body.classList.toggle('ids');
      toggle.setAttribute('aria-pressed', shown ? 'true' : 'false');
      return;
    }
    if (e.target.closest('#theme')) {
      var dark = root.getAttribute('data-theme') === 'dark' ||
        (root.getAttribute('data-theme') !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches);
      root.setAttribute('data-theme', dark ? 'light' : 'dark');
      try { localStorage.setItem('mc-theme', dark ? 'light' : 'dark'); } catch (err) {}
      sync();
    }
  });
  document.addEventListener('keydown', function (e) {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.classList && e.target.classList.contains('num') &&
        e.target.tagName !== 'BUTTON') {
      e.preventDefault();
      showOrigin(e.target);
    }
    if (e.key === 'Escape') { closeOrigin(); }
  });
  document.addEventListener('change', function (e) {
    var sel = e.target;
    if (sel.tagName === 'INPUT' && sel.hasAttribute('data-param') && sel.hasAttribute('data-text')) {   // текст утверждения: разбирает и проверяет сервер
      var tkey = sel.getAttribute('data-param'), tval = sel.value.trim();
      if (tval === '') { delete state.params[tkey]; } else { state.params[tkey] = tval; }
      var cp = tkey.slice(0, tkey.length - 4);   // новый текст сбрасывает прежние правки полей (язык и значения из ссылки остаются)
      for (var pk in state.params) {
        if (pk.indexOf(cp) === 0 && pk !== tkey && pk !== cp + 'tl' && pk.indexOf(cp + 'lk.') !== 0) { delete state.params[pk]; }
      }
      load();
      return;
    }
    if (sel.tagName === 'INPUT' && sel.hasAttribute('data-param')) {   // число формы: проверяет сервер
      var key = sel.getAttribute('data-param'), text = sel.value.trim().replace(',', '.');
      if (text !== '' && !/^-?[0-9]{1,13}([.][0-9]{1,9})?$/.test(text)) {   // тот же формат, что у сервера
        sel.classList.add('bad');
        sel.setAttribute('aria-invalid', 'true');
        return;
      }
      if (text === '') { delete state.params[key]; } else { state.params[key] = text; }
      load();
      return;
    }
    if (sel.tagName === 'SELECT' && sel.hasAttribute('data-param')) {
      var name = sel.getAttribute('data-param');
      var value = sel.options[sel.selectedIndex].getAttribute('data-v');
      if (name === 'case') { state.params = state.params.product ? {product: state.params.product} : {}; }
      if (value === '') { delete state.params[name]; } else { state.params[name] = value; }
      load();
    }
  });
  var current = document.querySelector('nav.tabs [aria-current=page]');
  if (current && current.parentNode.scrollWidth > current.parentNode.clientWidth) {
    current.scrollIntoView({block: 'nearest', inline: 'center'});   // узкий экран: выбранная вкладка видна
  }
  if (!root.hasAttribute('data-theme')) {
    try {
      var saved = localStorage.getItem('mc-theme');
      if (saved === 'light' || saved === 'dark') { root.setAttribute('data-theme', saved); }
    } catch (err) {}
  }
  fill();
  sync();
})();
"""


def _hash(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def csp() -> str:
    """Политика содержимого: только собственные встроенные стили и сценарий, запросы и шрифты — только с этого сервера."""
    return ("default-src 'none'; "
            f"style-src '{_hash(CSS)}'; script-src '{_hash(SCRIPT)}'; "
            "connect-src 'self'; img-src 'none'; font-src 'self'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")


def page(state: State, query: dict[str, str]) -> tuple[str, str]:
    """Полная страница для состояния из адресной строки. Возвращает (HTML, заголовок политики содержимого)."""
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

    # в адрес попадают только значения, отличные от базовых: адрес остаётся коротким
    base = case.selection({})
    params = {k: v for k, v in selection.items() if v != base[k]}
    if case.id != state.default_case:
        params["case"] = case.id
    params.update(other)

    def href(**extra) -> str:
        return "/?" + html.escape(urlencode({"screen": screen, "lang": lang, "theme": theme, **params, **extra}))

    def current(s: str) -> str:
        return ' aria-current="page"' if s == screen else ""

    nav = "".join(f'<a data-screen="{s}" href="{href(screen=s)}"{current(s)}>{html.escape(t("nav_" + s))}</a>'
                  for s in SCREENS)
    langs = "".join(
        f'<a data-lang="{x}" href="{href(lang=x)}" aria-current="{"true" if x == lang else "false"}">{x.upper()}</a>'
        for x in LANGS)
    state_json = _json({"screen": screen, "lang": lang, "params": params, "failed": t("pipeline_failed"),
                        "loading": t("loading")})
    attr = f' data-theme="{theme}"' if theme != "auto" else ""
    shell_cls = " is-demo" if screen == "workbench" and query.get("w.fn") == "demo" else ""
    # подпись к названию — вторая часть заголовка окна («рабочее место аналитика»); отдельной строки словаря нет
    _, _, subtitle = t("app_title").partition(" — ")
    sub = f'<span class="sub">{html.escape(subtitle)}</span>' if subtitle else ""
    doc = f"""<!DOCTYPE html>
<html lang="{lang}"{attr}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0b1730" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#060f22" media="(prefers-color-scheme: dark)">
<title>{html.escape(t("app_title"))}</title>
<style>{CSS}</style>
</head>
<body>
<a class="skip" href="#view">{html.escape(t("skip"))}</a>
<header class="bar">
<span class="brand" translate="no"><span class="mark">MARKET COMMAND</span>{sub}</span>
{girih.HEADER}
<div class="tools"><span class="langs">{langs}</span>
<button type="button" id="ids" aria-pressed="false">{html.escape(t("show_ids"))}</button>
<button type="button" id="theme">{html.escape(t("theme"))}</button>
</div>
</header>
<nav class="tabs" aria-label="{html.escape(t("app_title"))}">{nav}</nav>
<h1 class="sr">{html.escape(t("nav_" + screen))}</h1>
<div class="shell with-origin{shell_cls}">
<main id="view" tabindex="-1">{fragment}</main>
<aside id="origin" class="panel empty" aria-live="polite">
<button type="button" class="close">{html.escape(t("close"))}</button>
<h2>{html.escape(t("origin_title"))}</h2>
<p class="note hint">{girih.STAR}<span>{html.escape(t("origin_hint"))}</span></p>
<div id="origin-body"></div>
</aside>
</div>
<footer>{html.escape(t("prep_note"))} {html.escape(t("record_lang_note"))}</footer>
<script type="application/json" id="state">{state_json}</script>
<script>{SCRIPT}</script>
</body>
</html>
"""
    return doc, csp()


def _json(value) -> str:
    """JSON для вставки в документ: знак «<» экранируется, чтобы текст не мог закрыть элемент script."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")
