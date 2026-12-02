"""Журнал протокола выборки по тексту mc_blindspot/PROTOCOL.md (своя сборка; проверку делает только продукт).

Формат записи журнала и хеш цепочки — по разделу «Файлы»: entry_hash = sha256(prev_hash + канонический JSON
записи без entry_hash); канонизация и нулевой хеш — `mc_contracts.hashing` (так названо в протоколе). Жребий:
порядок записей = возрастание HMAC-SHA256(ключ = bytes.fromhex(зерно), сообщение = идентификатор UTF-8), при
равенстве — по идентификатору; выборка = первые n.
"""
from __future__ import annotations

import copy
import hashlib
import hmac

from mc_contracts import hashing


def frame_ids(N0: int, tag: str) -> list[str]:
    return [f"{tag}_{i:06d}" for i in range(N0)]


def frame_hash(ids: list[str]) -> str:
    return "sha256:" + hashlib.sha256(hashing.canonical(ids)).hexdigest()


def draw(ids: list[str], seed_hex: str, n: int) -> list[str]:
    key = bytes.fromhex(seed_hex)
    keyed = sorted(((hmac.new(key, i.encode("utf-8"), hashlib.sha256).digest(), i) for i in ids))
    return [i for _, i in keyed[:n]]


def results_hash(records: list[dict]) -> str:
    return "sha256:" + hashlib.sha256(hashing.canonical([[r["id"], r["reference_positive"]] for r in records])).hexdigest()


def chain(protocol_id: str, events: list[tuple[str, str, str, dict]]) -> list[dict]:
    """events: (время, сторона, событие, data) в порядке журнала."""
    out, prev = [], hashing.GENESIS
    for seq, (at, actor, ev, data) in enumerate(events, 1):
        e = {"seq": seq, "protocol_id": protocol_id, "at": at, "actor": actor, "event": ev, "data": data,
             "prev_hash": prev}
        e["entry_hash"] = hashing.entry_hash(e)
        out.append(e)
        prev = e["entry_hash"]
    return out


LISTER, SEEDER, AUDITOR = "w2_сторона_списка", "w2_сторона_зерна", "w2_аудитор"
T = ["2026-11-20T08:00:00Z", "2026-11-20T09:00:00Z", "2026-11-20T10:00:00Z", "2026-11-21T08:00:00Z"]


def build(pid: str, ids: list[str], positives: set[str], n: int, alpha: float, fs: int, seed_hex: str,
          violation: str | None = None) -> dict:
    """Журнал из трёх частей {frame, log, results}. violation — вид подложенного нарушения (или None)."""
    fh = frame_hash(ids)
    sample = draw(ids, seed_hex, n)
    recs = [{"id": i, "reference_positive": i in positives} for i in sample]
    frame = {"kind": "blindspot_audit_frame", "format_version": "1", "frame_id": pid, "synthetic": True, "ids": list(ids)}
    results = {"kind": "blindspot_audit_results", "format_version": "1", "protocol_id": pid, "synthetic": True,
               "records": recs}
    ev_frame = (T[0], LISTER, "frame_committed", {"frame_hash": fh, "frame_size": len(ids)})
    ev_design = (T[1], AUDITOR, "design_fixed", {"n": n, "alpha": alpha, "family_size": fs})
    ev_seed = (T[2], SEEDER, "seed_received", {"seed": seed_hex, "frame_hash_seen": fh})
    ev_view = (T[3], AUDITOR, "results_viewed", {"checked": n, "results_hash": results_hash(recs)})
    events = [ev_frame, ev_design, ev_seed, ev_view]
    tamper = False
    if violation == "seed_before_frame":
        events = [ev_design, (T[1], SEEDER, "seed_received", {"seed": seed_hex, "frame_hash_seen": fh}),
                  (T[2], LISTER, "frame_committed", ev_frame[3]), ev_view]
    elif violation == "record_replaced":
        spare = next(i for i in ids if i not in set(sample))
        recs = list(recs)
        recs[0] = {"id": spare, "reference_positive": spare in positives}
        results["records"] = recs
        events[3] = (T[3], AUDITOR, "results_viewed", {"checked": n, "results_hash": results_hash(recs)})
    elif violation == "n_changed_after_results":
        events.append(("2026-11-22T08:00:00Z", AUDITOR, "design_fixed", {"n": n + 50, "alpha": alpha, "family_size": fs}))
    elif violation == "two_looks":
        events.append(("2026-11-22T08:00:00Z", AUDITOR, "results_viewed", dict(ev_view[3])))
    elif violation == "frame_changed_after_seed":
        frame["ids"] = list(ids) + [f"extra_{pid}"]
    elif violation == "same_party":
        events[2] = (T[2], LISTER, "seed_received", ev_seed[3])
    elif violation == "wrong_frame_hash_seen":
        events[2] = (T[2], SEEDER, "seed_received", {"seed": seed_hex, "frame_hash_seen": "sha256:" + "ab" * 32})
    log_entries = chain(pid, events)
    if violation == "chain_broken":
        log_entries = copy.deepcopy(log_entries)
        log_entries[1]["data"]["n"] = n + 1          # правка без пересчёта хеша
    log = {"kind": "blindspot_protocol_log", "format_version": "1", "protocol_id": pid, "synthetic": True,
           "entries": log_entries}
    return {"frame": frame, "log": log, "results": results,
            "k": sum(1 for r in recs if r["reference_positive"]), "sample": sample}
