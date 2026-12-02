"""Модель документа отчёта и два вывода: Markdown и самодостаточный HTML.

Главное свойство модели: число может появиться в документе только как Num со ссылкой на запись пакета.
Шаблонный текст (Text) с цифрой не создаётся — конструктор бросает ошибку. Текст записей потоков проходит
через rich(): каждое число в нём либо сопоставляется со значением расчёта или наблюдения из основания
записи и заменяется этим значением с идентификатором, либо скрывается пометкой.
"""
from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, localcontext

SIGNIFICANT = 6                      # значащих цифр при показе нецелого значения
MASK = "⟨число не из реестра⟩"
MASK_DATE = "⟨дата не из пакета⟩"
LABELS = ("AI-14", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "S1", "N1",
          "W1", "W2", "W3", "W4", "W5", "W6", "W7", "W8", "W9", "t0", "t1", "RP", "C1", "S2")
DIGIT = re.compile(r"\d")
NOT_BEFORE_SIGN = "])⟩`"
TOKEN = re.compile(
    r"(?P<ts>(?<![0-9A-Za-z_])\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z(?![0-9A-Za-z_]))"
    r"|(?P<day>(?<![0-9A-Za-z_])\d{4}-\d{2}-\d{2}(?![0-9A-Za-z_]))"
    r"|(?P<month>(?<![0-9A-Za-z_])\d{4}-\d{2}(?![0-9A-Za-z_]|-\d))"       # месяц ГГГГ-ММ: правило T3
    r"|(?P<label>(?<![\w-])(?:" + "|".join(re.escape(x) for x in LABELS) + r")(?![\w-]))"   # закрытый список T5
    r"|(?P<word>(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)"   # слово_с_подчёркиванием
    r"|(?P<ver>(?<![\w.])\d+(?:\.\d+){2,}(?![\w.]))"                       # версия вида 0.2.0
    r"|(?P<num>\d+(?:[.,]\d+)?)")
CODE_OK = re.compile(r"[^\s`|\\]+")


# ---------- строчные элементы ----------

@dataclass(frozen=True)
class Source:
    """Источник числа: запись и поле. field: value | output.value | params.<имя>."""
    id: str
    field: str
    value: object

    @property
    def tag(self) -> str:
        return f"{self.id}:{self.field[7:]}" if self.field.startswith("params.") else self.id


@dataclass(frozen=True)
class Text:
    s: str

    def __post_init__(self):
        if DIGIT.search(self.s):
            raise ValueError(f"цифра в тексте без источника: {self.s!r}")


@dataclass(frozen=True)
class Code:
    s: str

    def __post_init__(self):
        if not CODE_OK.fullmatch(self.s):
            raise ValueError(f"строка не годится для кода: {self.s!r}")


@dataclass(frozen=True)
class Num:
    shown: str
    approx: bool
    sources: tuple


@dataclass(frozen=True)
class Date:
    s: str


@dataclass(frozen=True)
class Label:
    s: str

    def __post_init__(self):
        if self.s not in LABELS:
            raise ValueError(f"обозначение вне закрытого списка: {self.s!r}")


@dataclass(frozen=True)
class Masked:
    token: str
    owner: str
    field: str
    kind: str = "number"


@dataclass(frozen=True)
class Strong:
    spans: tuple


@dataclass(frozen=True)
class Badge:
    s: str

    def __post_init__(self):
        if DIGIT.search(self.s):
            raise ValueError("цифра в пометке")


def spans(*parts) -> list:
    """Собирает строку из частей: str -> Text, списки раскрываются, None пропускается."""
    out: list = []
    for p in parts:
        if p is None:
            continue
        if isinstance(p, str):
            out.append(Text(p))
        elif isinstance(p, (list, tuple)):
            out += spans(*p)
        else:
            out.append(p)
    return out


def strong(*parts) -> Strong:
    return Strong(tuple(spans(*parts)))


def joined(items: list, sep: str = ", ") -> list:
    """Список строк-элементов через разделитель."""
    out: list = []
    for i, item in enumerate(items):
        if i:
            out.append(Text(sep))
        out += spans(item)
    return out


