"""Проверка протокола выборки BLINDSPOT.

    python -m mc_blindspot.verify_protocol --frame <список.json> --log <журнал.json> --results <результаты.json>
                                           [--id <id>] [--out <файл>] [--root <каталог>]

По зафиксированному списку, зерну и объёму из журнала и по фактически проверенным записям
восстанавливает жребий и выносит по каждой предпосылке статус verified или violated с причинами.
Результат — файл evidence/w5/protocol_check_<id>.json; на него ссылается evidence_ref
предпосылок вердикта (python -m mc_blindspot.run ... --protocol-check <файл>).

Код возврата: 0 — все три предпосылки verified; 1 — есть violated; 2 — файлы не разбираются,
файл проверки не создан.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from mc_contracts.hashing import content_hash

from . import VERSION
from .protocol import ID_RE, ProtocolFormatError, file_sha256, verify, write_json

ROOT = Path(__file__).resolve().parent.parent


def rel(path, root: Path) -> str:
    """Путь относительно корня; для файла вне корня — только имя (абсолютные пути в отчёты не попадают)."""
    p = Path(path).resolve()
    try:
        return p.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return p.name


def check_documents(frame_doc: dict, log_doc: dict, results_doc: dict, inputs: dict | None = None) -> dict:
    """Проверка по уже прочитанным документам; inputs — пути и sha256 файлов, если они были."""
    check = verify(frame_doc, log_doc, results_doc)
    check["checker"] = {"module": "mc_blindspot.verify_protocol", "version": VERSION}
    check["inputs"] = inputs
    check["content_hash"] = content_hash(check)
    return check


def build_check(frame_path, log_path, results_path, root: Path = ROOT) -> dict:
    """Читает три файла протокола и возвращает готовый файл проверки с content_hash."""
    docs = {}
    paths = (("frame", frame_path), ("log", log_path), ("results", results_path))
    for name, path in paths:
        try:
            docs[name] = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ProtocolFormatError(f"{name}: файл не читается как JSON: {exc}") from exc
    inputs = {name: {"path": rel(path, root), "file_sha256": file_sha256(path)} for name, path in paths}
    return check_documents(docs["frame"], docs["log"], docs["results"], inputs)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_blindspot.verify_protocol", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frame", required=True, help="зафиксированный список записей")
    ap.add_argument("--log", required=True, help="журнал протокола")
    ap.add_argument("--results", required=True, help="фактически проверенные записи с результатами")
    ap.add_argument("--id", help="идентификатор протокола; должен совпадать с журналом")
    ap.add_argument("--out", help="куда записать проверку; по умолчанию evidence/w5/protocol_check_<id>.json")
    ap.add_argument("--root", default=str(ROOT), help="корень, относительно которого записываются пути")
    args = ap.parse_args(argv)
    root = Path(args.root)
    try:
        check = build_check(args.frame, args.log, args.results, root)
        if args.id is not None and args.id != check["protocol_id"]:
            raise ProtocolFormatError(f"--id {args.id} не совпадает с protocol_id журнала {check['protocol_id']}")
    except ProtocolFormatError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2
    assert ID_RE.match(check["protocol_id"])
    out = Path(args.out) if args.out else root / "evidence" / "w5" / f"protocol_check_{check['protocol_id']}.json"
    write_json(out, check)
    for p in check["preconditions"]:
        print(f"{p['status']:9} {p['name']}")
        for reason in p["reasons"]:
            print(f"          - {reason}")
    print(f"файл проверки: {rel(out, root)}")
    return 0 if check["all_verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
