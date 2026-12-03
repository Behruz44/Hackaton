"""Demo documents and statements (FICTIONAL DATA): data/ai_demo_docs/index.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = ROOT / "data" / "ai_demo_docs"


def read_text(name: str) -> str:
    """Text as stored, with line endings normalized to LF (the input sha256 does not depend on a Windows checkout)."""
    return (DEMO_DIR / name).read_bytes().decode("utf-8").replace("\r\n", "\n")


def index() -> dict[str, Any]:
    """Return the index of demo documents and statements."""
    data: dict[str, Any] = json.loads((DEMO_DIR / "index.json").read_text(encoding="utf-8"))
    return data


def documents() -> list[tuple[dict[str, Any], str]]:
    """[(meta, text)]; meta without the service keys `file` and `language`."""
    return [({k: v for k, v in d.items() if k not in ("file", "language")}, read_text(d["file"]))
            for d in index()["documents"]]


def statements() -> list[tuple[dict[str, Any], str]]:
    """Return [(meta, text)] of the demo statements."""
    return [({k: v for k, v in s.items() if k not in ("file", "language")}, read_text(s["file"]))
            for s in index()["statements"]]
