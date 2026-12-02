"""Протокол выборки BLINDSPOT: фиксация списка, жребий, журнал событий, проверка предпосылок.

Форматы файлов и правила проверки описаны в mc_blindspot/PROTOCOL.md.

    python -m mc_blindspot.protocol commit <список.json>
    python -m mc_blindspot.protocol draw <список.json> --seed <hex> --n <объём>
    python -m mc_blindspot.protocol append <журнал.json> --protocol-id <id> --at <время UTC> \\
        --actor <сторона> --event <событие> --data '<json>'

Жребий: порядок записей = возрастание HMAC-SHA256(зерно, идентификатор записи), выборка = первые n.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import re
import sys
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from mc_contracts.hashing import GENESIS, canonical, entry_hash, sha256_hex

FORMAT_VERSION = "1"
FRAME_KIND = "blindspot_audit_frame"
LOG_KIND = "blindspot_protocol_log"
RESULTS_KIND = "blindspot_audit_results"
CHECK_KIND = "blindspot_protocol_check"

# Предпосылки гарантии, которые проверяются протоколом (правило S1, mc_contracts/README.md).
PRECONDITIONS = ("frame_committed_before_seed", "sample_matches_committed_draw", "fixed_n_no_interim_looks")
# Предпосылка, которую протокол не проверяет: она всегда остаётся заявленной.
NOT_COVERED = "reference_procedure_error_free"

EVENTS = ("frame_committed", "design_fixed", "seed_received", "results_viewed")
DATA_KEYS = {
    "frame_committed": ("frame_hash", "frame_size"),
    "design_fixed": ("n", "alpha", "family_size"),
    "seed_received": ("seed", "frame_hash_seen"),
    "results_viewed": ("checked", "results_hash"),
}
ENTRY_KEYS = ("seq", "protocol_id", "at", "actor", "event", "data", "prev_hash", "entry_hash")

ID_RE = re.compile(r"^[a-z0-9_]{1,60}$")
HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SEED_RE = re.compile(r"^(?:[0-9a-f]{2}){16,}$")  # не меньше 16 байт в шестнадцатеричной записи


class ProtocolFormatError(ValueError):
    """Файл протокола не соответствует формату: проверка невозможна, файл проверки не создаётся."""


def _fail(message: str):
    raise ProtocolFormatError(message)


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _is_text(x) -> bool:
    return isinstance(x, str) and bool(x)


def _is_ts(x) -> bool:
    if not isinstance(x, str):
        return False
    try:
        datetime.strptime(x, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _header(doc, kind: str, what: str) -> None:
    if not isinstance(doc, dict):
        _fail(f"{what}: ожидается объект JSON")
    if doc.get("kind") != kind:
        _fail(f"{what}: поле kind должно быть {kind!r}")
    if doc.get("format_version") != FORMAT_VERSION:
        _fail(f"{what}: поддерживается format_version {FORMAT_VERSION!r}")


# ---------- хеши и жребий ----------

def frame_hash(ids: list[str]) -> str:
    """Фиксация списка: хеш списка идентификаторов в том порядке, в каком он записан."""
    return "sha256:" + sha256_hex(canonical(list(ids)))


def results_hash(records: list[dict]) -> str:
    """Хеш результатов проверки: список пар (идентификатор, результат эталонной процедуры)."""
    return "sha256:" + sha256_hex(canonical([[r["id"], r["reference_positive"]] for r in records]))


def file_sha256(path: Path) -> str:
    """sha256 байтов файла: то же значение записывает scripts/seal.py commit."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def draw_key(seed_hex: str, record_id: str) -> bytes:
    """Ключ жребия записи: HMAC-SHA256(зерно, идентификатор)."""
    return hmac.digest(bytes.fromhex(seed_hex), record_id.encode("utf-8"), "sha256")


@lru_cache(maxsize=8)
def _ordered(ids: tuple, seed_hex: str) -> tuple:
    key = bytes.fromhex(seed_hex)
    digest = hmac.digest
    keyed = [(digest(key, rid.encode("utf-8"), "sha256"), rid) for rid in ids]
    keyed.sort()
    return tuple(rid for _, rid in keyed)


def draw_order(ids: list[str], seed_hex: str) -> list[str]:
    """Порядок жребия: возрастание HMAC-SHA256(зерно, идентификатор); при равенстве — по идентификатору."""
    if not isinstance(seed_hex, str) or not SEED_RE.match(seed_hex):
        _fail("зерно: ожидается шестнадцатеричная строка в нижнем регистре, не меньше 16 байт")
    return list(_ordered(tuple(ids), seed_hex))


