"""Рабочее место специалиста: реестр функций F1–F8, безопасный вызов модулей команд, самопроверка и журнал (F9).

    python -m mc_mvp.workbench            # самопроверка: замороженное ядро, данные, версии, модули; код 0 — PASS

Модули функций пишут разные команды (docs/MVP.md). Пока модуля нет в сборке, рабочее место показывает его как
«модуль в разработке» с объявленным интерфейсом, а не падает и не подставляет выдуманный результат. Сбой модуля во
время вызова — отказ с причиной (status = "refused", refusal_kind = "module_error"), а не исключение.

Журнал запусков — локальный файл JSON Lines: время, функция, параметры из белого списка формы, итог и sha256
результата. Адреса, имена, заголовки браузера и прочие сведения о человеке не пишутся.
"""
from __future__ import annotations

import importlib
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import CORE_TAG, VERSION
from .provenance import ROOT, sha256_file, sha256_obj

FREEZE = "protocol/freeze/core_freeze_1_0.json"

# функция специалиста -> модуль, вызываемые имена и интерфейс из docs/MVP.md
FUNCTIONS = {
    "F1": {"module": "catalog", "calls": ("list_series", "pairs"), "owner": "DATA",
           "interface": "catalog.list_series() -> list[dict]; catalog.pairs() -> list[dict]"},
    "F3": {"module": "screening_live", "calls": ("run",), "owner": "SCREEN",
           "interface": "screening_live.run(input_id, output_id, start, end) -> dict"},
    "F4": {"module": "investigate", "calls": ("run",), "owner": "PRODUCT",
           "interface": "investigate.run(pair_id, start, end, available: list[str]) -> dict"},
    "F5": {"module": "claims_live", "calls": ("check",), "owner": "PROOF",
           "interface": "claims_live.check(claim: dict) -> dict"},
    "F6": {"module": "blindspot_live", "calls": ("check",), "owner": "BLIND",
           "interface": "blindspot_live.check(claim: dict) -> dict"},
    "F7": {"module": "case_file", "calls": ("build",), "owner": "PRODUCT",
           "interface": "case_file.build(session: list[dict]) -> (html, bundle)"},
    "F8": {"module": "econ", "calls": ("note",), "owner": "ECON",
           "interface": "econ.note(pair_id) -> dict"},
    "EV": {"module": "evidence", "calls": ("check_claim", "check_case"), "owner": "EV",
           "interface": "evidence.check_claim(case, claim_id) -> dict; evidence.check_case(case) -> dict"},
}
IN_DEVELOPMENT = "модуль в разработке"
# файлы данных, без которых функции рабочего места не работают; хеш сверяется с замороженным манифестом
DATA_FILES = ("handoffs/w1/siat_1329_observations.json", "mc_model/real_pairs.json", "data/tidy/siat_1329_20261125.csv",
              "handoffs/w3/real_bread_flour1_202110_202210.json", "handoffs/w3/real_bread_flour1_202210_202310.json")


