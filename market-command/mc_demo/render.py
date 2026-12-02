"""HTML-фрагменты экранов.

Строчные элементы — те же, что в отчёте (mc_report.doc): текст без цифр, код, число с источниками, дата,
обозначение, скрытое число. Добавлены два элемента для данных вне пакета: Ext — источник числа в плоском файле
или в файле доказательств, Lit — строка данных с цифрами (название из файла), которую проверка сверяет с файлом.

Разметка совместима с mc_report.trace_check.scan_html: число — элемент класса num с атрибутом data-src,
идентификатор источника — класс src, дата — time или класс dt. У каждого числа есть атрибут data-o: ключи
блоков «откуда» в конце фрагмента.
"""
from __future__ import annotations

import html
from dataclasses import dataclass

from mc_report.doc import (Badge, Code, Date, Label, Masked, Num, Source, Strong, Text, breakable, fmt_number, spans,
                           strong)

from .i18n import tr

DIGITS = set("0123456789")


@dataclass(frozen=True)
class Ext:
    """Источник числа вне пакета: csv:<файл>:<строка>:<номер столбца> или json:<файл>:<путь>."""
    tag: str
    value: object

    @property
    def id(self) -> str:
        return self.tag


@dataclass(frozen=True)
class Lit:
    """Строка данных, в которой есть цифры: показывается как есть, проверка ищет её в источнике."""
    s: str


@dataclass(frozen=True)
class Tid:
    """Technical id next to a name, e.g. ' (code)': shown only with the technical-IDs toggle on (design's .tid)."""
    spans: tuple

    def __init__(self, *parts) -> None:
        object.__setattr__(self, "spans", parts)


@dataclass(frozen=True)
class Small:
    """Пояснение под значением в ячейке (что именно сравнивается с порогом): текст и числа с источниками."""
    spans: tuple


def name(s: str) -> list:
    """Название из данных: обычный текст, а при цифрах внутри — строка данных."""
    s = str(s)
    return [Lit(s)] if DIGITS & set(s) else [Text(s)]


def number(source, decimals: int | None = None) -> Num:
    shown, approx = fmt_number(source.value, decimals)
    return Num(shown, approx, (source,))


class Ctx:
    """Состояние одного фрагмента: язык, пакет и очередь блоков «откуда»."""

    def __init__(self, lang: str, view=None, ns: str = "o", lazy: str | None = None):
        self.lang = lang
        self.lazy = lazy                  # имя источника, блоки «откуда» которого сервер отдаёт по запросу
        self.ns = ns                      # приставка ключей: в одном фрагменте может быть несколько пакетов
        self.t = tr(lang)
        self.v = view                     # mc_report.report.View или None
        self._keys: dict[str, str] = {}   # идентификатор источника -> ключ блока
        self._queue: list[str] = []
        self._builders: dict[str, object] = {}
        self.steps = 0

    def ext(self, tag: str, value, builder) -> Ext:
        self._builders.setdefault(tag, builder)
        return Ext(tag, value)

    def key(self, source) -> str:
        oid = source.id
        if oid not in self._keys:
            self._keys[oid] = f"{self.ns}{len(self._keys)}"
            self._queue.append(oid)
        return self._keys[oid]

    def origins(self, record_origin) -> str:
        """Блоки «откуда» для всех чисел фрагмента; блок расчёта тянет за собой блоки своих входов."""
        out, i = [], 0
        while i < len(self._queue):
            oid = self._queue[i]
            i += 1
            build = self._builders.get(oid)
            body = build(self) if build is not None else record_origin(self, oid)
            out.append(f'<div class="origin" id="{self._keys[oid]}">{body}</div>')
        return '<div class="origins" hidden>' + "".join(out) + "</div>"


# ---------- строчные элементы ----------

def origin_attrs(ctx: Ctx, n: Num) -> str:
    """Атрибуты числа: источники и либо ключи блоков «откуда» во фрагменте, либо имя источника для запроса блока."""
    tags = html.escape(";".join(x.tag for x in n.sources))
    if ctx.lazy and not any(isinstance(x, Ext) for x in n.sources):
        return f'data-src="{tags}" data-lazy="{html.escape(ctx.lazy)}"'
    return f'data-src="{tags}" data-o="{";".join(ctx.key(x) for x in n.sources)}"'


