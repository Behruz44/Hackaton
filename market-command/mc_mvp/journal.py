"""F9: журнал запусков MVP. Каждая запись — строка JSONL: функция, запрос, версии, sha256 входов, хеш выхода.

    record(fn_name, request, result, journal_dir, at) -> dict   дописывает строку в каталог вне репозитория
    read_journal(path)                                -> dict   строки журнала или отказ с номером строки
    replay(entry)                                     -> dict   повторяет вызов и сравнивает хеш выхода

    python -m mc_mvp.journal replay <файл журнала> [--line N]

Правила: в журнал не пишутся результат целиком (только хеш), персональные данные (почта, телефон) и абсолютные
пути; каталог журнала должен лежать вне репозитория. Время записи — параметр `at`, часы не читаются.
Хеш выхода: top-level `content_hash` результата, если он есть, иначе sha256 канонического JSON результата.
Ошибка пользователя — словарь со status = refused и причиной, не исключение.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import CORE_TAG, VERSION, evidence_view
from .provenance import ROOT, sha256_obj

ENTRY_VERSION = 1
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"(?<![\w.])\+?\d[\d\s()-]{7,}\d(?![\w])")
DATE_RE = re.compile(r"\d{4}-\d{2}(?:-\d{2})?")
ABS_PATH_RE = re.compile(r"(?:^|[\s\"'=(])(?:/[A-Za-z0-9_.~-]+/|[A-Za-z]:[\\/]|\\\\)")
ENTRY_KEYS = ("v", "at", "fn", "mvp_version", "core_tag", "request", "request_sha256", "input_sha256",
              "output_hash", "status")


def _refused(reason: str, **extra) -> dict:
    return {"status": "refused", "refusal_reason": reason, **extra}


# ---------- реестр воспроизводимых функций ----------

def _catalog(request):
    from . import catalog
    return catalog.catalog()


def _claims(request):
    from . import claims_live
    return claims_live.check(request["claim"])


def _blindspot(request):
    from . import blindspot_live
    return blindspot_live.check(request["claim"])


def _screening(request):
    from . import screening_live
    return screening_live.run(request["input_id"], request["output_id"], request["start"], request["end"])


def _refresh(request):
    from . import refresh
    clean, report = refresh.sanitize(request["doc"])
    return {"clean": clean, "report": report}


def _evidence(request):
    return evidence_view.run_claim(request["case_path"], request["claim_id"])


def _need_evidence_request(request):
    """EV contract B.9: the request holds a repository-relative case path and a claim id."""
    if not isinstance(request.get("case_path"), str) or not isinstance(request.get("claim_id"), str):
        return "для evidence.check_claim в запросе нужны case_path (путь относительно корня) и claim_id"
    return None


def _need_blindspot_time(request):
    """Время проверки по умолчанию — текущее, и оно попало бы в происхождение результата: без checked_at
    воспроизведение дало бы другой хеш. Такой запрос в журнал не принимается."""
    claim = request.get("claim")
    if isinstance(claim, dict) and "checked_at" not in claim:
        return "для blindspot_live.check в запросе нужен checked_at: без него воспроизведение невозможно"
    return None


REGISTRY = {
    "catalog.catalog": (_catalog, None),
    "claims_live.check": (_claims, None),
    "blindspot_live.check": (_blindspot, _need_blindspot_time),
    "screening_live.run": (_screening, None),
    "refresh.sanitize": (_refresh, None),
    "evidence.check_claim": (_evidence, _need_evidence_request),
}


# ---------- общие проверки ----------

def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


def _forbidden(obj) -> str | None:
    for s in _strings(obj):
        if EMAIL_RE.search(s):
            return "адрес электронной почты"
        if any(sum(c.isdigit() for c in m.group()) >= 9 and (m.group().startswith("+") or re.search(r"[\s()-]", m.group()))
               for m in PHONE_RE.finditer(DATE_RE.sub(" ", s))):
            return "номер телефона"
        if ABS_PATH_RE.search(s):
            return "абсолютный путь"
    return None


def output_hash(result) -> dict:
    """Хеш выхода: content_hash результата, если есть, иначе sha256 канонического JSON."""
    if isinstance(result, dict) and isinstance(result.get("content_hash"), str):
        return {"kind": "content_hash", "value": result["content_hash"]}
    return {"kind": "sha256_canonical", "value": sha256_obj(result)}


def _input_hashes(result) -> dict:
    prov = result.get("provenance") if isinstance(result, dict) else None
    inputs = prov.get("inputs") if isinstance(prov, dict) else None
    out = {}
    if isinstance(inputs, dict):
        for name, item in sorted(inputs.items()):
            if isinstance(item, dict) and isinstance(item.get("sha256"), str):
                out[str(name)] = {"path": item.get("path"), "sha256": item["sha256"]}
    return out


def _inside_repo(directory: Path) -> bool:
    d, root = directory.resolve(), ROOT.resolve()
    return d == root or root in d.parents


# ---------- record ----------

def record(fn_name: str, request: dict, result, journal_dir, at: str) -> dict:
    """Дописывает запись о вызове в journal_dir/journal-<ГГГГ-ММ-ДД>.jsonl. Возвращает {status, path, line}."""
    if fn_name not in REGISTRY:
        return _refused(f"функция {fn_name!r} не входит в реестр журнала: {', '.join(sorted(REGISTRY))}")
    if not isinstance(request, dict):
        return _refused("request: ожидается словарь")
    if not isinstance(at, str) or not TS_RE.match(at):
        return _refused("at: ожидается время UTC вида 2026-12-01T10:00:00Z")
    if journal_dir is None or str(journal_dir) == "":
        return _refused("journal_dir: нужен каталог журнала")
    directory = Path(journal_dir)
    if _inside_repo(directory):
        return _refused("journal_dir внутри репозитория: журнал пишется в каталог вне git")
    need = REGISTRY[fn_name][1]
    if need is not None and need(request):
        return _refused(need(request))
    try:
        json.dumps(request, ensure_ascii=False)
        rhash = output_hash(result)
    except (TypeError, ValueError) as exc:
        return _refused(f"запрос или результат не сериализуется в JSON: {exc}")
    found = _forbidden(request)
    if found:
        return _refused(f"в запросе найден запрещённый для журнала элемент: {found}")
    entry = {"v": ENTRY_VERSION, "at": at, "fn": fn_name, "mvp_version": VERSION, "core_tag": CORE_TAG,
             "request": request, "request_sha256": sha256_obj(request), "input_sha256": _input_hashes(result),
             "output_hash": rhash, "status": result.get("status") if isinstance(result, dict) else None}
    found = _forbidden(entry)
    if found:
        return _refused(f"в записи найден запрещённый для журнала элемент: {found}")
    line = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    path = directory / f"journal-{at[:10]}.jsonl"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        number = sum(1 for _ in path.open(encoding="utf-8"))
    except OSError as exc:
        return _refused(f"журнал не записан: {type(exc).__name__}")
    return {"status": "ok", "file": path.name, "line": number, "entry": entry}


# ---------- read ----------

def _check_entry(entry) -> str | None:
    if not isinstance(entry, dict):
        return "запись должна быть объектом JSON"
    missing = [k for k in ENTRY_KEYS if k not in entry]
    if missing:
        return "нет полей: " + ", ".join(missing)
    if entry["v"] != ENTRY_VERSION:
        return f"версия записи {entry['v']!r} не поддерживается"
    if not isinstance(entry["fn"], str) or not isinstance(entry["request"], dict):
        return "поля fn и request: ожидаются строка и объект"
    oh = entry["output_hash"]
    if not (isinstance(oh, dict) and oh.get("kind") in ("content_hash", "sha256_canonical")
            and isinstance(oh.get("value"), str)):
        return "output_hash: ожидается {kind, value}"
    if entry["request_sha256"] != sha256_obj(entry["request"]):
        return "request_sha256 не соответствует запросу"
    return None


def read_journal(path) -> dict:
    """Читает файл журнала. Повреждённая строка — отказ с номером строки (с 1), без исключения."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _refused(f"файл журнала не читается: {type(exc).__name__}")
    entries = []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    for number, raw in enumerate(lines, 1):
        try:
            entry = json.loads(raw)
        except ValueError:
            return _refused(f"строка {number}: не разбирается как JSON", line=number)
        problem = _check_entry(entry)
        if problem:
            return _refused(f"строка {number}: {problem}", line=number)
        entries.append(entry)
    return {"status": "ok", "entries": entries}


