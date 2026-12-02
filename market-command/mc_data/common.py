"""Общие части конвейера W1: отказ с кодом, хеши файлов, время, запись JSON.

Текущее время здесь и в остальных модулях пакета не используется: все метки времени приходят
параметрами или из входных файлов, поэтому повторный запуск даёт тот же результат.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

TS_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")

# Коды отказа конвейера данных. Это не коды контракта (E_*): они описывают входы W1.
#   D_USAGE     несовместимые или неполные параметры запуска
#   D_TIDY      плоский файл не соответствует mc_data/TIDY.md
#   D_SNAPSHOT  каталог снимка нельзя описать (ссылки, пустой каталог, условия использования)
#   D_MANIFEST  манифест не читается, не соответствует форме или уже существует с другим содержимым
#   D_TAMPER    файл снимка отсутствует или его sha256 не совпадает с манифестом
#   D_RAW_REF   строка ссылается на исходный файл, которого нет в манифесте
#   D_DUPLICATE несколько строк с одним ключом ряда и периода
#   D_AVAIL     основание доступности неприменимо к строке
#   D_BASE      передача первого снимка не читается или не соответствует первому плоскому файлу и манифесту
#   D_ADAPTER   исходный файл не соответствует тому, что умеет читать адаптер источника
#   D_AUDIT     аудит данных невозможен: входы не согласованы между собой
#   D_INDEX     индекс цен невозможно посчитать по объявленному определению
#   D_PAIRS     вход скрининга по объявленным парам невозможно собрать из этих наблюдений
#   D_RECALC    пересчёт индекса невозможен: входы не согласованы между собой
#   D_VERIFY    сверка двух выгрузок невозможна: файл не читается как выгрузка источника
#   D_BUILD     сборка набора невозможна с этими параметрами
#   D_SYNTHETIC синтетика без явной пометки или синтетика в каталоге передач
#   D_CONTRACT  собранная передача не прошла валидатор контрактов
#   D_OUTPUT    выходной файл нельзя записать


class DataError(Exception):
    """Отказ конвейера: код и перечень сообщений. Выходной файл при отказе не создаётся."""

    def __init__(self, code: str, messages: list[str] | str):
        self.code = code
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__(f"{code}: {'; '.join(self.messages)}")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def is_ts(s: str) -> bool:
    """Метка времени UTC вида 2026-11-19T10:00:00Z, существующая в календаре."""
    if not TS_RE.match(s):
        return False
    try:
        datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def is_date(s: str) -> bool:
    if not DATE_RE.match(s):
        return False
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def to_date(s: str) -> date:
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


def relative_path_problem(s: str) -> str | None:
    """Почему строка не годится как путь файла внутри каталога снимка; None — годится."""
    if s.startswith("/") or "\\" in s:
        return "нужен относительный путь с разделителем /"
    if any(part in ("", ".", "..") for part in s.split("/")):
        return "путь содержит пустой сегмент, . или .."
    return None


def dump_json(obj) -> bytes:
    """Единая запись JSON: тот же вид, что у фикстур контрактов (отступ 2, UTF-8, перевод строки в конце)."""
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def read_bytes(path: Path, code: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise DataError(code, f"{path.name}: файл не читается ({exc.strerror})") from exc


def write_output(path: Path, data: bytes) -> None:
    try:
        path.write_bytes(data)
    except OSError as exc:
        raise DataError("D_OUTPUT", f"{path.name}: файл не записывается ({exc.strerror})") from exc


def emit(data: bytes, out: str | None) -> None:
    """Отчёт в файл либо в стандартный вывод."""
    if out is None:
        sys.stdout.flush()
        sys.stdout.buffer.write(data)   # байты как в файле, независимо от кодировки терминала
        sys.stdout.buffer.flush()
    else:
        write_output(Path(out), data)


def run(main, argv: list[str] | None = None) -> int:
    """Обёртка командной строки: отказ печатается строками «КОД сообщение», код возврата 2."""
    try:
        return main(argv)
    except DataError as exc:
        for message in exc.messages:
            print(f"{exc.code} {message}", file=sys.stderr)
        return 2