def draw(ids: list[str], seed_hex: str, n: int) -> list[str]:
    """Выборка: первые n записей порядка жребия."""
    if not _is_int(n) or not 0 <= n <= len(ids):
        _fail("объём выборки: ожидается целое от 0 до размера списка")
    return draw_order(ids, seed_hex)[:n]


# ---------- разбор файлов ----------

def frame_ids(doc) -> list[str]:
    _header(doc, FRAME_KIND, "список записей")
    ids = doc.get("ids")
    if not isinstance(ids, list) or not ids:
        _fail("список записей: поле ids должно быть непустым списком")
    unique = set(ids) if set(map(type, ids)) == {str} else None      # проверка типов без цикла на Python
    if unique is None or "" in unique:
        _fail("список записей: идентификаторы должны быть непустыми строками")
    if len(unique) != len(ids):
        _fail("список записей: идентификаторы повторяются")
    return ids


def _check_event_data(event: str, data, where: str) -> None:
    if not isinstance(data, dict) or set(data) != set(DATA_KEYS[event]):
        _fail(f"{where}: для события {event} ожидаются поля {list(DATA_KEYS[event])}")
    if event == "frame_committed":
        if not (isinstance(data["frame_hash"], str) and HASH_RE.match(data["frame_hash"])):
            _fail(f"{where}: frame_hash должен иметь вид sha256:<64 знака>")
        if not _is_int(data["frame_size"]) or data["frame_size"] < 1:
            _fail(f"{where}: frame_size должен быть целым не меньше 1")
    elif event == "design_fixed":
        if not _is_int(data["n"]) or data["n"] < 1:
            _fail(f"{where}: n должен быть целым не меньше 1")
        alpha = data["alpha"]
        if isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not 0 < alpha < 1:
            _fail(f"{where}: alpha должен быть числом в интервале (0, 1)")
        if not _is_int(data["family_size"]) or data["family_size"] < 1:
            _fail(f"{where}: family_size должен быть целым не меньше 1")
    elif event == "seed_received":
        if not (isinstance(data["seed"], str) and SEED_RE.match(data["seed"])):
            _fail(f"{where}: seed — шестнадцатеричная строка в нижнем регистре, не меньше 16 байт")
        if not (isinstance(data["frame_hash_seen"], str) and HASH_RE.match(data["frame_hash_seen"])):
            _fail(f"{where}: frame_hash_seen должен иметь вид sha256:<64 знака>")
    else:
        if not _is_int(data["checked"]) or data["checked"] < 0:
            _fail(f"{where}: checked должен быть неотрицательным целым")
        if not (isinstance(data["results_hash"], str) and HASH_RE.match(data["results_hash"])):
            _fail(f"{where}: results_hash должен иметь вид sha256:<64 знака>")


def log_entries(doc) -> list[dict]:
    _header(doc, LOG_KIND, "журнал протокола")
    if not (isinstance(doc.get("protocol_id"), str) and ID_RE.match(doc["protocol_id"])):
        _fail("журнал протокола: protocol_id должен соответствовать ^[a-z0-9_]{1,60}$")
    entries = doc.get("entries")
    if not isinstance(entries, list):
        _fail("журнал протокола: поле entries должно быть списком")
    for i, e in enumerate(entries):
        where = f"журнал протокола, запись {i + 1}"
        if not isinstance(e, dict) or set(e) != set(ENTRY_KEYS):
            _fail(f"{where}: ожидаются поля {list(ENTRY_KEYS)}")
        if not _is_int(e["seq"]):
            _fail(f"{where}: seq должен быть целым")
        if not _is_text(e["protocol_id"]) or not _is_text(e["actor"]):
            _fail(f"{where}: protocol_id и actor должны быть непустыми строками")
        if not _is_ts(e["at"]):
            _fail(f"{where}: at должно быть временем UTC вида ГГГГ-ММ-ДДTчч:мм:ссZ")
        if e["event"] not in EVENTS:
            _fail(f"{where}: неизвестное событие {e['event']!r}; допустимы {list(EVENTS)}")
        for key in ("prev_hash", "entry_hash"):
            if not (isinstance(e[key], str) and HASH_RE.match(e[key])):
                _fail(f"{where}: {key} должен иметь вид sha256:<64 знака>")
        _check_event_data(e["event"], e["data"], where)
    return entries


