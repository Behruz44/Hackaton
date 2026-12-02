"""Проверка прослеживаемости чисел отчёта.

    python -m mc_report.trace_check <каталог отчёта> <bundle.json> [--json <файл результата>]

Разбирает report.md, находит все числа и подтверждает, что каждое сопоставлено с идентификатором расчёта
или наблюдения из пакета и совпадает со значением записи с учётом показанного округления. Правила разбора
и исключений (идентификаторы, даты, номера разделов, обозначения) описаны в mc_report/TRACE.md.

Дополнительно сверяет trace.json и report.html с report.md, если они лежат в каталоге отчёта.

Модуль не импортирует генератор отчёта: это отдельный разбор готового текста.
Код возврата: 0 — нарушений не найдено на проверенных правилах; 1 — есть нарушения; 2 — нет входных файлов.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from decimal import Decimal, localcontext
from html.parser import HTMLParser
from pathlib import Path

LABELS = ("AI-14", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "S1", "N1",
          "W1", "W2", "W3", "W4", "W5", "W6", "W7", "W8", "W9", "t0", "t1", "RP", "C1", "S2")
TS = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"
DAY = r"\d{4}-\d{2}-\d{2}"
MONTH = r"\d{4}-\d{2}(?!-\d)"   # месяц периода наблюдения: правило T3
DATE_RE = re.compile(rf"(?<![0-9A-Za-z_])(?:{TS}|{DAY}|{MONTH})(?![0-9A-Za-z_])")
DATE_FULL = re.compile(rf"(?:{TS}|{DAY})")
SRC = r"(?:obs|calc)_[a-z0-9_]{1,60}(?::[a-z0-9_]{1,60})?"
SRC_FULL = re.compile(SRC)
TAGGED_RE = re.compile(rf"(?P<approx>≈)?(?P<sign>[−-])?(?P<num>\d+(?:,\d+)?) \[(?P<src>{SRC}(?:; {SRC})*)\]")
LABEL_RE = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(x) for x in LABELS) + r")(?![\w-])")
HEADING_RE = re.compile(r"^(#{1,6}) (\d+(?:\.\d+)*)\. ")
NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
DIGIT = re.compile(r"\d")
PLAIN_NUMBER = re.compile(r"[−-]?\d+(?:[.,]\d+)?")  # фрагмент, целиком являющийся числом, — не идентификатор
# Экранированные в Markdown [ ] ` заменяются служебными знаками: они не образуют ни тега, ни кода,
# но для правила знака числа остаются теми же знаками, что и в исходном тексте.
HIDDEN = {"[": "\x01", "]": "\x02", "`": "\x03"}
NOT_BEFORE_SIGN = "])⟩`\x02\x03"  # после этих знаков и после буквы или цифры «−» и «-» — не знак числа


# ---------- что считается идентификатором и датой пакета ----------

def is_identifier(text: str, ids: set[str]) -> bool:
    """Фрагмент кода — идентификатор пакета: значение поля-идентификатора, не являющееся просто числом."""
    return text in ids and not PLAIN_NUMBER.fullmatch(text)


def identifier_strings(bundle: dict) -> set[str]:
    """Строковые значения полей-идентификаторов пакета (перечень полей — TRACE.md, правило T2)."""
    out: set[str] = set()

    def add(*values):
        for v in values:
            if isinstance(v, str) and v:
                out.add(v)
            elif isinstance(v, (list, tuple)):
                add(*v)

    add(bundle.get("schema_version"))
    case = bundle.get("case") or {}
    add(case.get("id"), (case.get("market_object") or {}).get("regions"))
    for q in case.get("questions", []):
        add(q["id"])
        for a in q["answers"]:
            add(a["label"], a["hypothesis_ids"])
    for f in case.get("declared_families", []):
        add(f["id"])
    for r in bundle.get("records", []):
        t = r.get("type")
        add(r.get("id"), r.get("content_hash"))
        if t == "observation":
            add(r["variable"], r["entity"]["region"], r["source"]["name"], r["source"]["ref"],
                r["availability_basis"], r["method"], r["raw_ref"]["sha256"], r["raw_ref"]["locator"],
                r["epistemic_status"], r["supersedes"], (r["uncertainty"] or {}).get("kind"))
        elif t == "calculation":
            add(r["function"]["name"], r["function"]["version"], r["inputs"], list(r["params"]))
        elif t == "evidence":
            add(r["items"], r["coverage"]["regions"], r["provenance"]["independence_group"],
                r["provenance"]["attestation"])
        elif t == "claim":
            add(r["claim_type"], r["calculation_id"], r["evidence_ids"], r["hypothesis_ids"],
                r["epistemic_status"], r["stated_by"]["kind"], [x["id"] for x in r["readings"]])
            if r["formal"] is not None:
                add(r["formal"]["metric"], r["formal"]["operator"])
        elif t == "hypothesis":
            add(r["mechanism"], r["model_family_ids"], r["state"])
            for imp in r["implications"]:
                add(imp["variable"], imp["predicted"], imp["derived_by"])
            if r["eliminated_by"] is not None:
                add(r["eliminated_by"]["observation_ids"])
            joint = r.get("joint_implications")          # контракты 0.3.0: совместные исходы гипотезы
            if isinstance(joint, dict):
                add(joint.get("variables"), joint.get("derived_by"))
        elif t == "measurement":
            add(r["variable"], r["availability"], r["resolution"]["type"], r["resolution"]["outcomes"],
                r["status"], r["result_observation_ids"], r.get("indicator"))   # indicator — контракты 0.3.0
            for d in r["discriminates"]:
                add(d["pair"], d["separable"])
            if r["selection_basis"] is not None:
                add(r["selection_basis"]["rule"], r["selection_basis"]["alternatives"])
            if r["outcome"] is not None:
                add(r["outcome"]["calculation_id"], r["outcome"]["labels"])
        elif t == "verdict":
            add(r["subject"]["type"], r["subject"]["id"], r["status"], r["answer"], list(r["axes"]),
                [a["result"] for a in r["axes"].values()], r["error_control"]["method"],
                r["computed_by"]["engine"], r["computed_by"]["version"], r["calculation_ids"],
                r["evidence_ids"], r["measurements_that_would_identify"], r["data_basis"], r["supersedes"])
            for p in r["error_control"]["preconditions"]:
                add(p["name"], p["status"], p["evidence_ref"])
            if r["what_would_suffice"] is not None:
                add(r["what_would_suffice"]["measurement_ids"], r["what_would_suffice"]["required_n_calculation_id"])
    for j in bundle.get("journal", []):
        add(j["id"], j["action"], j["refs"], j["stop_condition"], j["prev_hash"], j["entry_hash"],
            j["actor"]["kind"], j["actor"]["name"])
    return out


def date_strings(bundle) -> set[str]:
    """Все строковые значения пакета, целиком являющиеся датой или меткой времени."""
    out: set[str] = set()

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and DATE_FULL.fullmatch(x):
            out.add(x)

    walk(bundle)
    for r in bundle.get("records", []) if isinstance(bundle, dict) else []:
        period = r.get("observed_period") if isinstance(r, dict) and r.get("type") == "observation" else None
        if isinstance(period, dict):   # месяц, на который приходится начало или конец периода наблюдения
            out |= {period[k][:7] for k in ("start", "end") if isinstance(period.get(k), str)
                    and DATE_FULL.fullmatch(period[k])}
    return out


# ---------- сравнение показанного числа со значением записи ----------

def parse_shown(text: str) -> tuple[Decimal, int]:
    """Показанное число -> (значение, число знаков после запятой)."""
    norm = text.replace("−", "-").replace(",", ".")
    return Decimal(norm), (len(norm.split(".")[1]) if "." in norm else 0)


def record_value(bundle_index: dict, tag: str):
    """Значение записи по тегу источника: obs_x, calc_x или calc_x:параметр. Возвращает (значение, ошибка)."""
    rid, _, param = tag.partition(":")
    r = bundle_index.get(rid)
    if r is None:
        return None, f"записи {rid} нет в пакете"
    if rid.startswith("obs_"):
        if r.get("type") != "observation" or param:
            return None, f"{tag}: ожидалось наблюдение без уточнения поля"
        v = r["value"]
    else:
        if r.get("type") != "calculation":
            return None, f"{rid}: запись не является расчётом"
        if param:
            if param not in r["params"]:
                return None, f"у расчёта {rid} нет параметра {param}"
            v = r["params"][param]
        else:
            v = r["output"]["value"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None, f"{tag}: значение записи не является числом"
    return v, None


def agrees(shown: str, approx: bool, value) -> bool:
    """Точное число обязано совпасть со значением записи; округлённое (≈) — отличаться не больше чем на
    половину единицы последнего показанного разряда."""
    with localcontext() as ctx:
        ctx.prec = 80
        s, decimals = parse_shown(shown)
        v = Decimal(value) if isinstance(value, int) else Decimal(repr(value))
        if not approx:
            return s == v
        return abs(s - v) <= Decimal(5).scaleb(-decimals - 1)


# ---------- разбор report.md ----------

def split_code(line: str) -> list[tuple[str, str]]:
    """Делит строку на куски ('text' | 'code', содержимое); экранированные [ ] ` заменены знаками HIDDEN."""
    parts: list[tuple[str, str]] = []
    buf: list[str] = []
    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n and not line[i + 1].isalnum() and not line[i + 1].isspace():
            buf.append(HIDDEN.get(line[i + 1], line[i + 1]))
            i += 2
        elif ch == "`":
            end = line.find("`", i + 1)
            if end < 0:
                buf.append(HIDDEN["`"])
                i += 1
                continue
            parts.append(("text", "".join(buf)))
            buf = []
            parts.append(("code", line[i + 1:end]))
            i = end + 1
        else:
            buf.append(ch)
            i += 1
    parts.append(("text", "".join(buf)))
    return parts


