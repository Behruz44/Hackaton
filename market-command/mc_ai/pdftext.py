"""Text layer of a PDF, standard library only (scripts/check_isolation.py allows no PDF package).

    text = pdf_text(data)        # raises PdfTextError(code, message_ru)

Scope: the text layer of ordinary PDFs made by a browser, an office program or a PDF printer:
- streams without a filter or with /FlateDecode (zlib), including compressed object streams (/Type /ObjStm);
- text operators Tj, TJ, ', " inside BT..ET; new lines on T*, ', ", Td/TD/Tm with a vertical move;
- fonts with a /ToUnicode CMap (bfchar, bfrange; one- and two-byte codes), otherwise bytes as Latin-1.

Not supported, reported as an error code instead of wrong text:
- `not_pdf` (no %PDF header), `encrypted` (/Encrypt), `no_text_layer` (a scan: no text operators or only
  whitespace), `too_large` (over MAX_BYTES).
The extracted text is only a proposal source: every field still needs a verbatim quote from it, and the
specialist sees the text before confirming.
"""
from __future__ import annotations

import re
import zlib

MAX_BYTES = 20 * 1024 * 1024
_MAX_RANGE = 0xFFFF   # a bfrange wider than this is malformed and skipped

FontMap = tuple[dict[bytes, str], int]          # ToUnicode table and code width in bytes
Objects = dict[int, tuple[bytes, bytes | None]]  # object number -> (dictionary, decoded stream)


class PdfTextError(ValueError):
    """The PDF text cannot be read: `code` (machine) and `message_ru` (interface text)."""

    def __init__(self, code: str, message_ru: str) -> None:
        """Store the machine code and the interface message."""
        super().__init__(f"{code}: {message_ru}")
        self.code, self.message_ru = code, message_ru


_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")
_STREAM = re.compile(rb"stream\r?\n")


def _inflate(raw: bytes) -> bytes | None:
    try:
        return zlib.decompress(raw)
    except zlib.error:
        try:
            return zlib.decompressobj().decompress(raw)
        except zlib.error:
            return None


def _objects(data: bytes) -> Objects:
    """{object number: (dictionary bytes, decoded stream or None)} for top-level and object-stream objects."""
    objs: Objects = {}
    starts = list(_OBJ.finditer(data))
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(data)
        body = data[m.end():end]
        cut = body.find(b"endobj")
        body = body[:cut] if cut >= 0 else body
        sm = _STREAM.search(body)
        if sm:
            head = body[:sm.start()]
            raw = body[sm.end():]
            e = raw.rfind(b"endstream")
            raw = raw[:e] if e >= 0 else raw
            raw = raw.rstrip(b"\r\n")
            if b"/FlateDecode" in head:
                stream = _inflate(raw)
            elif b"/Filter" in head:
                stream = None            # other filters (images, LZW...) are not text
            else:
                stream = raw
            objs[int(m.group(1))] = (head, stream)
        else:
            objs[int(m.group(1))] = (body, None)
    for head, stream in list(objs.values()):
        if stream is not None and re.search(rb"/Type\s*/ObjStm", head):
            n = re.search(rb"/N\s+(\d+)", head)
            first = re.search(rb"/First\s+(\d+)", head)
            if not (n and first):
                continue
            nums = [int(x) for x in stream[:int(first.group(1))].split()]
            pairs = list(zip(nums[0::2], nums[1::2], strict=False))[:int(n.group(1))]
            base = int(first.group(1))
            for k, (num, off) in enumerate(pairs):
                stop = base + pairs[k + 1][1] if k + 1 < len(pairs) else len(stream)
                objs.setdefault(num, (stream[base + off:stop], None))
    return objs


# ---------- ToUnicode CMaps

def _hex(b: bytes) -> bytes:
    return bytes.fromhex(re.sub(rb"\s", b"", b).decode("ascii") + ("0" if len(re.sub(rb"\s", b"", b)) % 2 else ""))


def _utf16(b: bytes) -> str:
    try:
        return b.decode("utf-16-be")
    except UnicodeDecodeError:
        return ""