def result_records(doc) -> list[dict]:
    _header(doc, RESULTS_KIND, "результаты проверки")
    if not (isinstance(doc.get("protocol_id"), str) and ID_RE.match(doc["protocol_id"])):
        _fail("результаты проверки: protocol_id должен соответствовать ^[a-z0-9_]{1,60}$")
    records = doc.get("records")
    if not isinstance(records, list):
        _fail("результаты проверки: поле records должно быть списком")
    for i, r in enumerate(records):
        if not isinstance(r, dict) or set(r) != {"id", "reference_positive"}:
            _fail(f"результаты проверки, запись {i + 1}: ожидаются поля id и reference_positive")
        if not _is_text(r["id"]) or not isinstance(r["reference_positive"], bool):
            _fail(f"результаты проверки, запись {i + 1}: id — строка, reference_positive — true или false")
    return records


# ---------- построение файлов ----------

def new_frame(frame_id: str, ids: list[str], synthetic: bool = False) -> dict:
    doc = {"kind": FRAME_KIND, "format_version": FORMAT_VERSION, "frame_id": frame_id,
           "synthetic": synthetic, "ids": list(ids)}
    frame_ids(doc)
    return doc


def new_log(protocol_id: str, synthetic: bool = False) -> dict:
    if not ID_RE.match(protocol_id):
        _fail("protocol_id должен соответствовать ^[a-z0-9_]{1,60}$")
    return {"kind": LOG_KIND, "format_version": FORMAT_VERSION, "protocol_id": protocol_id,
            "synthetic": synthetic, "entries": []}


def append_event(log: dict, at: str, actor: str, event: str, data: dict) -> dict:
    """Дописывает событие в конец журнала и продолжает цепочку хешей."""
    if event not in EVENTS:
        _fail(f"неизвестное событие {event!r}; допустимы {list(EVENTS)}")
    if not _is_ts(at) or not _is_text(actor):
        _fail("событие: at — время UTC вида ГГГГ-ММ-ДДTчч:мм:ссZ, actor — непустая строка")
    _check_event_data(event, data, f"событие {event}")
    entries = log["entries"]
    entry = {"seq": len(entries) + 1, "protocol_id": log["protocol_id"], "at": at, "actor": actor,
             "event": event, "data": dict(data),
             "prev_hash": entries[-1]["entry_hash"] if entries else GENESIS}
    entry["entry_hash"] = entry_hash(entry)
    entries.append(entry)
    return entry


def new_results(protocol_id: str, records: list[dict], synthetic: bool = False) -> dict:
    doc = {"kind": RESULTS_KIND, "format_version": FORMAT_VERSION, "protocol_id": protocol_id,
           "synthetic": synthetic, "records": [dict(r) for r in records]}
    result_records(doc)
    return doc


# ---------- проверка ----------

def log_integrity_problems(log: dict) -> list[str]:
    """Нарушения целостности журнала: нумерация, время, принадлежность протоколу, цепочка хешей."""
    problems, prev, prev_at = [], GENESIS, None
    for i, e in enumerate(log["entries"]):
        if e["seq"] != i + 1:
            problems.append(f"запись {i + 1}: ожидался seq={i + 1}, найден {e['seq']}")
        if e["protocol_id"] != log["protocol_id"]:
            problems.append(f"запись {i + 1}: относится к протоколу {e['protocol_id']}, а не {log['protocol_id']}")
        if prev_at is not None and e["at"] < prev_at:
            problems.append(f"запись {i + 1}: время раньше предыдущей записи")
        if e["prev_hash"] != prev:
            problems.append(f"запись {i + 1}: prev_hash не совпадает с хешем предыдущей записи")
        if entry_hash(e) != e["entry_hash"]:
            problems.append(f"запись {i + 1}: entry_hash не соответствует содержимому")
        prev, prev_at = e["entry_hash"], e["at"]
    return problems


def _seqs(entries: list[dict]) -> str:
    return ", ".join(str(e["seq"]) for e in entries)