# ---------- блоки ----------

@dataclass
class Heading:
    level: int
    spans: list
    number: str | None = None
    anchor: str | None = None
    badge: str | None = None


@dataclass
class Para:
    spans: list
    cls: str = ""


@dataclass
class Node:
    spans: list
    children: list = field(default_factory=list)


@dataclass
class Bullets:
    nodes: list
    collapsible: bool = False


@dataclass
class Table:
    header: list
    rows: list
    anchors: list | None = None


@dataclass
class Card:
    cls: str
    blocks: list


# ---------- числа ----------

def to_decimal(v) -> Decimal:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise TypeError(f"не число: {v!r}")
    return Decimal(v) if isinstance(v, int) else Decimal(repr(v))


def fmt_number(v, decimals: int | None = None) -> tuple[str, bool]:
    """Показ значения записи без пересчёта. Возвращает (текст, округлено ли).

    decimals=None: целое — как есть, нецелое — не больше SIGNIFICANT значащих цифр, целая часть не округляется.
    decimals=k: ровно k знаков после запятой. Десятичный разделитель — запятая, минус — «−».
    """
    with localcontext() as ctx:
        ctx.prec = 80
        d = to_decimal(v)
        if decimals is not None:
            q = d.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_EVEN)
        elif d == d.to_integral_value():
            q = d.to_integral_value()
        else:
            n = d.normalize()
            if len(n.as_tuple().digits) > SIGNIFICANT:  # целая часть не округляется: разряд не левее единиц
                n = n.quantize(Decimal(1).scaleb(min(0, n.adjusted() - SIGNIFICANT + 1)), rounding=ROUND_HALF_EVEN)
            q = n.normalize()
        text = format(q, "f")
        if q == 0:
            text = text.lstrip("-")
        return text.replace("-", "−").replace(".", ","), q != d


def num(source: Source, decimals: int | None = None) -> Num:
    shown, approx = fmt_number(source.value, decimals)
    return Num(shown, approx, (source,))


def match_token(token: str, candidates: list) -> Num | None:
    """Сопоставляет число из текста записи со значениями записей-кандидатов.

    Точное равенство принимается; совпадение с округлением — только если в числе не меньше трёх значащих
    цифр. Однозначные целые не сопоставляются вовсе: совпадение с малым числом слишком вероятно случайно.
    Показанное значение берётся из записи, а не из текста.
    """
    norm = token.replace("−", "-").replace(",", ".")
    whole = norm.lstrip("-").split(".")[0]
    if len(whole) > 1 and whole.startswith("0"):
        return None
    with localcontext() as ctx:
        ctx.prec = 80
        t = Decimal(norm)
        decimals = len(norm.split(".")[1]) if "." in norm else 0
        if decimals == 0 and abs(t) < 10:
            return None
        half = Decimal(5).scaleb(-decimals - 1)
        found = [s for s in candidates if to_decimal(s.value) == t]
        if not found and len(t.as_tuple().digits) >= 3 and t != 0:
            found = [s for s in candidates if abs(to_decimal(s.value) - t) <= half]
        if not found:
            return None
        shown, _ = fmt_number(found[0].value, decimals)
        s = Decimal(shown.replace("−", "-").replace(",", "."))
        found = [x for x in found if abs(to_decimal(x.value) - s) <= half]
        return Num(shown, any(to_decimal(x.value) != s for x in found), tuple(found))


# ---------- текст записей ----------