def _cmap(stream: bytes) -> tuple[dict[bytes, str], int]:
    """bfchar/bfrange of a ToUnicode CMap -> ({code bytes: text}, code width in bytes)."""
    table: dict[bytes, str] = {}
    width = 1
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", stream, re.DOTALL):
        for src, dst in re.findall(rb"<([0-9A-Fa-f\s]+)>\s*<([0-9A-Fa-f\s]*)>", block):
            table[_hex(src)] = _utf16(_hex(dst))
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", stream, re.DOTALL):
        for lo, hi, rest in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f\s]*>|\[[^\]]*\])", block):
            a, b = _hex(lo), _hex(hi)
            w = len(a)
            ia, ib = int.from_bytes(a, "big"), int.from_bytes(b, "big")
            if ib - ia > _MAX_RANGE:
                continue
            if rest.startswith(b"["):
                dsts = re.findall(rb"<([0-9A-Fa-f\s]*)>", rest)
                for k, d in enumerate(dsts[:ib - ia + 1]):
                    table[(ia + k).to_bytes(w, "big")] = _utf16(_hex(d))
            else:
                d = _hex(rest[1:-1])
                start = int.from_bytes(d, "big")
                for k in range(ib - ia + 1):
                    table[(ia + k).to_bytes(w, "big")] = _utf16((start + k).to_bytes(max(len(d), 2), "big"))
    if table:
        width = max(len(k) for k in table)
    return table, width


def _fonts(objs: Objects) -> dict[bytes, FontMap | None]:
    """Font resource name (/F1) -> ToUnicode map, from every /Font resource dictionary in the file."""
    cmaps: dict[int, FontMap | None] = {}

    def font_map(num: int) -> FontMap | None:
        if num in cmaps:
            return cmaps[num]
        head = objs.get(num, (b"", None))[0]
        tu = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R", head)
        stream = objs.get(int(tu.group(1)), (b"", None))[1] if tu else None
        cmaps[num] = _cmap(stream) if stream else None
        return cmaps[num]

    out: dict[bytes, FontMap | None] = {}
    font_dicts = [m.group(1) for head, _s in objs.values()
                  for m in re.finditer(rb"/Font\s*(<<.*?>>|\d+\s+\d+\s+R)", head, re.DOTALL)]
    for fd in font_dicts:
        ref = re.fullmatch(rb"(\d+)\s+\d+\s+R", fd.strip())
        body = objs.get(int(ref.group(1)), (b"", None))[0] if ref else fd
        for name, num in re.findall(rb"/([^\s/<>\[\]()]+)\s+(\d+)\s+\d+\s+R", body):
            out[name] = font_map(int(num))
    return out


# ---------- content streams

_TOKEN = re.compile(rb"\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>|\[|\]|/[^\s/<>\[\]()]+|[^\s/<>\[\]()]+", re.DOTALL)
_ESC = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\"}


def _literal(tok: bytes) -> bytes:
    s, out, i = tok[1:-1], bytearray(), 0
    while i < len(s):
        c = s[i:i + 1]
        if c == b"\\" and i + 1 < len(s):
            n = s[i + 1:i + 2]
            if n in _ESC:
                out += _ESC[n]
                i += 2
                continue
            oc = re.match(rb"[0-7]{1,3}", s[i + 1:i + 4])
            if oc:
                out.append(int(oc.group(0), 8) & 0xFF)
                i += 1 + len(oc.group(0))
                continue
            if n in (b"\n", b"\r"):
                i += 2
                continue
            i += 1
            continue
        out += c
        i += 1
    return bytes(out)


def _string(tok: bytes) -> bytes:
    return _hex(tok[1:-1]) if tok.startswith(b"<") else _literal(tok)


def _decode(b: bytes, font: FontMap | None) -> str:
    if not font:
        return b.decode("latin-1")
    table, width = font
    out, i = [], 0
    while i < len(b):
        for w in (width, 1, 2) if width != 1 else (1,):
            chunk = b[i:i + w]
            if chunk in table:
                out.append(table[chunk])
                i += w
                break
        else:
            i += width
    return "".join(out)


_NUMBER = re.compile(rb"[-+]?\d*\.?\d+")
_TJ_SPACE = -180      # a TJ kern below this (thousandths of a text unit) is a word gap
_WORD_GAP = 1.5       # a horizontal Td wider than this many font sizes is a gap between words or columns
_SAME_LINE = 0.5      # a Tm with a vertical move within this many units stays on the same line
_TD_ARGS, _TM_ARGS = 2, 6

Operand = bytes | list[bytes]


def _num(op: Operand) -> float | None:
    if isinstance(op, bytes) and _NUMBER.fullmatch(op):
        return float(op)
    return None