class SectionCounter:
    """Номера разделов идут подряд с единицы; составной номер начинается с номера текущего раздела."""

    def __init__(self):
        self.current = 0
        self.sub = 0

    def accept(self, number: str) -> bool:
        parts = number.rstrip(".").split(".")
        if not all(p.isascii() and p.isdigit() and (p == "0" or not p.startswith("0")) for p in parts):
            return False
        if len(parts) == 1 and int(parts[0]) == self.current + 1:
            self.current, self.sub = self.current + 1, 0
            return True
        if len(parts) == 2 and self.current and int(parts[0]) == self.current and int(parts[1]) == self.sub + 1:
            self.sub += 1
            return True
        return False


def _is_sign(text: str, pos: int, prev: str) -> bool:
    """Стоит ли знак в позиции pos как знак числа (перед ним не буква, не цифра и не закрывающий знак)."""
    before = text[pos - 1] if pos > 0 else prev
    return not (before.isalnum() or (before and before in NOT_BEFORE_SIGN))


def scan_markdown(text: str) -> dict:
    """Находит в тексте отчёта числа с источником, числа без источника и исключённые по правилам фрагменты."""
    res = {"traced": [], "untraced": [], "dates": [], "codes": [], "labels": 0, "section_numbers": 0}
    sections = SectionCounter()
    for ln, line in enumerate(text.splitlines(), 1):
        m = HEADING_RE.match(line)
        if m:
            if sections.accept(m.group(2)):
                res["section_numbers"] += 1
            else:  # номер не по порядку — это не номер раздела, а число в заголовке
                res["untraced"].append({"line": ln, "text": m.group(2)})
            line = m.group(1) + " " + line[m.end():]
        prev = ""
        for kind, chunk in split_code(line):
            if kind == "code":
                res["codes"].append({"line": ln, "text": chunk})
                prev = "`"
                continue

            original = chunk  # вырезанные фрагменты заменяются пробелами той же длины: позиции сохраняются

            def blank(text, start, end):
                return text[:start] + " " * (end - start) + text[end:]

            for d in list(DATE_RE.finditer(chunk)):
                res["dates"].append({"line": ln, "text": d.group()})
                chunk = blank(chunk, d.start(), d.end())
            for t in list(TAGGED_RE.finditer(chunk)):
                sign = t.group("sign") or ""
                signed = bool(sign) and (bool(t.group("approx")) or _is_sign(original, t.start("sign"), prev))
                shown = ("−" if signed else "") + t.group("num")
                res["traced"].append({"line": ln, "shown": shown, "approx": bool(t.group("approx")),
                                      "sources": t.group("src").split("; ")})
                chunk = blank(chunk, t.start("num") if (sign and not signed) else t.start(), t.end())
            for lab in list(LABEL_RE.finditer(chunk)):
                res["labels"] += 1
                chunk = blank(chunk, lab.start(), lab.end())
            for num in NUMBER_RE.finditer(chunk):
                res["untraced"].append({"line": ln, "text": num.group()})
            if original:
                prev = original[-1]
    return res


