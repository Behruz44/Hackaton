"""Пакет сценариев:  python -m mc_core.batch <каталог входов> <каталог выходов> [--max-checks N]

Обрабатываются все *.json каталога входов в порядке имён; имя файла сохраняется. При сбое на
сценарии вместо выхода пишется <имя>.error.txt (вид сбоя и сообщение), пакет продолжается.
Перед обработкой входа <имя>.json из каталога выходов удаляются <имя>.json и <имя>.error.txt прошлого
запуска; остальные файлы каталога выходов не трогаются.
Код возврата 0 — пакет пройден до конца, сбои отдельных сценариев лежат в файлах .error.txt;
2 — неверные аргументы или каталоги.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .files import add_options, error_text, options, process, write_atomic


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_core.batch", description="Ядро различения гипотез: пакет сценариев")
    ap.add_argument("input_dir", help="каталог входов (*.json)")
    ap.add_argument("output_dir", help="каталог выходов")
    add_options(ap)
    a = ap.parse_args(argv)
    src_dir, dst_dir = Path(a.input_dir), Path(a.output_dir)
    opts = options(ap, a)
    if not src_dir.is_dir():
        sys.stderr.write(f"нет каталога входов: {a.input_dir}\n")
        return 2
    dst_dir.mkdir(parents=True, exist_ok=True)
    if src_dir.resolve() == dst_dir.resolve():
        sys.stderr.write("каталог выходов совпадает с каталогом входов\n")
        return 2
    done = failed = 0
    for src in sorted(p for p in src_dir.glob("*.json") if p.is_file()):
        dst, err = dst_dir / src.name, dst_dir / (src.stem + ".error.txt")
        try:
            dst.unlink(missing_ok=True)   # результат прошлого запуска не должен пережить сбой этого
            err.unlink(missing_ok=True)
            process(src, dst, **opts)
            done += 1
        except Exception as exc:  # сбой на сценарии не останавливает пакет
            if dst.is_file():
                dst.unlink()
            write_atomic(err, error_text(exc))
            failed += 1
    print(f"сценариев {done + failed}, выходов {done}, сбоев {failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