def rich(text: str, candidates: list, known_ids: set, known_dates: set, owner: str, fld: str) -> list:
    """Переводит свободный текст записи в строчные элементы без непрослеженных чисел."""
    out: list = []
    pos = 0

    def plain(piece: str):
        if piece:
            out.append(Text(piece))

    for m in TOKEN.finditer(text):
        start = m.start()
        if m.lastgroup in ("ts", "day", "month"):
            plain(text[pos:start])
            out.append(Date(m.group()) if m.group() in known_dates else Masked(m.group(), owner, fld, "date"))
        elif m.lastgroup == "label":
            plain(text[pos:start])
            out.append(Label(m.group()))
        elif m.lastgroup in ("word", "ver"):
            plain(text[pos:start])
            token = m.group()
            if token in known_ids and CODE_OK.fullmatch(token):
                out.append(Code(token))  # значение поля-идентификатора пакета, например его версия
            else:  # не идентификатор пакета: цифры внутри скрываются по общему правилу
                out += rich_digits(token, owner, fld)
        else:
            token = m.group()
            if start > pos and text[start - 1] in "-−":
                before = text[start - 2] if start >= 2 else ""
                if not (before.isalnum() or (before and before in NOT_BEFORE_SIGN)):
                    start -= 1
                    token = "−" + token
            plain(text[pos:start])
            out.append(match_token(token, candidates) or Masked(token, owner, fld))
        pos = m.end()
    plain(text[pos:])
    return out


def rich_digits(text: str, owner: str, fld: str) -> list:
    out: list = []
    pos = 0
    for m in DIGIT.finditer(text):
        if m.start() > pos:
            out.append(Text(text[pos:m.start()]))
        if not (out and isinstance(out[-1], Masked)):
            out.append(Masked(text, owner, fld))
        pos = m.end()
    if pos < len(text):
        out.append(Text(text[pos:]))
    return out


def walk(blocks):
    """Все строчные элементы документа в порядке вывода (Strong раскрывается)."""
    def of_spans(items):
        for s in items:
            if isinstance(s, Strong):
                yield from of_spans(s.spans)
            else:
                yield s

    def of_nodes(nodes):
        for n in nodes:
            yield from of_spans(n.spans)
            yield from of_nodes(n.children)

    for b in blocks:
        if isinstance(b, (Heading, Para)):
            yield from of_spans(b.spans)
        elif isinstance(b, Bullets):
            yield from of_nodes(b.nodes)
        elif isinstance(b, Table):
            for cell in b.header:
                yield from of_spans(cell)
            for row in b.rows:
                for cell in row:
                    yield from of_spans(cell)
        elif isinstance(b, Card):
            yield from walk(b.blocks)


# ---------- Markdown ----------

MD_ESCAPE = re.compile(r"([\\`*_\[\]<>|#~&])")


def md_text(s: str) -> str:
    return MD_ESCAPE.sub(r"\\\1", re.sub(r"\s+", " ", s))


def md_inline(items) -> str:
    out = []
    for s in items:
        if isinstance(s, Text):
            out.append(md_text(s.s))
        elif isinstance(s, Code):
            out.append(f"`{s.s}`")
        elif isinstance(s, Num):
            if out and out[-1].endswith("≈"):  # знак из текста записи не должен читаться как пометка округления
                out.append(" ")
            out.append(("≈" if s.approx else "") + s.shown + " [" + "; ".join(x.tag for x in s.sources) + "]")
        elif isinstance(s, (Date, Label)):
            out.append(s.s)
        elif isinstance(s, Masked):
            out.append(MASK_DATE if s.kind == "date" else MASK)
        elif isinstance(s, Strong):
            out.append("**" + md_inline(s.spans).strip() + "**")
        elif isinstance(s, Badge):
            out.append(f"**{s.s}**")
        else:
            raise TypeError(f"неизвестный элемент: {s!r}")
    return "".join(out)


def render_markdown(blocks) -> str:
    lines: list[str] = []

    def nodes(items, depth):
        for n in items:
            lines.append("  " * depth + "- " + md_inline(n.spans).strip())
            nodes(n.children, depth + 1)

    def emit(items):
        for b in items:
            if isinstance(b, Heading):
                number = f"{b.number}. " if b.number else ""
                badge = f" · **{b.badge}**" if b.badge else ""
                lines.append("#" * b.level + " " + number + md_inline(b.spans).strip() + badge)
            elif isinstance(b, Para):
                prefix = "> " if b.cls else ""
                lines.append(prefix + md_inline(b.spans).strip())
            elif isinstance(b, Bullets):
                nodes(b.nodes, 0)
            elif isinstance(b, Table):
                lines.append("| " + " | ".join(md_inline(c).strip() for c in b.header) + " |")
                lines.append("|" + " --- |" * len(b.header))
                for row in b.rows:
                    lines.append("| " + " | ".join(md_inline(c).strip() or "—" for c in row) + " |")
            elif isinstance(b, Card):
                emit(b.blocks)
                continue
            else:
                raise TypeError(f"неизвестный блок: {b!r}")
            lines.append("")

    emit(blocks)
    return "\n".join(lines).rstrip("\n") + "\n"


