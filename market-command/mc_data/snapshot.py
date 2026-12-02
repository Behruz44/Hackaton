"""Снимок источника: манифест каталога с исходными файлами.

    python -m mc_data.snapshot <каталог> --source-name <имя> --url <адрес> \
        --license-file <файл условий> --retrieved-at <время UTC> [--synthetic] [-o <manifest.json>]

Манифест: адрес, время получения, sha256 и размер каждого файла, текст условий использования.
Исходные файлы только читаются. Время получения берётся из параметра; текущее время не используется.
Сеть не используется: адрес записывается как есть и не открывается.

Без -o манифест пишется в <каталог>/manifest.json. Существующий манифест с другим содержимым
не перезаписывается: иначе повторный снимок после подмены файла скрыл бы подмену.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from jsonschema import Draft202012Validator

from .common import (DataError, dump_json, is_ts, read_bytes, relative_path_problem, run, sha256_bytes,
                     sha256_file, write_output)

TOOL = "mc_data.snapshot"
MANIFEST_VERSION = 1
MANIFEST_NAME = "manifest.json"
_TEXT = {"type": "string", "minLength": 1}
_HASH = {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"}
MANIFEST_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["tool", "manifest_version", "source", "retrieved_at", "synthetic", "license", "files"],
    "properties": {
        "tool": {"const": TOOL},
        "manifest_version": {"const": MANIFEST_VERSION},
        "source": {
            "type": "object", "additionalProperties": False, "required": ["name", "url"],
            "properties": {"name": _TEXT, "url": _TEXT},
        },
        "retrieved_at": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"},
        "synthetic": {"type": "boolean"},
        "license": {
            "type": "object", "additionalProperties": False, "required": ["file", "sha256", "text"],
            "properties": {"file": _TEXT, "sha256": _HASH, "text": _TEXT},
        },
        "files": {
            "type": "array", "minItems": 1,
            "items": {
                "type": "object", "additionalProperties": False, "required": ["path", "bytes", "sha256"],
                "properties": {"path": _TEXT, "bytes": {"type": "integer", "minimum": 0}, "sha256": _HASH},
            },
        },
    },
}
_VALIDATOR = Draft202012Validator(MANIFEST_SCHEMA)


def _is_own_manifest(path: Path) -> bool:
    try:
        doc = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and doc.get("tool") == TOOL


def list_files(directory: Path) -> list[dict]:
    """Все файлы каталога по возрастанию относительного пути. Ссылки и особые файлы — отказ.

    Файл manifest.json в корне каталога, созданный этим инструментом, исходным файлом не считается.
    """
    if not directory.is_dir():
        raise DataError("D_SNAPSHOT", f"{directory.name}: это не каталог")
    found: list[tuple[str, Path]] = []
    problems: list[str] = []
    for root, dirs, names in os.walk(directory, followlinks=False):
        dirs.sort()
        for name in sorted([*dirs, *names]):
            p = Path(root) / name
            rel = p.relative_to(directory).as_posix()
            try:
                rel.encode("utf-8")
            except UnicodeEncodeError:
                problems.append(f"{rel.encode('utf-8', 'backslashreplace').decode('ascii', 'replace')}: "
                                "имя файла не в кодировке UTF-8")
                continue
            if p.is_symlink():
                problems.append(f"{rel}: символическая ссылка в снимке не допускается")
            elif name in names:
                if not p.is_file():
                    problems.append(f"{rel}: не обычный файл")
                elif rel == MANIFEST_NAME and _is_own_manifest(p):
                    continue
                else:
                    found.append((rel, p))
    if problems:
        raise DataError("D_SNAPSHOT", problems)
    if not found:
        raise DataError("D_SNAPSHOT", f"{directory.name}: в каталоге нет исходных файлов")
    return [{"path": rel, "bytes": p.stat().st_size, "sha256": sha256_file(p)} for rel, p in sorted(found)]


def build_manifest(directory: Path, *, source_name: str, url: str, license_file: Path,
                   retrieved_at: str, synthetic: bool = False) -> dict:
    problems = []
    if not source_name or source_name != source_name.strip():
        problems.append("--source-name: нужно непустое имя без пробелов по краям")
    if not url or any(c.isspace() for c in url):
        problems.append("--url: нужен непустой адрес без пробелов")
    if not is_ts(retrieved_at):
        problems.append("--retrieved-at: ожидается время UTC вида 2026-11-19T10:00:00Z")
    if problems:
        raise DataError("D_USAGE", problems)
    raw = read_bytes(license_file, "D_SNAPSHOT")
    try:
        terms = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DataError("D_SNAPSHOT", f"{license_file.name}: условия использования должны быть текстом UTF-8") from exc
    if not terms.strip():
        raise DataError("D_SNAPSHOT", f"{license_file.name}: файл условий использования пуст")
    return {
        "tool": TOOL,
        "manifest_version": MANIFEST_VERSION,
        "source": {"name": source_name, "url": url},
        "retrieved_at": retrieved_at,
        "synthetic": bool(synthetic),
        "license": {"file": license_file.name, "sha256": sha256_bytes(raw), "text": terms},
        "files": list_files(directory),
    }


def check_manifest(doc, name: str) -> dict:
    errors = sorted(_VALIDATOR.iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    problems = [f"{name}: {'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}" for e in errors]
    if not problems:
        if not is_ts(doc["retrieved_at"]):
            problems.append(f"{name}: retrieved_at: несуществующее время")
        paths = [f["path"] for f in doc["files"]]
        if len(set(paths)) != len(paths):
            problems.append(f"{name}: files: повтор пути")
        problems += [f"{name}: files: {path}: {why}" for path in paths if (why := relative_path_problem(path))]
    if problems:
        raise DataError("D_MANIFEST", problems)
    return doc


def load_manifest(path: Path) -> dict:
    raw = read_bytes(path, "D_MANIFEST")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise DataError("D_MANIFEST", f"{path.name}: не разбирается как JSON ({exc})") from exc
    return check_manifest(doc, path.name)


def verify(manifest: dict, directory: Path) -> list[str]:
    """Сверяет файлы каталога с манифестом. Возвращает перечень расхождений (пустой — совпадают).

    Проверяются файлы, перечисленные в манифесте. Файлы, добавленные в каталог позже, здесь не ищутся.
    """
    problems = []
    for entry in manifest["files"]:
        p = directory / entry["path"]
        if p.is_symlink() or not p.is_file():
            problems.append(f"{entry['path']}: файл из манифеста отсутствует в каталоге снимка {directory.name}")
            continue
        actual = sha256_file(p)
        if actual != entry["sha256"]:
            problems.append(f"{entry['path']}: sha256 не совпадает с манифестом "
                            f"(в манифесте {entry['sha256']}, в каталоге {actual})")
    return problems


def require_intact(manifest: dict, directory: Path) -> None:
    problems = verify(manifest, directory)
    if problems:
        raise DataError("D_TAMPER", problems)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_data.snapshot", allow_abbrev=False,
                                 description="Манифест снимка источника. Исходные файлы не изменяются.")
    ap.add_argument("directory", help="каталог с исходными файлами")
    ap.add_argument("--source-name", required=True, help="имя источника")
    ap.add_argument("--url", required=True, help="адрес, с которого получены файлы (не открывается)")
    ap.add_argument("--license-file", required=True, help="файл с текстом условий использования источника")
    ap.add_argument("--retrieved-at", required=True, help="время получения UTC, например 2026-11-19T10:00:00Z")
    ap.add_argument("--synthetic", action="store_true", help="каталог содержит синтетику, а не данные источника")
    ap.add_argument("-o", "--out", help=f"куда записать манифест (по умолчанию <каталог>/{MANIFEST_NAME})")
    a = ap.parse_args(argv)

    directory = Path(a.directory)
    default_out = directory / MANIFEST_NAME
    out = Path(a.out) if a.out else default_out
    if out.resolve() != default_out.resolve() and out.resolve().is_relative_to(directory.resolve()):
        raise DataError("D_USAGE", f"-o: внутри каталога снимка манифест может лежать только как {MANIFEST_NAME} в его корне")

    manifest = check_manifest(build_manifest(
        directory, source_name=a.source_name, url=a.url, license_file=Path(a.license_file),
        retrieved_at=a.retrieved_at, synthetic=a.synthetic), out.name)
    data = dump_json(manifest)
    if out.exists():
        if read_bytes(out, "D_MANIFEST") != data:
            raise DataError("D_MANIFEST", f"{out.name}: уже существует с другим содержимым и не перезаписывается; "
                                          "новый снимок записывается в новый каталог или в другой файл через -o")
        print(f"манифест уже существует и совпадает: {out.name}; файлов {len(manifest['files'])}")
        return 0
    write_output(out, data)
    print(f"манифест записан: {out.name}; файлов {len(manifest['files'])}; получено {manifest['retrieved_at']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
