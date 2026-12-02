"""Сборка проверенной публичной конкурсной версии из ветки репозитория.

    python scripts/public_export.py --ref integration --out /path/to/export [--zip export.zip]

Что делает:
  1. выгружает только файлы, отслеживаемые git в указанной ветке (история коммитов не выгружается:
     в публичную версию попадает одно состояние дерева);
  2. проверяет выгруженное дерево и останавливается с кодом 1 при любой находке:
     - сырые файлы источников и закрытые каталоги;
     - адреса электронной почты и телефонные номера (персональные данные);
     - признаки секретов, абсолютные пути рабочих машин, запрещённые строки (scripts/check_isolation.py);
  3. пишет MANIFEST.json (путь, размер, sha256 каждого файла) и PUBLIC_NOTES.md (что исключено и почему);
  4. по флагу --zip упаковывает результат и печатает sha256 архива.

Сценарий ничего не публикует: публикация — отдельное действие владельца.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_PATHS = [
    (re.compile(r"(^|/)private(/|$)"), "закрытый каталог"),
    (re.compile(r"(^|/)data/raw/.*sdmx_data_.*\.json$"), "сырой файл источника (в метаданных — контактные данные должностного лица)"),
    (re.compile(r"(^|/)\.env(\..*)?$"), "файл окружения"),
    (re.compile(r"\.(pem|key|p12|pfx)$"), "файл ключа"),
]
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# телефон Узбекистана: +998 и девять цифр; не внутри шестнадцатеричных строк и десятичных дробей
PHONE = re.compile(rb"(?<![0-9a-fA-F.])\+?998[\s(-]*\d{2}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?![0-9a-fA-F])")
# адреса, которые не являются персональными данными: зарезервированные домены примеров и служебные адреса
EMAIL_ALLOWED = re.compile(rb"@(example\.(com|org|net)|[a-z0-9-]+\.invalid|localhost)$", re.I)
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".gz", ".pyc", ".ico"}

NOTES = """# Публичная конкурсная версия MARKET COMMAND

Собрана командой `python scripts/public_export.py` из ветки `{ref}` (коммит `{commit}`), {files} файлов.

## Что не входит и почему

| Что | Почему |
| --- | --- |
| История коммитов | В публичную версию выгружается одно состояние дерева. В истории рабочих веток остались формулировки, по которым можно догадаться о типах закрытых сценариев оценки |
| Закрытый набор оценщика | Сценарии независимой оценки запечатаны хешем (`protocol/freeze/`) и разработчикам метода недоступны; публикация обесценила бы оценку |
| Сырые файлы источников статистики | В метаданных набора есть контактные данные должностного лица. В репозитории — производные таблицы, манифест снимка и sha256 сырого файла; команда получения — `data/raw/README.md` |

## Что проверено при сборке

- в дереве нет закрытых каталогов, сырых файлов, файлов ключей и окружения;
- нет адресов электронной почты и телефонных номеров;
- проверка изоляции (`scripts/check_isolation.py`): запрещённые названия, сторонние импорты, абсолютные пути, признаки секретов;
- перечень файлов с размером и sha256 — `MANIFEST.json`.

Проверка сборки и тестов в чистой копии выполняется отдельно: `python scripts/ci.py`.
Зелёная сборка означает, что код и передачи согласованы с контрактами; исследовательскую корректность она не доказывает.

## Статус

Подготовка к конкурсу. Правило организаторов о коде, написанном до начала, письменно не подтверждено.
Лицензия на код не выбрана — это решение владельца.
"""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def scan(out: Path) -> list[str]:
    findings: list[str] = []
    for path in sorted(p for p in out.rglob("*") if p.is_file()):
        rel = path.relative_to(out).as_posix()
        for pattern, why in FORBIDDEN_PATHS:
            if pattern.search(rel):
                findings.append(f"{rel}: {why}")
        if path.is_symlink():
            findings.append(f"{rel}: символическая ссылка")
        if path.suffix.lower() in BINARY_SUFFIXES:
            continue
        data = path.read_bytes()
        for m in EMAIL.finditer(data):
            if not EMAIL_ALLOWED.search(m.group(0)):
                findings.append(f"{rel}: адрес электронной почты (смещение {m.start()})")
        for m in PHONE.finditer(data):
            findings.append(f"{rel}: телефонный номер (смещение {m.start()})")
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ref", default="integration")
    ap.add_argument("--out", required=True)
    ap.add_argument("--zip", dest="zip_path")
    args = ap.parse_args(argv)

    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        print(f"каталог {out} не пуст", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(["git", "rev-parse", args.ref], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    archive = subprocess.run(["git", "archive", "--format=tar", commit], cwd=ROOT, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(out, filter="data")

    findings = scan(out)
    isolation = subprocess.run([sys.executable, str(out / "scripts" / "check_isolation.py")], cwd=out,
                               capture_output=True, text=True)
    if isolation.returncode != 0:
        findings.append("проверка изоляции не пройдена:\n" + (isolation.stdout + isolation.stderr).strip()[-2000:])
    if findings:
        print(f"находок: {len(findings)} — публичная версия НЕ собрана")
        for f in findings[:200]:
            print(" -", f)
        return 1

    files = sorted(p for p in out.rglob("*") if p.is_file())
    (out / "PUBLIC_NOTES.md").write_text(NOTES.format(ref=args.ref, commit=commit, files=len(files)), encoding="utf-8")
    files = sorted(p for p in out.rglob("*") if p.is_file())
    manifest = {"ref": args.ref, "commit": commit, "history_included": False,
                "files": [{"path": p.relative_to(out).as_posix(), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
                          for p in files]}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"публичная версия: {len(files)} файлов из {args.ref} ({commit[:7]}), находок 0, каталог {out}")

    if args.zip_path:
        zp = Path(args.zip_path).resolve()
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(q for q in out.rglob("*") if q.is_file()):
                z.write(p, Path(out.name) / p.relative_to(out))
        print(f"архив {zp}: {zp.stat().st_size} байт, sha256 {sha256_file(zp)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
