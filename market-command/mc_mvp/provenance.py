"""Происхождение результата MVP: версия mc_mvp, тег ядра, sha256 входов."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import CORE_TAG, VERSION

ROOT = Path(__file__).resolve().parents[1]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_obj(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def provenance(inputs: dict[str, str], params: dict | None = None) -> dict:
    """inputs: {имя: путь относительно корня репозитория} → sha256 каждого файла."""
    return {"mvp_version": VERSION, "core_tag": CORE_TAG,
            "inputs": {k: {"path": v, "sha256": sha256_file(ROOT / v)} for k, v in sorted(inputs.items())},
            "params": params or {}}