# ---------- HTML ----------

CSS = """
:root { color-scheme: light dark; --fg: #1b1f24; --bg: #ffffff; --muted: #5b6470; --line: #d5dae0;
  --card: #f7f8fa; --ok: #1f7a4d; --warn: #9a6200; --alarm: #b3261e; --syn: #7a3db8; --code: #eef0f3; }
@media (prefers-color-scheme: dark) { :root { --fg: #e6e9ed; --bg: #14171b; --muted: #9aa4b0; --line: #333a43;
  --card: #1c2026; --ok: #5fd39a; --warn: #f0b95a; --alarm: #ff8a80; --syn: #c9a2f5; --code: #262b33; } }
* { box-sizing: border-box; }
body { margin: 0 auto; padding: 24px 20px 64px; max-width: 1040px; color: var(--fg); background: var(--bg);
  font: 15px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
h1 { font-size: 26px; line-height: 1.25; margin: 0 0 12px; }
h2 { font-size: 20px; margin: 36px 0 10px; padding-top: 14px; border-top: 2px solid var(--line); }
h3 { font-size: 16px; margin: 20px 0 8px; }
p { margin: 8px 0; }
ul { margin: 6px 0; padding-left: 22px; }
li { margin: 3px 0; }
code { font: 13px/1.4 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; background: var(--code);
  padding: 1px 4px; border-radius: 4px; overflow-wrap: break-word; }
a { color: inherit; text-decoration: none; }
a:hover code, a.src:hover { text-decoration: underline; }
table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 14px; }
.scroll { overflow-x: auto; }
th, td { border: 1px solid var(--line); padding: 6px 8px; text-align: left; vertical-align: top; }
th { background: var(--card); font-weight: 600; }
tr:target, li:target { outline: 2px solid var(--syn); }
.num { font-weight: 700; font-variant-numeric: tabular-nums; white-space: nowrap; }
.src { font: 11px/1 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: var(--muted);
  border: 1px solid var(--line); border-radius: 8px; padding: 1px 5px; margin-left: 4px; }
.mask { color: var(--muted); font-style: italic; }
.badge { display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .06em; color: #fff;
  background: var(--syn); border-radius: 4px; padding: 2px 7px; margin-left: 8px; vertical-align: middle; }
.banner { border: 2px solid var(--syn); border-radius: 8px; padding: 10px 14px; background: var(--card); }
.note { color: var(--muted); border-left: 3px solid var(--line); padding-left: 12px; }
.card { border: 1px solid var(--line); border-left-width: 6px; border-radius: 8px; padding: 4px 16px 12px;
  margin: 16px 0; background: var(--card); }
.card.result { border-left-color: var(--ok); }
.card.refusal { border-left-color: var(--warn); }
.card.alarm { border-left-color: var(--alarm); }
.card.superseded { opacity: .75; }
details { margin: 4px 0; }
summary { cursor: pointer; }
details > ul { margin-top: 2px; }
time { white-space: nowrap; }
@media print { body { max-width: none; } .card { break-inside: avoid; } }
"""


def breakable(s: str) -> str:
    """Идентификатор с допустимыми местами переноса после «_» и «/»: длинные коды не распирают таблицы."""
    return html.escape(s).replace("_", "_<wbr>").replace("/", "/<wbr>")