def module(function: str):
    """Модуль функции или None, если его нет в сборке (или он не импортируется)."""
    spec = FUNCTIONS[function]
    name = f"mc_mvp.{spec['module']}"
    try:
        mod = importlib.import_module(name)
    except ImportError:
        return None
    except Exception as exc:   # модуль есть, но падает при импорте: показывается как сбой, сервер работает
        print(f"mc_mvp.workbench: модуль {name} не импортируется: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None
    return mod if all(callable(getattr(mod, c, None)) for c in spec["calls"]) else None


def modules() -> list[dict]:
    """Состояние модулей функций: готов (импортируется и даёт объявленные вызовы) или в разработке."""
    out = []
    for fid, spec in FUNCTIONS.items():
        ok = module(fid) is not None
        out.append({"function": fid, "module": f"mc_mvp.{spec['module']}", "owner": spec["owner"],
                    "interface": spec["interface"], "state": "ready" if ok else "in_development",
                    "note": None if ok else IN_DEVELOPMENT})
    return out


def stub(function: str) -> dict:
    """Результат вызова функции, модуля которой ещё нет: отказ с видимой пометкой и объявленным интерфейсом."""
    spec = FUNCTIONS[function]
    return {"function": function, "status": "refused", "refusal_kind": "in_development",
            "refusal_reason": f"{IN_DEVELOPMENT}: mc_mvp.{spec['module']} (команда {spec['owner']}) ещё не принят в "
                              f"сборку; объявленный интерфейс — {spec['interface']}",
            "stub": True, "mvp_version": VERSION, "core_tag": CORE_TAG}


def call(function: str, name: str, *args, **kwargs) -> dict:
    """Вызов функции модуля команды: заглушка, если модуля нет; отказ с причиной, если модуль упал."""
    mod = module(function)
    if mod is None:
        return stub(function)
    try:
        result = getattr(mod, name)(*args, **kwargs)
    except Exception as exc:   # чужой модуль не должен ронять рабочее место
        return {"function": function, "status": "refused", "refusal_kind": "module_error",
                "refusal_reason": f"сбой модуля mc_mvp.{FUNCTIONS[function]['module']}.{name}: {type(exc).__name__}",
                "stub": False, "mvp_version": VERSION, "core_tag": CORE_TAG}
    if isinstance(result, list):
        return {"function": function, "status": "ok", "items": result}
    if not isinstance(result, dict):
        return {"function": function, "status": "refused", "refusal_kind": "module_error",
                "refusal_reason": f"mc_mvp.{FUNCTIONS[function]['module']}.{name} вернул не словарь", "stub": False}
    try:
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return {"function": function, "status": "refused", "refusal_kind": "module_error",
                "refusal_reason": f"результат mc_mvp.{FUNCTIONS[function]['module']}.{name} не является JSON",
                "stub": False}
    return result


# ---------- самопроверка (F9) ----------

def _freeze(root: Path) -> dict:
    path = root / FREEZE
    if not path.is_file():
        return {"manifest": FREEZE, "result": "FAIL", "reason": "нет манифеста заморозки", "files": 0,
                "changed": [], "missing": []}
    doc = json.loads(path.read_text(encoding="utf-8"))
    changed, missing = [], []
    for rel, want in sorted(doc["files"].items()):
        p = root / rel
        if not p.is_file():
            missing.append(rel)
        elif sha256_file(p) != want:
            changed.append(rel)
    ok = not changed and not missing
    return {"manifest": FREEZE, "name": doc.get("name"), "root": doc.get("root"), "files": len(doc["files"]),
            "changed": changed, "missing": missing, "result": "PASS" if ok else "FAIL",
            "reason": "без изменений" if ok else f"изменено {len(changed)}, нет {len(missing)}"}


def _data(root: Path, frozen: dict[str, str]) -> list[dict]:
    out = []
    for rel in DATA_FILES:
        p = root / rel
        got = sha256_file(p) if p.is_file() else None
        want = frozen.get(rel)
        out.append({"file": rel, "present": got is not None, "sha256": got, "frozen_sha256": want,
                    "result": "PASS" if got is not None and (want is None or got == want) else "FAIL"})
    return out


def versions() -> dict:
    from mc_contracts import SCHEMA_VERSION, VALIDATOR_VERSION
    from mc_core import CORE_VERSION
    from mc_model.declared import VERSION as MODEL_VERSION
    out = {"mvp": VERSION, "core_tag": CORE_TAG, "core": CORE_VERSION, "contracts_schema": SCHEMA_VERSION,
           "validator": VALIDATOR_VERSION, "model": MODEL_VERSION,
           "python": ".".join(str(x) for x in sys.version_info[:3])}
    try:
        from mc_demo import DEMO_VERSION
        out["demo"] = DEMO_VERSION
    except ImportError:
        out["demo"] = None
    return out


def selfcheck(root: Path = ROOT) -> dict:
    """Самопроверка при старте: замороженное ядро без изменений, данные на месте, версии, модули функций.

    Итог PASS, если ядро и данные в порядке; модули «в разработке» итог не роняют — они показаны отдельно."""
    freeze = _freeze(root)
    frozen = {}
    if (root / FREEZE).is_file():
        frozen = json.loads((root / FREEZE).read_text(encoding="utf-8"))["files"]
    data = _data(root, frozen)
    mods = modules()
    failed = (["freeze"] if freeze["result"] != "PASS" else []) + [d["file"] for d in data if d["result"] != "PASS"]
    return {"what": "самопроверка рабочего места при старте", "freeze": freeze, "data": data, "versions": versions(),
            "modules": mods, "modules_ready": sum(m["state"] == "ready" for m in mods), "modules_total": len(mods),
            "failed": failed, "result": "PASS" if not failed else "FAIL"}


# ---------- журнал запусков (F9) ----------

class Journal:
    """Журнал запусков функций: локальный файл JSON Lines, только время, функция, параметры формы и итог."""

    FIELDS = ("at", "function", "params", "query", "status", "refusal_kind", "result_sha256", "mvp_version")

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def append(self, function: str, params: dict, result: dict, query: dict | None = None) -> dict:
        """query — параметры формы как в адресе (только белый список): по ним запуск повторяется для дела (F7)."""
        entry = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "function": function,
                 "params": {str(k): v for k, v in sorted(params.items()) if isinstance(v, (str, int, float, bool))},
                 "query": {str(k): str(v) for k, v in sorted((query or {}).items())},
                 "status": result.get("status"), "refusal_kind": result.get("refusal_kind"),
                 "result_sha256": sha256_obj(result), "mvp_version": VERSION}
        line = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        return entry

    def tail(self, n: int = 20) -> list[dict]:
        """Последние n записей; испорченная строка пропускается (журнал не роняет экран)."""
        if not self.path.is_file():
            return []
        with self._lock:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for line in lines[-n:]:
            try:
                x = json.loads(line)
            except ValueError:
                continue
            if isinstance(x, dict):
                out.append({k: x.get(k) for k in self.FIELDS})
        return out

    def count(self) -> int:
        if not self.path.is_file():
            return 0
        with self._lock:
            return sum(1 for _ in self.path.open(encoding="utf-8", errors="replace"))


def main() -> int:
    doc = selfcheck()
    print(json.dumps({k: doc[k] for k in ("result", "failed", "versions", "modules_ready", "modules_total")},
                     ensure_ascii=False, indent=1))
    print(f"заморозка: {doc['freeze']['reason']}, файлов {doc['freeze']['files']}")
    return 0 if doc["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
