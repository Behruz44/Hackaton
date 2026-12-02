"""Плоский промежуточный формат строк W1 (описание — mc_data/TIDY.md).

Одна строка — одно значение. Читатель строгий: любая неоднозначность — отказ с номером строки,
а не исправление. Формат не зависит от источника; его создаёт адаптер источника (пока не написан).
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .common import DataError, is_date, is_ts, read_bytes, relative_path_problem

COLUMNS = (
    "product", "region", "period_start", "period_end", "variable",
    "value", "unit", "source_file", "source_locator", "published_at",
)
VALUE_RE = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
YEARS = ("1900", "2200")         # даты вне этого интервала считаются опечаткой и не принимаются
MAX_REPORTED = 50


@dataclass(frozen=True)
class Row:
    line: int                    # номер строки плоского файла (заголовок — строка 1)
    product: str
    region: str
    period_start: str            # ГГГГ-ММ-ДД
    period_end: str              # ГГГГ-ММ-ДД, не раньше начала
    variable: str
    value_text: str              # значение в том виде, в каком оно записано в плоском файле
    value: int | float           # то же значение числом JSON
    unit: str
    source_file: str             # путь исходного файла относительно каталога снимка
    source_locator: str          # указатель на строку исходного файла, задаётся адаптером
    published_at: str | None     # дата или метка времени UTC публикации значения, если источник её даёт

    @property
    def series(self) -> tuple[str, str, str]:
        return (self.product, self.region, self.variable)

    @property
    def period(self) -> tuple[str, str]:
        return (self.period_start, self.period_end)

    @property
    def key(self) -> tuple[str, str, str, str, str]:
        """Точка ряда: товар, регион, переменная, период. Единица в ключ не входит."""
        return (self.product, self.region, self.variable, self.period_start, self.period_end)

    @property
    def decimal(self) -> Decimal:
        return Decimal(self.value_text)


def key_dict(key: tuple[str, str, str, str, str]) -> dict:
    product, region, variable, start, end = key
    return {"product": product, "region": region, "variable": variable,
            "period_start": start, "period_end": end}


def series_dict(series: tuple[str, str, str]) -> dict:
    product, region, variable = series
    return {"product": product, "region": region, "variable": variable}


def _text_problem(s: str) -> str | None:
    if s == "":
        return "пустое значение"
    if s != s.strip():
        return "пробелы в начале или в конце"
    if any(ord(c) < 32 or ord(c) == 127 for c in s):
        return "управляющий символ"
    if not unicodedata.is_normalized("NFC", s):
        return "текст не приведён к форме NFC"
    return None


def parse_value(text: str) -> int | float:
    """Десятичная запись без экспоненты и разделителей разрядов -> число JSON без потери точности."""
    if not VALUE_RE.match(text):
        raise ValueError("ожидается десятичное число вида 12345 или 12345.67")
    d = Decimal(text)
    if d == d.to_integral_value():
        return int(d)
    f = float(text)
    if Decimal(repr(f)) != d:
        raise ValueError("число не представимо без потери точности")
    return f


def read_tidy(path: Path) -> list[Row]:
    """Читает плоский файл. Любое нарушение формата — DataError(D_TIDY) с перечнем по строкам."""
    name = path.name
    raw = read_bytes(path, "D_TIDY")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise DataError("D_TIDY", f"{name}: метка BOM в начале файла не допускается")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DataError("D_TIDY", f"{name}: файл не в кодировке UTF-8 (байт {exc.start})") from exc

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    problems: list[str] = []
    rows: list[Row] = []
    try:
        header = next(reader, None)
        if header is None:
            raise DataError("D_TIDY", f"{name}: файл пуст")
        if tuple(header) != COLUMNS:
            raise DataError("D_TIDY", f"{name}: строка 1: заголовок должен быть ровно {','.join(COLUMNS)}")
        for fields in reader:
            line = reader.line_num
            if len(fields) != len(COLUMNS):
                problems.append(f"{name}: строка {line}: полей {len(fields)}, ожидается {len(COLUMNS)}")
                continue
            rec = dict(zip(COLUMNS, fields))
            bad: list[str] = []
            for col in ("product", "region", "variable", "unit", "source_file", "source_locator"):
                why = _text_problem(rec[col])
                if why:
                    bad.append(f"{col}: {why}")
            if not any(b.startswith("source_file:") for b in bad):
                why = relative_path_problem(rec["source_file"])
                if why:
                    bad.append(f"source_file: {why}")
            for col in ("period_start", "period_end"):
                if not is_date(rec[col]):
                    bad.append(f"{col}: ожидается существующая дата ГГГГ-ММ-ДД")
                elif not YEARS[0] <= rec[col][:4] <= YEARS[1]:
                    bad.append(f"{col}: год вне интервала {YEARS[0]}–{YEARS[1]}")
            if not bad and rec["period_start"] > rec["period_end"]:
                bad.append("period_start позже period_end")
            value: int | float = 0
            try:
                value = parse_value(rec["value"])
            except ValueError as exc:
                bad.append(f"value: {exc}")
            published = rec["published_at"]
            if published != "" and not (is_date(published) or is_ts(published)):
                bad.append("published_at: ожидается пусто, дата ГГГГ-ММ-ДД или метка ГГГГ-ММ-ДДТЧЧ:ММ:ССZ")
            elif published != "" and not YEARS[0] <= published[:4] <= YEARS[1]:
                bad.append(f"published_at: год вне интервала {YEARS[0]}–{YEARS[1]}")
            if bad:
                problems.append(f"{name}: строка {line}: " + "; ".join(bad))
                continue
            rows.append(Row(
                line=line, product=rec["product"], region=rec["region"],
                period_start=rec["period_start"], period_end=rec["period_end"],
                variable=rec["variable"], value_text=rec["value"], value=value, unit=rec["unit"],
                source_file=rec["source_file"], source_locator=rec["source_locator"],
                published_at=published or None,
            ))
    except csv.Error as exc:
        raise DataError("D_TIDY", f"{name}: строка {reader.line_num}: не разбирается как CSV ({exc})") from exc

    if problems:
        raise DataError("D_TIDY", limited(problems))
    if not rows:
        raise DataError("D_TIDY", f"{name}: нет ни одной строки данных")
    return rows


def limited(messages: list[str]) -> list[str]:
    """Первые MAX_REPORTED сообщений и строка с общим числом: длинный перечень не прячет итог."""
    if len(messages) <= MAX_REPORTED:
        return messages
    return [*messages[:MAX_REPORTED], f"... всего сообщений: {len(messages)}, показаны первые {MAX_REPORTED}"]


def duplicate_keys(rows: list[Row]) -> dict[tuple, list[Row]]:
    """Ключи, которым соответствует больше одной строки, в порядке первого появления."""
    groups: dict[tuple, list[Row]] = {}
    for r in rows:
        groups.setdefault(r.key, []).append(r)
    return {k: g for k, g in groups.items() if len(g) > 1}


def require_unique_keys(rows: list[Row], name: str) -> None:
    dup = duplicate_keys(rows)
    if dup:
        msgs = [
            f"{name}: строки {', '.join(str(r.line) for r in g)} описывают одну точку ряда "
            f"({'; '.join(k)}); выбор значения не делается молча — см. python -m mc_data.quality"
            for k, g in dup.items()
        ]
        raise DataError("D_DUPLICATE", limited(msgs))