def verify(frame_doc: dict, log_doc: dict, results_doc: dict) -> dict:
    """Проверяет предпосылки протокола по списку, журналу и фактически проверенным записям.

    Возвращает тело файла проверки (без путей и content_hash). Каждая из трёх предпосылок
    получает verified или violated; причины нарушения перечислены в reasons.
    """
    ids = frame_ids(frame_doc)
    entries = log_entries(log_doc)
    records = result_records(results_doc)
    if results_doc["protocol_id"] != log_doc["protocol_id"]:
        _fail("журнал и результаты проверки относятся к разным протоколам")

    commits, designs, seeds, looks = ([e for e in entries if e["event"] == name] for name in EVENTS)
    actual_frame = frame_hash(ids)
    actual_results = results_hash(records)
    checked = [r["id"] for r in records]
    positives = sum(1 for r in records if r["reference_positive"])
    committed = commits[0]["data"]["frame_hash"] if commits else None
    frame_is_committed = committed is not None and committed == actual_frame
    design = dict(designs[0]["data"]) if designs else None
    n_fixed = design["n"] if design else None
    first_seed = seeds[0] if seeds else None
    first_look = looks[0] if looks else None
    broken = [f"журнал протокола не прошёл проверку целостности: {p}" for p in log_integrity_problems(log_doc)]

    # --- frame_committed_before_seed ---
    r1 = list(broken)
    if not commits:
        r1.append("в журнале нет события frame_committed: список не зафиксирован")
    if len(commits) > 1:
        r1.append(f"фиксаций списка {len(commits)} (seq {_seqs(commits)}); допускается одна")
    if not seeds:
        r1.append("в журнале нет события seed_received")
    if commits and first_seed:
        late = [c for c in commits if c["seq"] > first_seed["seq"]]
        if late:
            r1.append(f"фиксация списка (seq {_seqs(late)}) записана после получения зерна (seq {first_seed['seq']})")
    if commits and not frame_is_committed:
        r1.append(f"предъявленный список не совпадает с зафиксированным: хеш списка {actual_frame}, "
                  f"в фиксации {committed}")
    if commits and commits[0]["data"]["frame_size"] != len(ids):
        r1.append(f"размер предъявленного списка {len(ids)} не равен зафиксированному "
                  f"{commits[0]['data']['frame_size']}")
    for s in seeds:
        if committed is not None and s["data"]["frame_hash_seen"] != committed:
            r1.append(f"зерно (seq {s['seq']}) выдано под другой хеш списка: {s['data']['frame_hash_seen']}")
    if commits and first_seed and commits[0]["actor"] == first_seed["actor"]:
        r1.append("зерно выдано той же стороной, которая зафиксировала список")

    # --- sample_matches_committed_draw ---
    r2 = list(broken)
    if len(seeds) != 1:
        r2.append(f"событий seed_received: {len(seeds)}; жребий определён только при одном зерне")
    if not frame_is_committed:
        r2.append("жребий по зафиксированному списку восстановить нельзя: фиксации нет или предъявленный "
                  "список с ней не совпадает")
    if not checked:
        r2.append("нет проверенных записей")
    if len(set(checked)) != len(checked):
        r2.append(f"среди проверенных записей есть повторы: записей {len(checked)}, различных {len(set(checked))}")
    sample_hash = None
    if first_seed and checked:
        expected = draw_order(ids, first_seed["data"]["seed"])[:len(checked)]
        sample_hash = "sha256:" + sha256_hex(canonical(expected))
        checked_set, expected_set = set(checked), set(expected)
        missing = [x for x in expected if x not in checked_set]
        extra = sorted(checked_set - expected_set)
        if missing or extra:
            r2.append(f"проверенные записи не совпадают с первыми {len(checked)} записями жребия: "
                      f"не проверено записей жребия {len(missing)} (например {missing[:3]}), "
                      f"проверено записей вне жребия {len(extra)} (например {extra[:3]})")

    # --- fixed_n_no_interim_looks ---
    r3 = list(broken)
    if not designs:
        r3.append("объём не зафиксирован: в журнале нет события design_fixed")
    for d in designs[1:]:
        after = first_look is not None and d["seq"] > first_look["seq"]
        r3.append(f"повторная фиксация объёма и уровня (seq {d['seq']}): было {designs[0]['data']}, стало "
                  f"{d['data']}" + ("; изменение сделано после просмотра результатов" if after else ""))
    if designs and first_seed and designs[0]["seq"] > first_seed["seq"]:
        r3.append("объём зафиксирован после получения зерна: порядок жребия уже был известен")
    if designs and first_look and designs[0]["seq"] > first_look["seq"]:
        r3.append("объём зафиксирован после просмотра результатов")
    if n_fixed is not None and n_fixed > len(ids):
        r3.append(f"зафиксированный объём {n_fixed} больше списка {len(ids)}")
    if not looks:
        r3.append("в журнале нет события results_viewed: единственный просмотр результатов не подтверждён")
    if len(looks) > 1:
        r3.append(f"просмотров результатов {len(looks)} (seq {_seqs(looks)}); при фиксированном объёме допускается один")
    for look in looks:
        seen = look["data"]["checked"]
        if n_fixed is not None and seen != n_fixed:
            what = "промежуточный просмотр" if seen < n_fixed else "просмотр сверх зафиксированного объёма"
            r3.append(f"{what} (seq {look['seq']}): проверено {seen} при зафиксированном объёме {n_fixed}")
        if first_seed and look["seq"] < first_seed["seq"]:
            r3.append(f"просмотр результатов (seq {look['seq']}) записан раньше получения зерна")
    if n_fixed is not None and len(checked) != n_fixed:
        r3.append(f"предъявлено проверенных записей {len(checked)} при зафиксированном объёме {n_fixed}")
    if looks and looks[-1]["data"]["results_hash"] != actual_results:
        r3.append("предъявленные результаты не совпадают с зафиксированными при просмотре: "
                  f"хеш результатов {actual_results}, в журнале {looks[-1]['data']['results_hash']}")

    covers = {
        "frame_committed_before_seed": "одна фиксация списка до зерна; предъявленный список совпадает с фиксацией; "
                                       "зерно выдано под этот хеш списка другой стороной",
        "sample_matches_committed_draw": "одно зерно; проверенные записи равны первым записям жребия по "
                                         "зафиксированному списку и зерну, без повторов",
        "fixed_n_no_interim_looks": "одна фиксация объёма и уровня до зерна и до результатов; один просмотр "
                                    "результатов на полном объёме; предъявленные результаты равны просмотренным",
    }
    preconditions = [{"name": name, "status": "violated" if reasons else "verified", "reasons": reasons,
                      "covers": covers[name]}
                     for name, reasons in zip(PRECONDITIONS, (r1, r2, r3))]

    def actor_of(group):
        return group[0]["actor"] if group else None

    return {
        "kind": CHECK_KIND,
        "format_version": FORMAT_VERSION,
        "protocol_id": log_doc["protocol_id"],
        "synthetic": any(bool(d.get("synthetic")) for d in (frame_doc, log_doc, results_doc)),
        "design": design,
        "counts": {"N0": len(ids), "n": len(checked), "k": positives},
        "frame": {"frame_hash": actual_frame, "committed_frame_hash": committed, "size": len(ids)},
        "log": {"entries": len(entries), "head_hash": entries[-1]["entry_hash"] if entries else GENESIS,
                "events": [e["event"] for e in entries]},
        "results": {"results_hash": actual_results, "checked": len(checked), "reference_positive": positives},
        "draw": {"rule": "возрастание HMAC-SHA256(зерно, идентификатор); выборка — первые записи",
                 "seed_sha256": sha256_hex(bytes.fromhex(first_seed["data"]["seed"])) if first_seed else None,
                 "expected_sample_hash": sample_hash},
        "roles": {"frame_committed_by": actor_of(commits), "design_fixed_by": actor_of(designs),
                  "seed_provided_by": actor_of(seeds), "results_viewed_by": actor_of(looks)},
        "preconditions": preconditions,
        "not_covered": [{"name": NOT_COVERED, "status": "declared",
                         "note": "эталонная процедура протоколом не проверяется; предпосылка остаётся заявленной"}],
        "all_verified": all(p["status"] == "verified" for p in preconditions),
    }