def inline(ctx: Ctx, items) -> str:
    out = []
    for s in spans(items):
        if isinstance(s, Text):
            out.append(html.escape(s.s))
        elif isinstance(s, Code):
            out.append(f"<code>{breakable(s.s)}</code>")
        elif isinstance(s, Lit):
            out.append(f'<code class="lit">{html.escape(s.s)}</code>')
        elif isinstance(s, Num):
            out.append(f'<button type="button" class="num" {origin_attrs(ctx, s)}>'
                       f'{"≈" if s.approx else ""}{s.shown}</button>')
            out += [f'<span class="src">{breakable(x.tag)}</span>' for x in s.sources]
        elif isinstance(s, Date):
            out.append(f"<time>{html.escape(s.s)}</time>")
        elif isinstance(s, Label):
            out.append(f'<span class="lbl">{html.escape(s.s)}</span>')
        elif isinstance(s, Masked):
            out.append(f'<span class="mask">{ctx.t("mask_date" if s.kind == "date" else "mask_number")}</span>')
        elif isinstance(s, Strong):
            out.append("<strong>" + inline(ctx, list(s.spans)) + "</strong>")
        elif isinstance(s, Small):
            out.append('<small class="kd">' + inline(ctx, list(s.spans)) + "</small>")
        elif isinstance(s, Tid):
            out.append('<span class="tid">' + inline(ctx, list(s.spans)) + "</span>")
        elif isinstance(s, Badge):
            out.append(f'<span class="badge">{html.escape(s.s)}</span>')
        else:
            raise TypeError(f"неизвестный элемент: {s!r}")
    return "".join(out)


# ---------- блоки ----------

def h(ctx: Ctx, level: int, *parts, badge: str | None = None, badge_cls: str = "syn") -> str:
    mark = f' <span class="badge {badge_cls}">{html.escape(badge)}</span>' if badge else ""
    return f"<h{level}>{inline(ctx, parts)}{mark}</h{level}>"


def p(ctx: Ctx, *parts, cls: str = "") -> str:
    return f'<p class="{cls}">{inline(ctx, parts)}</p>' if cls else f"<p>{inline(ctx, parts)}</p>"


def kv(ctx: Ctx, rows, cls: str = "") -> str:
    """Список «название — значение». rows: [(название, элементы)]; пустые значения пропускаются."""
    body = "".join(f"<dt>{inline(ctx, [k])}</dt><dd>{inline(ctx, val)}</dd>" for k, val in rows if val)
    return f'<dl class="kv {cls}">{body}</dl>'


def ul(ctx: Ctx, items, cls: str = "") -> str:
    return f'<ul class="{cls}">' + "".join(f"<li>{inline(ctx, x)}</li>" for x in items) + "</ul>"


