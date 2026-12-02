"""Канонизация и хеши записей.

v0: канонический JSON = json.dumps(sort_keys=True, separators=(",", ":"),
ensure_ascii=False, allow_nan=False) в UTF-8. Ограничение: представление
чисел с плавающей точкой совпадает только между реализациями на Python.
Реализация на другом языке должна перейти на RFC 8785 (JCS) — задача v0.2.
"""
from __future__ import annotations

import hashlib
import json

GENESIS = "sha256:" + "0" * 64


def canonical(obj) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(record: dict) -> str:
    """Хеш записи без поля content_hash."""
    body = {k: v for k, v in record.items() if k != "content_hash"}
    return "sha256:" + sha256_hex(canonical(body))


def entry_hash(entry: dict) -> str:
    """Хеш записи журнала: sha256(prev_hash + canonical(запись без entry_hash))."""
    body = {k: v for k, v in entry.items() if k != "entry_hash"}
    return "sha256:" + sha256_hex(entry["prev_hash"].encode("utf-8") + canonical(body))
