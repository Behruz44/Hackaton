"""python -m mc_verify.check <файл.json> [--json]

Вывод: строки «КОД путь: сообщение» (или OK), код возврата 0 — нарушений не найдено, 1 — найдены.
«Нарушений не найдено» означает только, что перечисленные правила этой реализации не сработали.
"""
import argparse
import json
import sys

from .checker import NOT_IMPLEMENTED, check_file


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m mc_verify.check")
    ap.add_argument("file")
    ap.add_argument("--json", action="store_true", help="вывод в JSON")
    a = ap.parse_args(argv)
    ch = check_file(a.file)
    codes = sorted({f.code for f in ch.findings})
    if a.json:
        print(json.dumps({
            "file": a.file,
            "kind": "handoff" if ch.is_handoff else "bundle",
            "violations_found": bool(ch.findings),
            "codes": codes,
            "findings": [{"code": f.code, "path": f.path, "message": f.message} for f in ch.findings],
            "not_checked_here": ch.notes,
            "rules_not_implemented": NOT_IMPLEMENTED,
        }, ensure_ascii=False, indent=2))
    else:
        if ch.findings:
            for f in ch.findings:
                print(f.line())
        else:
            print("OK")
    return 1 if ch.findings else 0


if __name__ == "__main__":
    sys.exit(main())
