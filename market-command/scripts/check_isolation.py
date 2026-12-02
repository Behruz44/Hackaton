"""Проверка изоляции репозитория.

    python scripts/check_isolation.py [--out report.json]
    python scripts/check_isolation.py --add "<запрещённая строка>"   # дописать в список, не сохраняя её в открытом виде

Проверяет каждый файл репозитория:
  1. запрещённые строки — названия закрытых проектов владельца. Список хранится только в виде
     хешей (protocol/isolation_denylist.json), поэтому сами названия в репозитории не появляются;
  2. импорты Python — только стандартная библиотека, объявленные зависимости и пакеты репозитория;
  3. абсолютные пути чужих машин, символические ссылки, подмодули git;
  4. признаки секретов.
Код возврата 1 при любой находке.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from itertools import accumulate
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DENYLIST = ROOT / "protocol" / "isolation_denylist.json"
ALLOWED_THIRD_PARTY = {"jsonschema", "pytest"}
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "private", ".venv", "node_modules"}
ABS_PATH = re.compile(rb"(/home/[a-z0-9_.-]+/|/Users/[A-Za-z0-9_.-]+/|[A-Za-z]:\\\\?Users\\)")
SECRET = re.compile(
    b"(-----BEGIN [A-Z ]*PRIVATE KEY|" + b"gh" + b"[pousr]_[A-Za-z0-9]{20,}|" + b"github" + b"_pat_|"
    + b"sk" + b"-ant-|" + b"AK" + b"IA[0-9A-Z]{16}|" + b"xox" + b"[bap]-[0-9A-Za-z-]{10,})")


def normalize(data: bytes) -> bytes:
    return data.lower().replace(b"_", b"-")


def entry_for(term: str) -> dict:
    t = normalize(term.encode("utf-8"))
    return {"length": len(t), "sum": sum(t), "sha256": hashlib.sha256(t).hexdigest()}


def find_denied(data: bytes, entries: list[dict]) -> list[int]:
    """Смещения вхождений запрещённых строк. Скользящая сумма отсекает окна, sha256 подтверждает."""
    text = normalize(data)
    prefix = [0, *accumulate(text)]
    hits = []
    for e in entries:
        size, target = e["length"], e["sum"]
        for i in range(len(text) - size + 1):
            if prefix[i + size] - prefix[i] == target and hashlib.sha256(text[i:i + size]).hexdigest() == e["sha256"]:
                hits.append(i)
    return hits


def local_packages() -> set[str]:
    names = {p.name for p in ROOT.iterdir() if p.is_dir() and (p / "__init__.py").exists()}
    return names | {p.stem for p in (ROOT / "scripts").glob("*.py")} | {"scripts", "tests", "protocol"}


def foreign_imports(path: Path, local: set[str]) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError as exc:
        return [f"не разбирается: {exc.msg}"]
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods.add(node.module.split(".")[0])
    return sorted(m for m in mods if m not in sys.stdlib_module_names and m not in ALLOWED_THIRD_PARTY and m not in local)


def scan() -> dict:
    entries = json.loads(DENYLIST.read_text(encoding="utf-8"))["entries"]
    local = local_packages()
    findings, files, total = [], 0, 0
    if (ROOT / ".gitmodules").exists():
        findings.append({"file": ".gitmodules", "kind": "submodule", "detail": "подмодули git запрещены"})
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if p.is_symlink():
            findings.append({"file": rel.as_posix(), "kind": "symlink", "detail": "символические ссылки запрещены"})
            continue
        if not p.is_file():
            continue
        data = p.read_bytes()
        files += 1
        total += len(data)
        for off in find_denied(data, entries):
            findings.append({"file": rel.as_posix(), "kind": "denied_term", "detail": f"запрещённая строка, смещение {off}"})
        for m in ABS_PATH.finditer(data):
            findings.append({"file": rel.as_posix(), "kind": "absolute_path", "detail": f"абсолютный путь, смещение {m.start()}"})
        for m in SECRET.finditer(data):
            findings.append({"file": rel.as_posix(), "kind": "secret", "detail": f"признак секрета, смещение {m.start()}"})
        if p.suffix == ".py":
            for mod in foreign_imports(p, local):
                findings.append({"file": rel.as_posix(), "kind": "foreign_import", "detail": f"необъявленный импорт: {mod}"})
    return {"files_scanned": files, "bytes_scanned": total, "denylist_entries": len(entries),
            "allowed_third_party": sorted(ALLOWED_THIRD_PARTY), "findings": findings}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--add")
    a = ap.parse_args()
    if a.add:
        doc = json.loads(DENYLIST.read_text(encoding="utf-8")) if DENYLIST.exists() else {"entries": []}
        e = entry_for(a.add)
        if e not in doc["entries"]:
            doc["entries"].append(e)
        DENYLIST.parent.mkdir(parents=True, exist_ok=True)
        DENYLIST.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        print(f"в списке записей: {len(doc['entries'])}")
        return 0
    report = scan()
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    for f in report["findings"]:
        print(f"{f['kind']} {f['file']}: {f['detail']}")
    print(f"файлов {report['files_scanned']}, байт {report['bytes_scanned']}, находок {len(report['findings'])}")
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
