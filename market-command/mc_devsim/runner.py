"""Запуск замороженного ядра на входах набора: отдельный процесс на сценарий, без сети, с пределом времени.

    unshare -rn python -m mc_devsim.runner --core-dir <checkout тега заморозки> --inputs <каталог входов> \\
        --outputs <новый пустой каталог> --log <run_log.json> [--workers 2] [--timeout 120]

Для каждого входа <id>.json запускается новый интерпретатор `python -m mc_core.run <вход> <выход>`: PYTHONPATH —
--core-dir, текущий каталог, HOME и TMPDIR — новый пустой временный каталог сценария (удаляется после него),
окружение без прокси и без пользовательских переменных. Состояние между сценариями не переносится: отдельный
процесс и отдельный рабочий каталог на сценарий (протокол 1.0.0, rules; W7 P12); дерево --core-dir хешируется до и
после прогона. Сбой сценария
(код возврата не 0, нет выхода, превышен --timeout) записывается как <id>.error.txt; повторов нет.
Сеть: запуск обязан идти в отдельном сетевом пространстве (`unshare -rn`); раннер проверяет, что в нём нет
сетевых интерфейсов, кроме lo, и без --allow-network иначе не запускается.
Раннер не читает истину и не импортирует ядро. Журнал: время по сценариям, коды возврата, sha256 кода ядра до и
после прогона, sha256 входов и выходов, сведения о машине.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from .manifest import tree_hash

CORE_PACKAGES = ("mc_core", "mc_model", "mc_contracts")
RUNNER_VERSION = "runner-1.0.0"


def _tree(base: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(q for q in base.rglob("*") if q.is_file() and not ({"__pycache__", ".git"} & set(q.parts))):
        h.update(p.relative_to(base).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).hexdigest().encode() + b"\n")
    return h.hexdigest()


def code_hash(core_dir: Path) -> dict:
    """sha256 пакетов ядра и всего дерева --core-dir (без __pycache__ и .git)."""
    per = {pkg: (_tree(core_dir / pkg) if (core_dir / pkg).is_dir() else None) for pkg in CORE_PACKAGES}
    root = hashlib.sha256(json.dumps(per, sort_keys=True).encode()).hexdigest()
    return {"root": root, "packages": per, "core_dir_tree": _tree(core_dir)}


def network_state() -> dict:
    """Интерфейсы текущего сетевого пространства (socket.if_nameindex; /sys/class/net после unshare показывает
    интерфейсы прежнего пространства). Изолировано — есть только lo."""
    import socket
    try:
        ifaces = sorted(name for _, name in socket.if_nameindex())
    except OSError:
        ifaces = None
    return {"interfaces": ifaces, "isolated": ifaces == ["lo"], "method": "socket.if_nameindex"}


def machine() -> dict:
    cpu = mem = None
    try:
        cpu = next((ln.split(":", 1)[1].strip() for ln in Path("/proc/cpuinfo").read_text().splitlines()
                    if ln.startswith("model name")), None)
        mem = next((ln.split(":", 1)[1].strip() for ln in Path("/proc/meminfo").read_text().splitlines()
                    if ln.startswith("MemTotal")), None)
    except OSError:
        pass
    return {"platform": platform.platform(), "python": platform.python_version(), "executable": sys.executable,
            "cpu_count": os.cpu_count(), "cpu_model": cpu, "mem_total": mem,
            "loadavg": os.getloadavg() if hasattr(os, "getloadavg") else None}


def git_head(core_dir: Path) -> dict:
    def run(*args):
        try:
            r = subprocess.run(["git", "-C", str(core_dir), *args], capture_output=True, text=True, timeout=30)
            return r.stdout.strip() if r.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            return None
    status = run("status", "--porcelain", "--", *CORE_PACKAGES)
    return {"head": run("rev-parse", "HEAD"), "core_packages_clean": None if status is None else status == ""}


ENV_KEYS = ("HOME", "LANG", "LC_ALL", "PATH", "PYTHONDONTWRITEBYTECODE", "PYTHONPATH", "TMPDIR")


def child_env(core_dir: Path, workdir: Path) -> dict:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": str(core_dir),
            "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HOME": str(workdir),
            "TMPDIR": str(workdir)}


def run_one(src: Path, outputs: Path, core_dir: Path, timeout: float) -> dict:
    dst, err = outputs / src.name, outputs / f"{src.stem}.error.txt"
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="mc_scn_") as wd:
        try:
            proc = subprocess.run([sys.executable, "-m", "mc_core.run", str(src), str(dst)], cwd=wd,
                                  env=child_env(core_dir, Path(wd)), capture_output=True, text=True, timeout=timeout)
            rc, stderr = proc.returncode, proc.stderr
            status = "ok" if rc == 0 and dst.is_file() else "error"
        except subprocess.TimeoutExpired:
            rc, stderr, status = None, f"timeout\nпревышен предел времени {timeout} с\n", "timeout"
    sec = time.perf_counter() - t0
    if status != "ok":
        for stale in (dst, dst.with_name(dst.name + ".tmp")):   # mc_core пишет через <имя>.tmp
            if stale.is_file():
                stale.unlink()
        text = stderr if stderr.strip() else f"нет выхода (код возврата {rc})\n"
        err.write_text(text[-4000:], encoding="utf-8")
    return {"scenario": src.stem, "seconds": round(sec, 4), "returncode": rc, "status": status}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--core-dir", required=True)
    ap.add_argument("--inputs", required=True)
    ap.add_argument("--outputs", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--allow-network", action="store_true", help="только для самопроверки раннера, не для оценки")
    a = ap.parse_args(argv)
    core_dir, inputs, outputs = Path(a.core_dir).resolve(), Path(a.inputs).resolve(), Path(a.outputs).resolve()
    if not (core_dir / "mc_core" / "run.py").is_file():
        sys.exit(f"в {core_dir} нет mc_core/run.py")
    if outputs.exists() and any(outputs.iterdir()):
        sys.exit(f"каталог выходов {outputs} не пуст: повторных прогонов нет, нужен новый каталог")
    net = network_state()
    if not net["isolated"] and not a.allow_network:
        sys.exit(f"сеть не изолирована (интерфейсы {net['interfaces']}): запускать через unshare -rn")
    outputs.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in inputs.glob("*.json") if p.is_file())
    if not files:
        sys.exit("нет входов")
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    code_before, inputs_sha = code_hash(core_dir), tree_hash(inputs)
    m0 = machine()
    t0 = time.perf_counter()
    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        for i, r in enumerate(ex.map(lambda p: run_one(p, outputs, core_dir, a.timeout), files), 1):
            rows.append(r)
            if i % 1000 == 0:
                print(f"{i} из {len(files)}", flush=True)
    wall = time.perf_counter() - t0
    code_after = code_hash(core_dir)
    secs = sorted(r["seconds"] for r in rows)
    log = {
        "runner": RUNNER_VERSION,
        "command": " ".join([Path(sys.executable).name, "-m", "mc_devsim.runner", *(argv if argv is not None else sys.argv[1:])]),
        "started_utc": started, "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "wall_seconds": round(wall, 2), "workers": a.workers, "timeout_seconds": a.timeout,
        "isolation": {"process_per_scenario": True, "network": net, "network_allowed_by_flag": a.allow_network,
                      "child_env_keys": list(ENV_KEYS), "cwd": "новый временный каталог на сценарий"},
        "core": {"dir_name": core_dir.name, "git": git_head(core_dir), "code_sha256_before": code_before,
                 "code_sha256_after": code_after, "code_unchanged": code_before == code_after},
        "machine_start": m0, "loadavg_end": os.getloadavg() if hasattr(os, "getloadavg") else None,
        "scenarios": len(rows),
        "status_counts": {k: sum(1 for r in rows if r["status"] == k) for k in ("ok", "error", "timeout")},
        "seconds_per_scenario": {"min": secs[0], "median": secs[len(secs) // 2], "max": secs[-1],
                                 "sum": round(sum(secs), 2)},
        "inputs_sha256": inputs_sha, "outputs_sha256": tree_hash(outputs),
        "per_scenario": rows,
    }
    Path(a.log).parent.mkdir(parents=True, exist_ok=True)
    Path(a.log).write_text(json.dumps(log, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"сценариев {len(rows)}: {log['status_counts']}; {wall:.1f} с; код ядра не изменился: {log['core']['code_unchanged']}")
    return 0 if log["core"]["code_unchanged"] else 1


if __name__ == "__main__":
    sys.exit(main())