# ---------- разбор report.html ----------

class _HtmlScan(HTMLParser):
    """Собирает числа (class=num), коды, даты, обозначения и цифры вне размеченных элементов."""
    VOID = {"meta", "br", "hr", "col", "wbr"}
    VISIBLE = {"title", "alt", "placeholder", "value", "label", "aria-label", "summary"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, set, dict]] = []
        self.traced, self.untraced, self.codes, self.dates, self.bad = [], [], [], [], []
        self.labels = 0
        self.section_numbers = 0
        self.sections = SectionCounter()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in self.VISIBLE & set(a):  # текст, который браузер показывает помимо содержимого элементов
            if DIGIT.search(a[key] or ""):
                self.untraced.append(f"{key}={a[key]!r}")
        if tag not in self.VOID:
            self.stack.append((tag, set((a.get("class") or "").split()), a))
        if tag == "code":
            self.codes.append("")  # содержимое кода может быть разбито знаками переноса <wbr>
        if "num" in (a.get("class") or "").split():  # span в тексте, tspan или text внутри встроенного SVG
            self.traced.append({"shown": "", "approx": False, "sources": (a.get("data-src") or "").split(";")})

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        tags = [t for t, _, _ in self.stack]
        classes = set().union(*(c for _, c, _ in self.stack)) if self.stack else set()
        if "style" in tags or "script" in tags:
            if "script" in tags:
                self.bad.append("в отчёте есть элемент script")
            elif re.search(r"content\s*:", data):
                self.bad.append("стили содержат свойство content: оно выводит текст в обход разметки")
            return
        if "num" in classes:
            text = data.strip()
            self.traced[-1]["approx"] = text.startswith("≈")
            self.traced[-1]["shown"] += text.lstrip("≈")
        elif "src" in classes:
            return
        elif "code" in tags:
            self.codes[-1] += data
        elif "time" in tags or "dt" in classes:
            self.dates.append(data.strip())
        elif "lbl" in classes:
            self.labels += 1
            if data.strip() not in LABELS:
                self.untraced.append(data.strip())
        elif "secnum" in classes:
            if self.sections.accept(data.strip()):
                self.section_numbers += 1
            else:
                self.untraced.append(data.strip())
        else:
            self.untraced += [m.group() for m in NUMBER_RE.finditer(data)]


