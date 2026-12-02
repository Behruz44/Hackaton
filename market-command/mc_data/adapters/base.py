"""Общие части адаптеров источников.

Здесь нет ничего про конкретный источник: строгое чтение JSON, календарный месяц, запись плоского файла
с обратной проверкой читателем TIDY, поиск слов со смешанными алфавитами, указатель на ячейку.
"""
from __future__ import annotations

import calendar
import csv
import io
import json
import re
import unicodedata
from decimal import Decimal
from pathlib import Path

from ..common import DataError, sha256_bytes, write_output
from ..tidy import COLUMNS, Row, read_tidy, require_unique_keys

JOURNAL_VERSION = 1
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def load_json_strict(raw: bytes, name: str):
    """JSON без потерь и без молчаливых замен.

    Числа с дробной частью читаются как Decimal (запись числа из файла сохраняется), повтор ключа в объекте,
    NaN и бесконечность — отказ: стандартный разбор молча оставил бы последнее значение повторённого ключа.
    """
    def pairs(items):
        seen: dict = {}
        for key, value in items:
            if key in seen:
                raise DataError("D_ADAPTER", f"{name}: ключ {key!r} повторяется внутри одного объекта")
            seen[key] = value
        return seen

    def constant(token):
        raise DataError("D_ADAPTER", f"{name}: значение {token} не является числом")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DataError("D_ADAPTER", f"{name}: файл не в кодировке UTF-8 (байт {exc.start})") from exc
    try:
        return json.loads(text, parse_float=Decimal, parse_constant=constant, object_pairs_hook=pairs)
    except ValueError as exc:
        raise DataError("D_ADAPTER", f"{name}: не разбирается как JSON ({exc})") from exc
    except RecursionError as exc:
        raise DataError("D_ADAPTER", f"{name}: слишком глубокая вложенность JSON") from exc


def is_number(x) -> bool:
    return isinstance(x, (int, Decimal)) and not isinstance(x, bool)


def decimal_text(x) -> str:
    """Запись числа для плоского файла: десятичная, без экспоненты, цифры как в источнике."""
    return format(Decimal(x), "f")


def month_period(year: int, month: int) -> tuple[str, str]:
    """Первый и последний день календарного месяца."""
    last = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last:02d}"


def json_pointer(*parts) -> str:
    """Указатель на место в JSON по RFC 6901: /0/data/3/2021-M01."""
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def _script(ch: str) -> str | None:
    name = unicodedata.name(ch, "")
    for script in ("LATIN", "CYRILLIC"):
        if name.startswith(script):
            return script
    return None


def mixed_script_words(text: str) -> list[str]:
    """Слова, в которых стоят рядом латинские и кириллические буквы (похожие буквы из чужого алфавита)."""
    out = []
    for word in _WORD.findall(text):
        if len({s for s in map(_script, word) if s}) > 1:
            out.append(word)
    return out


def tidy_bytes(rows: list[dict]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(COLUMNS), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def write_tidy(path: Path, rows: list[dict]) -> tuple[str, list[Row]]:
    """Записывает плоский файл и сразу читает его штатным читателем: адаптер не может выдать файл не по TIDY.

    Возвращает sha256 записанного файла и прочитанные строки. Дубли точек ряда — отказ: два значения
    на одну точку означают, что адаптер неверно понял исходный файл.
    """
    if not rows:
        raise DataError("D_ADAPTER", "адаптер не получил ни одной строки: плоский файл не создаётся")
    data = tidy_bytes(rows)
    write_output(path, data)
    try:
        parsed = read_tidy(path)
        require_unique_keys(parsed, path.name)
    except DataError:
        path.unlink(missing_ok=True)
        raise
    return sha256_bytes(data), parsed
