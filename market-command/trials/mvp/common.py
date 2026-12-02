"""Общее для испытаний W2: зёрна по протоколу, хеши, происхождение, безопасный вызов продукта, отчёт."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import signal
import subprocess
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PROTOCOL = HERE / "PROTOCOL.md"
EVIDENCE = ROOT / "evidence" / "w2" / "mvp"
FROZEN = EVIDENCE / "frozen_protocol.json"
SNAPSHOT_CSV = "data/tidy/siat_1329_20261125.csv"
CALL_TIMEOUT_S = 120


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def jsonable(obj):
    """Нечисловые float (NaN, ±inf) — строками: мусорный ввод испытаний должен хешироваться и печататься."""
    if isinstance(obj, float) and not math.isfinite(obj):
        return repr(obj)
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    return obj


def canonical(obj) -> bytes:
    return json.dumps(jsonable(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False, default=str).encode("utf-8")


def sha256_obj(obj) -> str:
    return sha256_bytes(canonical(obj))


# ---------------------------------------------------------------- зёрна

def protocol_root() -> str:
    """root = sha256 байтов PROTOCOL.md (раздел 0 протокола)."""
    return sha256_file(PROTOCOL)


def case_rng(root: str, func: str, set_id: str, i: int) -> random.Random:
    d = hashlib.sha256(f"{root}:{func}:{set_id}:{i}".encode("utf-8")).digest()[:8]
    return random.Random(int.from_bytes(d, "big"))


def check_frozen(write_if_absent: bool) -> dict:
    """Сверка неизменности протокола после первого прогона (раздел 0)."""
    cur = {"protocol_sha256": protocol_root()}
    if FROZEN.exists():
        rec = json.loads(FROZEN.read_text(encoding="utf-8"))
        if rec["protocol_sha256"] != cur["protocol_sha256"]:
            raise SystemExit(f"PROTOCOL.md изменён после первого прогона: {rec['protocol_sha256']} != "
                             f"{cur['protocol_sha256']}; прогон не запускается")
        return rec
    if not write_if_absent:
        return cur
    rec = {"protocol_sha256": cur["protocol_sha256"], "protocol_commit": git("log", "-n", "1", "--format=%H", "--",
                                                                            "trials/mvp/PROTOCOL.md"),
           "first_run_at_commit": git("rev-parse", "HEAD")}
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    FROZEN.write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return rec


# ---------------------------------------------------------------- происхождение

def git(*args: str) -> str | None:
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None


def mvp_version(root: Path = ROOT) -> dict:
    files = sorted((root / "mc_mvp").glob("*.py"))
    ver = None
    for line in (root / "mc_mvp" / "__init__.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("VERSION"):
            ver = line.split("=", 1)[1].strip().strip("\"'")
    return {"VERSION": ver, "files": {f.name: sha256_file(f) for f in files}}


def run_header(func: str) -> dict:
    return {
        "kind": "w2_mvp_trial", "function": func,
        "protocol": {"path": "trials/mvp/PROTOCOL.md", "sha256": protocol_root()},
        "trials_branch_head": git("rev-parse", "HEAD"),
        "integration_head": git("rev-parse", "integration"),
        "integration_merged": git("merge-base", "--is-ancestor", "integration", "HEAD") == "" ,
        "mc_mvp": mvp_version(),
        "generator_files": {p.name: sha256_file(p) for p in sorted(HERE.glob("*.py"))},
    }


# ---------------------------------------------------------------- вызов продукта

class _Timeout(Exception):
    pass


def _alarm(signum, frame):
    raise _Timeout()


def safe_call(fn, *args, timeout: int = CALL_TIMEOUT_S, **kw) -> dict:
    """Вызов функции продукта: {"ok": bool, "result"|"error", "seconds"}. Сбой — провал случая."""
    old = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(timeout)
    t0 = time.perf_counter()
    try:
        res = fn(*args, **kw)
        return {"ok": True, "result": res, "seconds": time.perf_counter() - t0}
    except _Timeout:
        return {"ok": False, "error": f"timeout {timeout} s", "seconds": time.perf_counter() - t0}
    except BaseException as exc:  # noqa: BLE001 — любой сбой продукта = провал случая
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "trace": traceback.format_exc()[-2000:], "seconds": time.perf_counter() - t0}
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


# ---------------------------------------------------------------- снимок (свой читатель CSV)

def read_snapshot(path: Path | None = None) -> dict:
    """{товар: {"unit": ..., "values": {"ГГГГ-ММ": float}}} по строкам месячных периодов."""
    path = path or (ROOT / SNAPSHOT_CSV)
    out: dict = {}
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            m = r["period_start"][:7]
            s = out.setdefault(r["product"], {"unit": r["unit"], "region": r["region"],
                                              "variable": r["variable"], "values": {}})
            s["values"][m] = float(r["value"])
    return out


def month_index(m: str) -> int:
    y, mm = int(m[:4]), int(m[5:7])
    return 12 * y + mm - 1


def month_of(i: int) -> str:
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def months_between(a: str, b: str) -> list[str]:
    return [month_of(i) for i in range(month_index(a), month_index(b) + 1)]


# ---------------------------------------------------------------- отчёт

def write_evidence(func: str, doc: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    p = EVIDENCE / f"trial_{func}.json"
    p.write_text(json.dumps(jsonable(doc), ensure_ascii=False, indent=1, sort_keys=False, default=str,
                            allow_nan=False) + "\n",
                 encoding="utf-8")
    return p