def scan_html(text: str) -> dict:
    p = _HtmlScan()
    p.feed(text)
    p.close()
    return {"traced": p.traced, "untraced": p.untraced, "codes": p.codes, "dates": p.dates,
            "labels": p.labels, "section_numbers": p.section_numbers, "bad": p.bad}


# ---------- проверка ----------

def _verify(numbers, index, where, problems) -> tuple[int, int]:
    """Сверяет числа с записями. Возвращает (без источника, несовпадений значения)."""
    orphan = mismatch = 0
    for n in numbers:
        place = f"{where}:{n['line']}" if "line" in n else where
        values, missing = [], []
        for tag in n["sources"]:
            v, err = (None, f"тег источника не разобран: {tag!r}") if not SRC_FULL.fullmatch(tag) else record_value(index, tag)
            if err:
                missing.append(err)
            else:
                values.append((tag, v))
        mark = ("≈" if n["approx"] else "") + n["shown"]
        if missing or not values:
            orphan += 1
            problems.append({"kind": "number_without_source", "where": place,
                             "detail": f"число {mark}: " + "; ".join(missing or ["источник не указан"])})
            continue
        wrong = [f"{tag} = {v!r}" for tag, v in values if not agrees(n["shown"], n["approx"], v)]
        if wrong:
            mismatch += 1
            problems.append({"kind": "value_mismatch", "where": place,
                             "detail": f"показано {mark}, в записи " + "; ".join(wrong)})
    return orphan, mismatch