def table(ctx: Ctx, header, rows, numeric=(), cls: str = "", row_cls=None, caption: str = "") -> str:
    """Таблица. numeric — номера столбцов с числами (выравнивание вправо, моноширинные цифры)."""
    def cell(tag, i, content):
        c = ' class="r"' if i in numeric else ""
        return f"<{tag}{c}>{inline(ctx, content)}</{tag}>"

    head = "".join(cell("th", i, x) for i, x in enumerate(header))
    body = []
    for n, row in enumerate(rows):
        c = f' class="{row_cls[n]}"' if row_cls and row_cls[n] else ""
        body.append(f"<tr{c}>" + "".join(cell("td", i, x) for i, x in enumerate(row)) + "</tr>")
    cap = f'<caption class="cap">{html.escape(caption)}</caption>' if caption else ""
    return (f'<div class="tw"><table class="{cls}">{cap}<thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def plaque(ctx: Ctx, kind: str, *note) -> str:
    """Плашка происхождения данных: real — реальные, synthetic — синтетические, example — пример формата."""
    key = {"real": "real_badge", "synthetic": "synthetic", "example": "plaque_example"}[kind]
    cls = "real" if kind == "real" else "syn"
    shape = " ex" if kind == "example" else ""   # пример формата: своя форма плашки (пунктир), не только цвет
    return (f'<p class="origin-note plaque {cls}{shape}"><span class="badge {cls}">{html.escape(ctx.t(key))}</span> '
            f'{inline(ctx, note)}</p>')


def section(ctx: Ctx, title, body: str, cls: str = "", numbered: bool = False, badge: str | None = None,
            badge_cls: str = "syn") -> str:
    """Панель экрана. numbered — шаг расследования: номера идут подряд с единицы (правило номеров разделов)."""
    mark = ""
    if numbered:
        ctx.steps += 1
        mark = f'<span class="secnum">{ctx.steps}</span>'
    return f'<section class="panel {cls}">{mark}{h(ctx, 2, title, badge=badge, badge_cls=badge_cls)}{body}</section>'


# ---------- result tile flag of the design (replaces the old girih edge) ----------

FLAG_ICONS = {
    "result": '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 10"/>',
    "refusal": '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5"/><path d="M12 16.3v.2"/>',
    "alarm": '<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4.5"/><path d="M12 17.3v.2"/>',
}


def hero_flag(ctx: Ctx, kind: str, label: str | None = None) -> str:
    """Small line at the top of a result tile: an icon and the kind of result (or the given label)."""
    icon = FLAG_ICONS.get(kind, FLAG_ICONS["refusal"])
    text = label if label is not None else ctx.t("flag_" + kind)
    return (f'<p class="flag"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false">{icon}</svg>'
            f'{html.escape(text)}</p>')


# ---------- график: встроенный SVG ----------

CHART_W, CHART_H = 760, 300
PAD_L, PAD_R, PAD_T, PAD_B = 78, 150, 16, 34
TICK_CHAR = 8.4     # ширина знака подписи оси в единицах поля графика (13px); с запасом для любого шрифта
LABEL_CHAR = 7.6    # ширина знака подписи ряда (13px, пропорциональный шрифт, кириллица) — тоже с запасом
MAX_SERIES = 8      # в палитре восемь проверенных цветов; девятый ряд не рисуется, он остаётся в таблице
DIRECT_LABELS = 4   # до четырёх рядов подписываются у конца линии
LABEL_GAP = 18      # наименьшее расстояние между подписями рядов; сдвинутая подпись соединяется с линией выноской
LABEL_MAX = 30      # подпись длиннее не ставится у линии (поле справа отняло бы ширину графика): её несёт легенда


def line_chart(  # noqa: PLR0913, PLR0915 - one chart, size and colours set per screen by the design
        ctx: Ctx, periods: list[str], series: list[tuple[str, dict]], label: str, caption: str = "", *,
        size: tuple[int, int] = (0, 0), first: int = 0, legend: bool = True) -> str:
    """Линейный график. series: [(название, {период: Num})]; значение точки берётся из источника числа.

    Ось значений подписана наименьшим и наибольшим значением данных (оба — числа с источником), ось времени —
    первым, средним и последним периодом. Каждая точка — число с источником: подсказка и переход к «откуда».
    """
    series, chart_w, chart_h = series[:MAX_SERIES], size[0] or CHART_W, size[1] or CHART_H   # size: per screen
    values = [n.sources[0].value for _, pts in series for n in pts.values()]
    if not values or not periods:
        return ""
    lo_n = min((n for _, pts in series for n in pts.values()), key=lambda n: n.sources[0].value)
    hi_n = max((n for _, pts in series for n in pts.values()), key=lambda n: n.sources[0].value)
    lo, hi = lo_n.sources[0].value, hi_n.sources[0].value
    span = (hi - lo) or 1.0
    lo_y, hi_y = lo - 0.06 * span, hi + 0.06 * span
    # поле слева — по самой длинной подписи оси: подпись не обрезается
    longest = max(len(n.shown) + (1 if n.approx else 0) for n in (lo_n, hi_n))
    pad_l = max(PAD_L, 16 + round(longest * TICK_CHAR))
    # поле справа — по самой длинной подписи ряда у конца линии; без подписей — только запас под последнюю дату
    labelled = [t for t, pts in series if pts and not DIGITS & set(t) and len(t) <= LABEL_MAX] \
        if len(series) <= DIRECT_LABELS and legend else []   # without a legend the panel heading names the series
    pad_r = max([24] + [24 + round(len(t) * LABEL_CHAR) for t in labelled])
    w, hgt = chart_w - pad_l - pad_r, chart_h - PAD_T - PAD_B
    step = w / max(len(periods) - 1, 1)
    xs = {per: pad_l + i * step for i, per in enumerate(periods)}

    def y(val) -> float:
        return PAD_T + hgt * (1 - (val - lo_y) / (hi_y - lo_y))

    def attrs(n: Num) -> str:
        return origin_attrs(ctx, n)

    # role="group", а не "img": точки и подписи оси — нажимаемые элементы, программа чтения должна их видеть
    out = [(f'<svg class="chart" width="{chart_w}" height="{chart_h}" viewBox="0 0 {chart_w} {chart_h}" '
            f'role="group" aria-label="{html.escape(label)}">')]
    ticks = [hi_n] if hi == lo else [lo_n, hi_n]
    for n in ticks:
        yy = y(n.sources[0].value)
        out.append(f'<line class="grid" x1="{pad_l}" x2="{pad_l + w}" y1="{yy:.1f}" y2="{yy:.1f}"/>')
        out.append(f'<text class="num tick" x="{pad_l - 8}" y="{yy + 5:.1f}" text-anchor="end" tabindex="0" '
                   f'role="button" {attrs(n)}>'
                   f'{"≈" if n.approx else ""}{n.shown}</text>')
    out.append(f'<line class="axis" x1="{pad_l}" x2="{pad_l + w}" y1="{PAD_T + hgt}" y2="{PAD_T + hgt}"/>')
    marks = sorted({0, (len(periods) - 1) // 2, len(periods) - 1})
    for i in marks:
        anchor = "start" if i == 0 else ("end" if i == len(periods) - 1 and len(periods) > 1 else "middle")
        out.append(f'<text class="dt tick" x="{xs[periods[i]]:.1f}" y="{chart_h - 10}" text-anchor="{anchor}">'
                   f'{html.escape(periods[i])}</text>')
    ends = []
    # длинный ряд: видимая метка только у последней точки (линия несёт форму ряда), нажимаются все точки;
    # короткий ряд: метка у каждой точки, с кольцом цвета поверхности
    dense = max(len(pts) for _, pts in series) > 24
    for k, (title, pts) in enumerate(series):
        line = [(xs[per], y(pts[per].sources[0].value)) for per in periods if per in pts]
        if len(line) > 1:
            out.append(f'<polyline class="ln s{k + first}" pathLength="1" points="'
                       + " ".join(f"{a:.1f},{b:.1f}" for a, b in line) + '"/>')
        last = max((per for per in periods if per in pts), default=None)
        for per in periods:
            if per in pts:
                n = pts[per]
                cx, cy = xs[per], y(n.sources[0].value)
                if not dense or per == last:
                    out.append(f'<circle class="dot s{k + first}" r="4" cx="{cx:.1f}" cy="{cy:.1f}"/>')
                out.append(f'<circle class="num pt" cx="{cx:.1f}" cy="{cy:.1f}" r="{5 if dense else 10}" tabindex="0" '
                           f'role="button" {attrs(n)}>'
                           f'<title>{"≈" if n.approx else ""}{n.shown}</title></circle>')
        if line and title in labelled:
            ends.append([line[-1][1], k, title, line[-1]])
    ends.sort(key=lambda e: e[0])
    for i in range(1, len(ends)):                          # подписи не наезжают друг на друга
        ends[i][0] = max(ends[i][0], ends[i - 1][0] + LABEL_GAP)
    for yy, k, title, (lx, ly) in ends:
        if abs(yy - ly) > 3:                               # сдвинутая подпись: выноска к концу своей линии
            out.append(f'<line class="lead" x1="{lx + 6:.1f}" y1="{ly:.1f}" x2="{pad_l + w + 9:.1f}" y2="{yy:.1f}"/>')
        out.append(f'<text class="end" x="{pad_l + w + 12}" y="{yy + 5:.1f}">{html.escape(title)}</text>')
    out.append("</svg>")
    keys = "".join(f'<span class="lg"><span class="sw s{k + first}"></span>{inline(ctx, name(title))}</span>'
                   for k, (title, _) in enumerate(series))
    single = " single" if len(series) == 1 and ends else ""   # один ряд, подписанный у линии: рамка легенды не нужна
    note = f'<figcaption class="cap">{html.escape(caption)}</figcaption>' if caption else ""
    head = f'<div class="legend{single}">{keys}</div>' if legend else ""   # the design drops it on single-series panels
    return f'<figure class="fig">{head}{"".join(out)}{note}</figure>'


__all__ = ["Badge", "Code", "Ctx", "Date", "Ext", "Label", "Lit", "Masked", "Num", "Small", "Source", "Strong", "Text",
           "Tid", "h",
           "inline", "kv", "line_chart", "name", "number", "p", "plaque", "section", "spans", "strong", "table", "ul"]
