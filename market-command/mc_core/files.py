"""Чтение входа и запись выхода ядра: общий код для mc_core.run и mc_core.batch."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .engine import CoreError, InputError, run_case


def _reject_constant(name: str):
    raise InputError(f"во входе недопустимое число: {name}")


def read_input(path: Path) -> dict:
    """Разбирает JSON входа; NaN и Infinity отвергаются как ошибка входа."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"вход не читается: {path.name}: {type(exc).__name__}") from exc
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise InputError(f"вход не является JSON: {path.name}: {exc.msg}, строка {exc.lineno}") from exc


def dump(doc: dict) -> str:
    """Каноническая запись выхода: одинаковый вход даёт побайтно одинаковый файл."""
    return json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def process(src: Path, dst: Path, *, max_checks: int | None, check_input: bool, self_check: bool,
            declare_separability: bool = False) -> dict:
    """Один сценарий: читает вход, запускает цикл, пишет выход. Возвращает выходную передачу."""
    out = run_case(read_input(src), max_checks=max_checks, check_input=check_input, self_check=self_check,
                   declare_separability=declare_separability)
    write_atomic(dst, dump(out))
    return out


def error_text(exc: Exception) -> str:
    """Содержимое файла <имя>.error.txt: вид сбоя и сообщение, без путей и трассировки."""
    kind = exc.kind if isinstance(exc, CoreError) else "internal_error"
    return f"{kind}\n{type(exc).__name__}: {exc}\n"


def add_options(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--max-checks", type=int, default=None, metavar="N",
                    help="предел числа проверочных измерений перед определённым ответом; по умолчанию все доступные в пределах бюджета")
    ap.add_argument("--no-input-check", action="store_true", help="не проверять вход валидатором контрактов")
    ap.add_argument("--no-self-check", action="store_true", help="не проверять собранный выход валидатором контрактов")
    ap.add_argument("--with-discriminates", action="store_true",
                    help="для сценариев объявленной модели записать в измерения разделимость каждой разноответной пары")


def options(ap: argparse.ArgumentParser, a: argparse.Namespace) -> dict:
    """Параметры запуска цикла из аргументов командной строки; неверное значение — код возврата 2."""
    if a.max_checks is not None and a.max_checks < 0:
        ap.error("--max-checks: ожидается неотрицательное число")
    return {"max_checks": a.max_checks, "check_input": not a.no_input_check, "self_check": not a.no_self_check,
            "declare_separability": a.with_discriminates}