def html_inline(items, anchors: set) -> str:
    out = []
    for s in items:
        if isinstance(s, Text):
            out.append(html.escape(s.s))
        elif isinstance(s, Code):
            code = f"<code>{breakable(s.s)}</code>"
            out.append(f'<a href="#rec-{html.escape(s.s)}">{code}</a>' if s.s in anchors else code)
        elif isinstance(s, Num):
            tags = ";".join(x.tag for x in s.sources)
            out.append(f'<span class="num" data-src="{html.escape(tags)}">{"≈" if s.approx else ""}{s.shown}</span>')
            for x in s.sources:
                target = f' href="#rec-{html.escape(x.id)}"' if x.id in anchors else ""
                out.append(f'<a class="src"{target}>{breakable(x.tag)}</a>')
        elif isinstance(s, Date):
            out.append(f"<time>{html.escape(s.s)}</time>")
        elif isinstance(s, Label):
            out.append(f'<span class="lbl">{html.escape(s.s)}</span>')
        elif isinstance(s, Masked):
            out.append(f'<span class="mask">{MASK_DATE if s.kind == "date" else MASK}</span>')
        elif isinstance(s, Strong):
            out.append("<strong>" + html_inline(s.spans, anchors) + "</strong>")
        elif isinstance(s, Badge):
            out.append(f'<span class="badge">{html.escape(s.s)}</span>')
        else:
            raise TypeError(f"неизвестный элемент: {s!r}")
    return "".join(out)


def render_html(blocks, title: str) -> str:
    """Один файл без внешних ресурсов и без скриптов: стили встроены, ссылки только внутри документа."""
    anchors: set = set()

    def collect(items):
        for b in items:
            if isinstance(b, Table) and b.anchors:
                anchors.update(a for a in b.anchors if a)
            elif isinstance(b, Card):
                collect(b.blocks)

    collect(blocks)
    out: list[str] = []

    def nodes(items, collapsible):
        out.append("<ul>")
        for n in items:
            body = html_inline(n.spans, anchors)
            if n.children and collapsible:
                out.append(f"<li><details><summary>{body}</summary>")
                nodes(n.children, collapsible)
                out.append("</details></li>")
            else:
                out.append(f"<li>{body}")
                if n.children:
                    nodes(n.children, collapsible)
                out.append("</li>")
        out.append("</ul>")

    def emit(items):
        for b in items:
            if isinstance(b, Heading):
                number = f'<span class="secnum">{b.number}.</span> ' if b.number else ""
                badge = f'<span class="badge">{html.escape(b.badge)}</span>' if b.badge else ""
                ident = f' id="{html.escape(b.anchor)}"' if b.anchor else ""
                out.append(f"<h{b.level}{ident}>{number}{html_inline(b.spans, anchors)}{badge}</h{b.level}>")
            elif isinstance(b, Para):
                cls = f' class="{b.cls}"' if b.cls else ""
                out.append(f"<p{cls}>{html_inline(b.spans, anchors)}</p>")
            elif isinstance(b, Bullets):
                nodes(b.nodes, b.collapsible)
            elif isinstance(b, Table):
                out.append('<div class="scroll"><table><thead><tr>')
                out.extend(f"<th>{html_inline(c, anchors)}</th>" for c in b.header)
                out.append("</tr></thead><tbody>")
                for i, row in enumerate(b.rows):
                    anchor = b.anchors[i] if b.anchors else None
                    out.append(f'<tr id="rec-{html.escape(anchor)}">' if anchor else "<tr>")
                    out.extend(f"<td>{html_inline(c, anchors) or '—'}</td>" for c in row)
                    out.append("</tr>")
                out.append("</tbody></table></div>")
            elif isinstance(b, Card):
                out.append(f'<section class="card {html.escape(b.cls)}">')
                emit(b.blocks)
                out.append("</section>")
            else:
                raise TypeError(f"неизвестный блок: {b!r}")

    emit(blocks)
    head = ('<!DOCTYPE html>\n<html lang="ru">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{html.escape(title)}</title>\n<style>{CSS}</style>\n</head>\n<body>\n")
    return head + "\n".join(out) + "\n</body>\n</html>\n"
