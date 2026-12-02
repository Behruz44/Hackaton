"""Командный интерфейс PROOF ENGINE.

    python -m mc_proof.run <вход.json> <выход.json> [--as-of 2026-11-12T10:00:00Z]
                                                   [--trusted-observations <передача W1.json>]

Вход — передача потока с наблюдениями и утверждением (образец: fixtures/streams/w4.in.json).
Выход — передача с расчётом, доказательством, обновлённым утверждением и вердиктом.

Коды возврата: 0 — выход записан; 2 — вход непригоден или проверять нечего; 3 — выход не прошёл
самопроверку валидатором (файл не записывается).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .engine import EngineError, InputError, load_trusted, verify_document


def dump(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mc_proof.run", description="PROOF ENGINE: проверка количественного утверждения")
    parser.add_argument("input", help="входная передача потока (JSON)")
    parser.add_argument("output", help="куда записать выходную передачу (JSON)")
    parser.add_argument("--as-of", dest="as_of", default=None,
                        help="момент расчёта и выдачи вердикта, UTC; по умолчанию выводится из входа")
    parser.add_argument("--trusted-observations", dest="trusted", default=None,
                        help="передача наблюдений W1: с ней сверяются несинтетические наблюдения (правило SA-3)")
    args = parser.parse_args(argv)

    try:
        doc = json.loads(Path(args.input).read_text(encoding="utf-8"))
        trusted = load_trusted(args.trusted) if args.trusted else None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"вход не читается: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    try:
        out, report = verify_document(doc, as_of=args.as_of, trusted=trusted)
    except InputError as exc:
        print(f"вход непригоден: {exc}", file=sys.stderr)
        for line in exc.issues:
            print(f"  {line}", file=sys.stderr)
        return 2
    except EngineError as exc:
        print(f"выход не записан: {exc}", file=sys.stderr)
        return 3

    for item in report:
        if item["action"] == "verified":
            print(f"{item['claim_id']}: {item['status']}")
        else:
            print(f"{item['claim_id']}: пропущено — {item['reason']}")
    if not any(item["action"] == "verified" for item in report):
        print("во входе нет утверждений, подлежащих проверке; выход не записан", file=sys.stderr)
        return 2
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump(out), encoding="utf-8")
    print(f"записано: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