def check(markdown: str, bundle: dict, trace: dict | None = None, html_text: str | None = None) -> dict:
    """Проверяет текст отчёта против пакета. Возвращает словарь с числами и списком нарушений."""
    index = {r["id"]: r for r in bundle["records"]}
    ids, dates = identifier_strings(bundle), date_strings(bundle)
    problems: list[dict] = []
    scan = scan_markdown(markdown)

    for u in scan["untraced"]:
        problems.append({"kind": "number_without_source", "where": f"report.md:{u['line']}",
                         "detail": f"число {u['text']} без идентификатора записи-источника"})
    orphan, mismatch = _verify(scan["traced"], index, "report.md", problems)
    orphan += len(scan["untraced"])

    digit_codes = [c for c in scan["codes"] if DIGIT.search(c["text"])]
    for c in digit_codes:
        if not is_identifier(c["text"], ids):
            orphan += 1
            problems.append({"kind": "number_without_source", "where": f"report.md:{c['line']}",
                             "detail": f"фрагмент `{c['text']}` содержит цифры и не является идентификатором пакета"})
    for d in scan["dates"]:
        if d["text"] not in dates:
            problems.append({"kind": "date_not_in_bundle", "where": f"report.md:{d['line']}",
                             "detail": f"даты {d['text']} нет в пакете"})

    foreign_codes = sum(1 for c in digit_codes if not is_identifier(c["text"], ids))
    result = {
        "numbers": len(scan["traced"]) + len(scan["untraced"]) + foreign_codes,
        "numbers_with_source": len(scan["traced"]),
        "numbers_without_source": orphan,
        "value_mismatches": mismatch,
        "excluded": {"dates": len(scan["dates"]), "identifier_spans": len(digit_codes) - foreign_codes,
                     "section_numbers": scan["section_numbers"], "labels": scan["labels"]},
    }

    seq = [(("≈" if n["approx"] else "") + n["shown"], tuple(n["sources"])) for n in scan["traced"]]
    if trace is not None:
        listed = []
        try:
            for e in trace["numbers"]:
                tags = tuple(s["tag"] for s in e["sources"])
                listed.append((("≈" if e["approx"] else "") + e["shown"], tags))
                for s in e["sources"]:
                    v, err = record_value(index, s["tag"])
                    if err or v != s["value"] or type(v) is not type(s["value"]):
                        problems.append({"kind": "trace_json", "where": f"trace.json:{e.get('index')}",
                                         "detail": f"источник {s['tag']}: в trace.json {s['value']!r}, в пакете {v!r}"})
        except (KeyError, TypeError, AttributeError) as exc:
            listed = None
            problems.append({"kind": "trace_json", "where": "trace.json",
                             "detail": f"trace.json не разобран ({type(exc).__name__})"})
        same = listed == seq
        if not same and listed is not None:
            problems.append({"kind": "trace_json", "where": "trace.json",
                             "detail": f"trace.json перечисляет чисел: {len(listed)}, в report.md найдено: {len(seq)}; "
                                       "последовательности не совпадают"})
        result["trace_json"] = {"present": True, "entries": len(listed or []), "consistent": same}
    else:
        result["trace_json"] = {"present": False}

    if html_text is not None:
        h = scan_html(html_text)
        before = len(problems)
        for u in h["untraced"]:
            problems.append({"kind": "html", "where": "report.html", "detail": f"число {u} вне размеченного элемента"})
        for c in h["codes"]:
            if DIGIT.search(c) and not is_identifier(c, ids):
                problems.append({"kind": "html", "where": "report.html",
                                 "detail": f"код {c!r} содержит цифры и не является идентификатором пакета"})
        for d in h["dates"]:
            if d not in dates:
                problems.append({"kind": "html", "where": "report.html", "detail": f"даты {d} нет в пакете"})
        for b in h["bad"]:
            problems.append({"kind": "html", "where": "report.html", "detail": b})
        _verify(h["traced"], index, "report.html", problems)
        hseq = [(("≈" if n["approx"] else "") + n["shown"], tuple(n["sources"])) for n in h["traced"]]
        if hseq != seq:
            problems.append({"kind": "html", "where": "report.html",
                             "detail": f"числа report.html ({len(hseq)}) не совпадают с числами report.md ({len(seq)})"})
        result["html"] = {"present": True, "numbers": len(hseq), "numbers_outside_markup": len(h["untraced"]),
                          "consistent_with_markdown": hseq == seq and len(problems) == before}
    else:
        result["html"] = {"present": False}

    result["problems"] = problems
    result["ok"] = not problems
    return result


def check_dir(report_dir: Path, bundle_path: Path) -> dict:
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    markdown = (report_dir / "report.md").read_text(encoding="utf-8")
    trace_path, html_path = report_dir / "trace.json", report_dir / "report.html"
    trace = json.loads(trace_path.read_text(encoding="utf-8")) if trace_path.exists() else None
    html_text = html_path.read_text(encoding="utf-8") if html_path.exists() else None
    return check(markdown, bundle, trace, html_text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_report.trace_check",
                                 description="Проверяет, что каждое число отчёта сопоставлено с записью пакета.")
    ap.add_argument("report_dir", metavar="каталог_отчёта")
    ap.add_argument("bundle", metavar="bundle.json")
    ap.add_argument("--json", dest="json_out", metavar="файл", help="записать результат в JSON")
    a = ap.parse_args(argv)
    report_dir, bundle_path = Path(a.report_dir), Path(a.bundle)
    if not (report_dir / "report.md").is_file() or not bundle_path.is_file():
        print("нет report.md в каталоге отчёта или нет файла пакета", file=sys.stderr)
        return 2
    try:
        result = check_dir(report_dir, bundle_path)
    except (ValueError, KeyError, TypeError) as exc:
        print(f"пакет или trace.json не читаются как JSON контракта ({type(exc).__name__})", file=sys.stderr)
        return 2
    if a.json_out:
        Path(a.json_out).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for p in result["problems"]:
        print(f"{p['kind']} {p['where']}: {p['detail']}")
    print(f"{'PASS' if result['ok'] else 'FAIL'}  чисел в отчёте: {result['numbers']}, "
          f"с источником: {result['numbers_with_source']}, без источника: {result['numbers_without_source']}, "
          f"несовпадений значения: {result['value_mismatches']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
