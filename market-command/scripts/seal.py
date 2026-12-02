"""Фиксация наборов файлов хешем: заморозка контрактов и протокола, запечатывание финальных сценариев.

    python scripts/seal.py commit <имя> <путь> [<путь> ...]
        Открытая фиксация: protocol/freeze/<имя>.json со списком файлов и их sha256.
    python scripts/seal.py verify <имя>
        Код 0, если зафиксированные файлы не изменились; иначе список расхождений и код 1.
    python scripts/seal.py commit-sealed <имя> --private-out <файл> [--base <каталог>] <путь> ...
        Закрытая фиксация: в репозиторий попадает только обязательство sha256(соль + корень).
        Файл с солью и списком хешей остаётся у владельца набора и в репозиторий не кладётся.
    python scripts/seal.py reveal <имя> --private <файл> [--base <каталог>]
        Проверка раскрытия: содержимое совпадает с обязательством, сделанным заранее.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FREEZE = ROOT / "protocol" / "freeze"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect(paths: list[str], base: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for raw in paths:
        p = (base / raw).resolve()
        if not p.exists():
            sys.exit(f"нет пути: {raw}")
        items = sorted(q for q in p.rglob("*") if q.is_file()) if p.is_dir() else [p]
        for q in items:
            if "__pycache__" in q.parts:
                continue
            files[q.relative_to(base.resolve()).as_posix()] = sha256_file(q)
    return dict(sorted(files.items()))


def root_hash(files: dict[str, str]) -> str:
    canon = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canon).hexdigest()


def write(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cmd_commit(a) -> int:
    files = collect(a.paths, ROOT)
    write(FREEZE / f"{a.name}.json", {"name": a.name, "sealed": False, "files": files, "root": root_hash(files)})
    print(f"{a.name}: файлов {len(files)}, корень {root_hash(files)}")
    return 0


def cmd_verify(a) -> int:
    doc = json.loads((FREEZE / f"{a.name}.json").read_text(encoding="utf-8"))
    if doc.get("sealed"):
        sys.exit("закрытая фиксация проверяется командой reveal")
    diffs = []
    for rel, want in doc["files"].items():
        p = ROOT / rel
        got = sha256_file(p) if p.exists() else None
        if got != want:
            diffs.append(f"{rel}: {'отсутствует' if got is None else 'изменён'}")
    for line in diffs:
        print(line)
    print(f"{a.name}: {'без изменений' if not diffs else f'расхождений {len(diffs)}'}, корень {doc['root']}")
    return 1 if diffs else 0


def cmd_commit_sealed(a) -> int:
    base = Path(a.base).resolve()
    files = collect(a.paths, base)
    salt = secrets.token_hex(32)
    root = root_hash(files)
    commitment = hashlib.sha256((salt + root).encode("utf-8")).hexdigest()
    write(FREEZE / f"{a.name}.json", {"name": a.name, "sealed": True, "commitment": commitment, "file_count": len(files)})
    write(Path(a.private_out), {"name": a.name, "salt": salt, "files": files, "root": root})
    print(f"{a.name}: обязательство {commitment}; файл с солью: {a.private_out} (в репозиторий не класть)")
    return 0


def cmd_reveal(a) -> int:
    public = json.loads((FREEZE / f"{a.name}.json").read_text(encoding="utf-8"))
    private = json.loads(Path(a.private).read_text(encoding="utf-8"))
    base = Path(a.base).resolve()
    problems = []
    if hashlib.sha256((private["salt"] + private["root"]).encode("utf-8")).hexdigest() != public["commitment"]:
        problems.append("обязательство не соответствует раскрытому корню")
    if root_hash(private["files"]) != private["root"]:
        problems.append("корень не соответствует списку файлов")
    for rel, want in private["files"].items():
        p = base / rel
        if not p.exists() or sha256_file(p) != want:
            problems.append(f"{rel}: отсутствует или изменён")
    for line in problems:
        print(line)
    print(f"{a.name}: {'раскрытие подтверждено' if not problems else 'раскрытие НЕ подтверждено'}")
    return 1 if problems else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("commit"); c.add_argument("name"); c.add_argument("paths", nargs="+"); c.set_defaults(fn=cmd_commit)
    v = sub.add_parser("verify"); v.add_argument("name"); v.set_defaults(fn=cmd_verify)
    s = sub.add_parser("commit-sealed"); s.add_argument("name"); s.add_argument("--private-out", required=True)
    s.add_argument("--base", default="."); s.add_argument("paths", nargs="+"); s.set_defaults(fn=cmd_commit_sealed)
    r = sub.add_parser("reveal"); r.add_argument("name"); r.add_argument("--private", required=True)
    r.add_argument("--base", default="."); r.set_defaults(fn=cmd_reveal)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