class _TextState:
    """Text of one content stream: operators are applied in order, lines are collected."""

    def __init__(self, fonts: dict[bytes, FontMap | None]) -> None:
        self.fonts = fonts
        self.lines: list[str] = []
        self.cur: list[str] = []
        self.font: FontMap | None = None
        self.size = 12.0
        self.last_y: float | None = None

    def newline(self) -> None:
        if self.cur:
            self.lines.append("".join(self.cur))
        self.cur = []

    def space(self) -> None:
        if self.cur and not self.cur[-1].endswith(" "):
            self.cur.append(" ")

    def show(self, op: Operand) -> None:
        if isinstance(op, bytes) and op[:1] in (b"(", b"<"):
            self.cur.append(_decode(_string(op), self.font))

    def apply(self, op: bytes, stack: list[Operand]) -> None:
        if op == b"Tf" and len(stack) >= _TD_ARGS:
            name = stack[-2]
            self.font = self.fonts.get(name[1:]) if isinstance(name, bytes) else None
            self.size = abs(_num(stack[-1]) or 0) or self.size
        elif op == b"Tj" and stack:
            self.show(stack[-1])
        elif op in (b"'", b'"') and stack:
            self.newline()
            self.show(stack[-1])
        elif op == b"TJ" and stack and isinstance(stack[-1], list):
            self.show_array(stack[-1])
        elif op in (b"T*", b"ET"):
            self.newline()
        elif op in (b"Td", b"TD") and len(stack) >= _TD_ARGS:
            self.move(_num(stack[-2]), _num(stack[-1]))
        elif op == b"Tm" and len(stack) >= _TM_ARGS:
            y = _num(stack[-1])
            if self.last_y is not None and y is not None and abs(y - self.last_y) > _SAME_LINE:
                self.newline()
            self.last_y = y

    def show_array(self, items: list[bytes]) -> None:
        for el in items:
            kern = _num(el)
            if kern is None:
                self.show(el)
            elif kern < _TJ_SPACE:
                self.space()

    def move(self, tx: float | None, ty: float | None) -> None:
        if ty:
            self.newline()
        elif tx is not None and tx > _WORD_GAP * self.size:
            self.space()   # per-glyph positioning (browsers) moves by less than a font size: no space


def _content_text(stream: bytes, fonts: dict[bytes, FontMap | None]) -> str:
    state = _TextState(fonts)
    stack: list[Operand] = []
    in_array: list[bytes] | None = None
    for m in _TOKEN.finditer(stream):
        tok = m.group(0)
        if tok == b"[":
            in_array = []
        elif tok == b"]":
            stack.append(in_array or [])
            in_array = None
        elif in_array is not None:
            in_array.append(tok)
        elif tok[:1] in (b"(", b"<", b"/") or _NUMBER.fullmatch(tok):
            stack.append(tok)
        else:
            state.apply(tok, stack)
            if tok != b"BT":
                stack = []
    state.newline()
    return "\n".join(state.lines)


def _page_contents(objs: Objects) -> list[bytes]:
    """Content streams in page order (pages in object order; /Contents single ref or array)."""
    out = []
    for num in sorted(objs):
        head = objs[num][0]
        if not re.search(rb"/Type\s*/Page\b", head):
            continue
        m = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", head)
        if not m:
            continue
        for ref in re.findall(rb"(\d+)\s+\d+\s+R", m.group(1)):
            s = objs.get(int(ref), (b"", None))[1]
            if s:
                out.append(s)
    return out


def pdf_text(data: bytes) -> str:
    """Return the text layer of a PDF; raise PdfTextError with a code when it cannot be read."""
    if len(data) > MAX_BYTES:
        msg = "too_large"
        raise PdfTextError(msg, f"PDF больше {MAX_BYTES // (1024 * 1024)} МБ")
    if data.lstrip()[:5] != b"%PDF-":
        msg = "not_pdf"
        raise PdfTextError(msg, "файл не PDF")
    if re.search(rb"/Encrypt\s+\d+\s+\d+\s+R", data) or b"/Encrypt <<" in data:
        msg = "encrypted"
        raise PdfTextError(msg, "PDF зашифрован, текст не читается")
    objs = _objects(data)
    fonts = _fonts(objs)
    pages = [_content_text(s, fonts) for s in _page_contents(objs)]
    text = "\n\n".join(p for p in pages if p.strip())
    text = re.sub(r"[ \t]+\n", "\n", text)
    if not re.search(r"\w", text):
        msg = "no_text_layer"
        raise PdfTextError(msg, "в PDF нет текстового слоя (похоже на скан): введите текст вручную")
    return text
