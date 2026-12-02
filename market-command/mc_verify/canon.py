"""Канонический JSON и хеши записей/журнала (правила хеширования из задания W7)."""
import hashlib
import json

ZERO_HASH = "sha256:" + "0" * 64


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def content_hash(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "content_hash"}
    return "sha256:" + hashlib.sha256(canonical(body)).hexdigest()


def entry_hash(entry: dict, prev_hash: str) -> str:
    body = {k: v for k, v in entry.items() if k != "entry_hash"}
    return "sha256:" + hashlib.sha256(prev_hash.encode("utf-8") + canonical(body)).hexdigest()


def rehash_records(doc: dict) -> None:
    """Пересчитать content_hash всех записей (для мутаций, где нарушение не про хеш)."""
    for r in doc.get("records", []):
        if isinstance(r, dict):
            r["content_hash"] = content_hash(r)


def rechain_journal(doc: dict) -> None:
    """Пересчитать prev_hash/entry_hash журнала по порядку записей."""
    prev = ZERO_HASH
    for e in doc.get("journal", []):
        e["prev_hash"] = prev
        e["entry_hash"] = entry_hash(e, prev)
        prev = e["entry_hash"]