# ---------- replay ----------

def replay(entry) -> dict:
    """Повторяет вызов по записи и сравнивает хеш выхода: match | mismatch | refused | error."""
    problem = _check_entry(entry)
    if problem:
        return _refused(problem)
    if entry["fn"] not in REGISTRY:
        return _refused(f"функция {entry['fn']!r} не входит в реестр журнала")
    versions_match = (entry["mvp_version"], entry["core_tag"]) == (VERSION, CORE_TAG)
    try:
        result = REGISTRY[entry["fn"]][0](entry["request"])
    except Exception as exc:          # воспроизведение не должно ронять вызывающего; текст ошибки может содержать пути
        return {"status": "error", "error_type": type(exc).__name__, "expected": entry["output_hash"],
                "versions_match": versions_match}
    got = output_hash(result)
    expected = entry["output_hash"]
    changed = sorted(name for name, item in _input_hashes(result).items()
                     if name in entry["input_sha256"] and entry["input_sha256"][name]["sha256"] != item["sha256"])
    out = {"status": "match" if got == expected else "mismatch", "fn": entry["fn"], "expected": expected, "got": got,
           "versions_match": versions_match, "inputs_changed": changed}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_mvp.journal")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="воспроизвести записи журнала и сравнить хеш выхода")
    rp.add_argument("file")
    rp.add_argument("--line", type=int, help="только строка с этим номером (с 1)")
    args = ap.parse_args(argv)
    data = read_journal(args.file)
    if data["status"] != "ok":
        print(f"отказ: {data['refusal_reason']}", file=sys.stderr)
        return 2
    code = 0
    for number, entry in enumerate(data["entries"], 1):
        if args.line is not None and number != args.line:
            continue
        r = replay(entry)
        print(f"строка {number} {entry['fn']}: {r['status']}")
        if r["status"] != "match":
            code = 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
