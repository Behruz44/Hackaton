"""Командный интерфейс скрининга.

    python -m mc_screen.run --input <вход.json> --config mc_screen/declared.json -o <выход.json>

Код возврата: 0 — выход записан; 2 — вход или конфигурация не приняты (выход не пишется).
Запуск детерминирован: текущее время и состояние машины в результат не попадают.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .prep import InputError
from .screen import ConfigError, dump_json, load_json, screen


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_screen.run", description=__doc__.splitlines()[0])
    ap.add_argument("--input", required=True, help="файл mc_screen.input/0.1")
    ap.add_argument("--config", required=True, help="объявленная конфигурация mc_screen.config/0.1")
    ap.add_argument("-o", "--output", required=True, help="куда записать mc_screen.signal/0.1")
    a = ap.parse_args(argv)
    try:
        doc, config = load_json(a.input), load_json(a.config)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"ОТКАЗ файл не читается как JSON: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    try:
        out = screen(doc, config)
    except (InputError, ConfigError) as exc:      # прочие исключения — дефект реализации, они не глушатся
        print(f"ОТКАЗ {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    Path(a.output).write_text(dump_json(out), encoding="utf-8")
    counts = {s: sum(1 for x in out["signals"] if x["status"] == s) for s in ("signal", "no_signal", "insufficient_data")}
    print(f"пар {len(out['signals'])}: signal {counts['signal']}, no_signal {counts['no_signal']}, "
          f"insufficient_data {counts['insufficient_data']}; сигнал — повод для исследования, не доказательство нарушения")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