# ---------- командная строка ----------

def _load(path: str):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, doc) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_blindspot.protocol", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("commit", help="хеш списка для события frame_committed")
    c.add_argument("frame")
    d = sub.add_parser("draw", help="выборка: первые n записей жребия")
    d.add_argument("frame")
    d.add_argument("--seed", required=True)
    d.add_argument("--n", required=True, type=int)
    a = sub.add_parser("append", help="дописать событие в журнал протокола")
    a.add_argument("log")
    a.add_argument("--protocol-id")
    a.add_argument("--at", required=True)
    a.add_argument("--actor", required=True)
    a.add_argument("--event", required=True, choices=EVENTS)
    a.add_argument("--data", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "commit":
            ids = frame_ids(_load(args.frame))
            print(json.dumps({"frame_hash": frame_hash(ids), "frame_size": len(ids),
                              "file_sha256": file_sha256(args.frame)}, ensure_ascii=False, indent=2))
        elif args.cmd == "draw":
            print(json.dumps(draw(frame_ids(_load(args.frame)), args.seed, args.n), ensure_ascii=False, indent=2))
        else:
            path = Path(args.log)
            if path.exists():
                log = _load(args.log)
                log_entries(log)
                if args.protocol_id and args.protocol_id != log["protocol_id"]:
                    _fail("--protocol-id не совпадает с журналом")
            else:
                if not args.protocol_id:
                    _fail("для нового журнала нужен --protocol-id")
                log = new_log(args.protocol_id)
            entry = append_event(log, args.at, args.actor, args.event, json.loads(args.data))
            write_json(path, log)
            print(f"seq {entry['seq']}: {entry['event']}, entry_hash {entry['entry_hash']}")
    except (OSError, ValueError) as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
