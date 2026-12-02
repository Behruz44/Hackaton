"""Чистый запуск: git clone во временный каталог, окружение из офлайн-колёс, самопроверка и сервер под unshare -n.

    python scripts/clean_run.py <репозиторий> [--as-of 2026-12-02] [--out-dir evidence/mvp/integration] [--keep]

Шаги (время каждого записывается): clone, venv, pip --no-index, затем внутри нового сетевого пространства
(unshare -n; петлевой интерфейс поднимается системным вызовом, программа ip не нужна):
  imports (откуда загружены пакеты), selfcheck_data, mc_demo.serve, GET /health, GET /view/workbench?w.fn=status.
Сети нет: внешние адреса недоступны, в этом пространстве есть только 127.0.0.1.
Ограничение: файловая система не изолируется (нет mount-пространства); вместо этого среда процесса очищена, рабочий
каталог — клон, а шаг imports проверяет, что mc_*, jsonschema загружены из клона и окружения, а не из рабочих каталогов.
Тяжёлых прогонов нет: pytest и mc_demo.check не запускаются.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
# Каталог офлайн-колёс: --wheels, $WHEELS, иначе ../../stage/defense_pkg/wheels относительно репозитория скрипта
# (раскладка на этой машине: <корень>/ws/<репозиторий> и <корень>/stage/defense_pkg/wheels). Только чтение.
DEFAULT_WHEELS = Path(os.environ["WHEELS"]) if os.environ.get("WHEELS") else REPO.parents[1] / "stage" / "defense_pkg" / "wheels"
PIP_REQUIREMENTS = ["jsonschema==4.26.0"]   # единственная внешняя зависимость времени исполнения; pytest нужен только тестам

# Итог самопроверки на странице состояния (mc_demo/i18n.py: wb_self_pass, wb_self_fail), русская версия по умолчанию.
PASS_TEXT, FAIL_TEXT = "Самопроверка пройдена", "Самопроверка не пройдена"

WITHOUT_RAW = [
    "selfcheck_data: sha256 сырого файла sdmx_data_1329.json не сверяется с манифестом (статус снимка NOT_VERIFIED, не FAIL); "
    "плоский файл data/tidy/*.csv при этом сверяется с манифестом заморозки",
    "тест настоящего файла (mc_mvp/tests/test_refresh.py, test_real_file_keeps_dates_if_present) пропускается (skip)",
    "повторная сверка выгрузки (python -m mc_data.verify_raw --first <сырой файл> ...) и повторное извлечение "
    "mc_mvp/names_uz.json из сырого файла требуют сам сырой файл; он содержит метаданные с контактами и в git не лежит",
]


def sh(cmd, *, cwd=None, env=None, timeout=300):
    t = time.monotonic()
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return p, round(time.monotonic() - t, 3)


def clean_env(home: Path) -> dict:
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8",
            "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def loopback_up() -> None:
    """Поднимает lo в новом сетевом пространстве (SIOCGIFFLAGS/SIOCSIFFLAGS), без программы ip."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ifr = struct.pack("16sH14s", b"lo", 0, b"")
    flags = struct.unpack("16sH14s", fcntl.ioctl(s, 0x8913, ifr))[1]
    fcntl.ioctl(s, 0x8914, struct.pack("16sH14s", b"lo", flags | 1, b""))
    s.close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def curl(url: str, env) -> dict:
    t = time.monotonic()
    p = subprocess.run(["curl", "-sS", "--max-time", "10", "-w", "\n%{http_code}", url], env=env, capture_output=True, text=True)
    body, _, code = p.stdout.rpartition("\n")
    return {"seconds": round(time.monotonic() - t, 3), "curl_exit": p.returncode, "http_code": int(code or 0), "body": body,
            "stderr": p.stderr.strip()[:300]}


def inner(a) -> int:
    """Внутри unshare -n: шаги, которым нужна изоляция от сети. Результат — JSON в a.inner_out."""
    clone, py, env = Path(a.clone), a.venv_python, clean_env(Path(a.home))
    steps: list[dict] = []
    loopback_up()
    s = socket.socket()
    try:
        s.settimeout(1)
        s.connect(("93.184.216.34", 80))
        net = "внешний адрес доступен: изоляция не сработала"
    except OSError as exc:
        net = f"внешний адрес недоступен ({exc.__class__.__name__}: {exc.strerror})"
    finally:
        s.close()
    steps.append({"step": "no_network_check", "ok": net.startswith("внешний адрес недоступен"), "detail": net})

    p, sec = sh([py, "-c", "import mc_mvp,mc_data,mc_demo,jsonschema,sys,json;print(json.dumps({m.__name__:m.__file__ for m in "
                           "(mc_mvp,mc_data,mc_demo,jsonschema)}))"], cwd=clone, env=env)
    where = json.loads(p.stdout) if p.returncode == 0 else {}
    inside = all(str(v).startswith((str(clone), a.venv_root)) for v in where.values()) and bool(where)
    steps.append({"step": "imports", "seconds": sec, "code": p.returncode, "ok": inside, "loaded_from": where})

    p, sec = sh([py, "-m", "mc_mvp.selfcheck_data", "--as-of", a.as_of], cwd=clone, env=env)
    detail = {}
    try:
        rep = json.loads(p.stdout)
        detail = {"status": rep.get("status"), "snapshots": {x["name"]: x["status"] for x in rep.get("snapshots", [])},
                  "not_verified": [{"snapshot": x["name"], **n} for x in rep.get("snapshots", []) for n in x.get("not_verified", [])]}
    except ValueError:
        detail = {"stdout_head": p.stdout[:300]}
    steps.append({"step": "selfcheck_data", "seconds": sec, "code": p.returncode, "ok": p.returncode == 0, **detail,
                  "stderr": p.stderr[:300]})

    help_p, _ = sh([py, "-m", "mc_demo.serve", "--help"], cwd=clone, env=env)
    flags = ["--quiet"] + (["--no-journal"] if "--no-journal" in help_p.stdout else [])
    port = free_port()
    t0 = time.monotonic()
    srv = subprocess.Popen([py, "-m", "mc_demo.serve", "--port", str(port), *flags], cwd=clone, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    health = {"http_code": 0}
    try:
        while time.monotonic() - t0 < 30 and srv.poll() is None:
            health = curl(f"http://127.0.0.1:{port}/health", env)
            if health["http_code"] == 200:
                break
            time.sleep(0.2)
        to_health = round(time.monotonic() - t0, 3)
        steps.append({"step": "serve_start_to_health", "seconds": to_health, "port": port, "flags": flags,
                      "no_journal_flag_supported": "--no-journal" in flags, "ok": health["http_code"] == 200 and health["body"] == "ok",
                      "http_code": health["http_code"], "server_exit": srv.poll()})
        wb = curl(f"http://127.0.0.1:{port}/view/workbench?w.fn=status", env)
        body = wb["body"]
        steps.append({"step": "workbench_status", "seconds": wb["seconds"], "http_code": wb["http_code"], "curl_exit": wb["curl_exit"],
                      "selfcheck_passed_text": PASS_TEXT in body, "selfcheck_failed_text": FAIL_TEXT in body,
                      "body_bytes": len(body.encode()),
                      "ok": wb["http_code"] == 200 and PASS_TEXT in body and FAIL_TEXT not in body,
                      "note": ("" if wb["http_code"] == 200 else
                               "страница состояния рабочего места в этой версии не отдаётся (код не 200): "
                               "рабочее место может быть ещё не слито в проверяемую ветку")})
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
    Path(a.inner_out).write_text(json.dumps({"steps": steps, "time_to_health_s": to_health if health["http_code"] == 200 else None},
                                            ensure_ascii=False), encoding="utf-8")
    return 0


def outer(a) -> int:
    repo = str(Path(a.repo).resolve()) if Path(a.repo).exists() else a.repo
    tmp = Path(tempfile.mkdtemp(prefix="mc_clean_run_"))
    home = tmp / "home"
    home.mkdir()
    env = clean_env(home)
    T0 = time.monotonic()
    steps: list[dict] = []
    result = {"repository": Path(repo).name or repo, "as_of": a.as_of, "python": sys.version.split()[0], "wheels": {"dir_name": DEFAULT_WHEELS.name, "files": sorted(x.name for x in DEFAULT_WHEELS.glob("*.whl")) if DEFAULT_WHEELS.is_dir() else []},
              "external_dependencies": PIP_REQUIREMENTS, "steps": steps, "without_raw_file": WITHOUT_RAW}
    ok = False
    try:
        clone = tmp / "clone"
        p, sec = sh(["git", "clone", "--quiet", repo, str(clone)], env={**env, "GIT_CONFIG_NOSYSTEM": "1"})
        steps.append({"step": "git_clone", "seconds": sec, "code": p.returncode, "ok": p.returncode == 0, "stderr": p.stderr[:300]})
        if p.returncode:
            return finish(a, result, T0, tmp, False, "unknown")
        head = subprocess.run(["git", "-C", str(clone), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        result["head"], result["branch"] = head, subprocess.run(["git", "-C", str(clone), "rev-parse", "--abbrev-ref", "HEAD"],
                                                               capture_output=True, text=True).stdout.strip()
        venv = tmp / "venv"
        p, sec = sh([sys.executable, "-m", "venv", str(venv)], env=env)
        steps.append({"step": "venv", "seconds": sec, "code": p.returncode, "ok": p.returncode == 0, "stderr": p.stderr[:300]})
        py = str(venv / "bin" / "python")
        if not DEFAULT_WHEELS.is_dir():
            steps.append({"step": "pip_offline", "ok": False, "detail": f"каталог колёс {DEFAULT_WHEELS} не найден: передайте --wheels или $WHEELS"})
            return finish(a, result, T0, tmp, False, head)
        p, sec = sh([py, "-m", "pip", "install", "--quiet", "--no-index", "--find-links", str(DEFAULT_WHEELS), *PIP_REQUIREMENTS], env=env)
        steps.append({"step": "pip_offline", "seconds": sec, "code": p.returncode, "ok": p.returncode == 0,
                      "requirements": PIP_REQUIREMENTS, "stderr": p.stderr[:300]})
        if p.returncode:
            return finish(a, result, T0, tmp, False, head)
        inner_out = tmp / "inner.json"
        cmd_tail = [sys.executable, str(HERE / "clean_run.py"), "--inner", "--clone", str(clone), "--venv-python", py,
                    "--venv-root", str(venv), "--home", str(home), "--as-of", a.as_of, "--inner-out", str(inner_out)]
        for prefix in (["unshare", "-n"], ["unshare", "-rn"]):
            p, sec = sh([*prefix, *cmd_tail], env=env, timeout=240)
            if inner_out.exists() or p.returncode == 0:
                result["isolation"] = " ".join(prefix) + " (новое сетевое пространство)"
                break
        else:
            result["isolation"] = "unshare недоступен"
        if inner_out.exists():
            data = json.loads(inner_out.read_text(encoding="utf-8"))
            steps.extend(data["steps"])
            result["seconds_clone_to_health"] = (round(sum(s.get("seconds", 0) for s in steps if s["step"] in
                                                        ("git_clone", "venv", "pip_offline", "serve_start_to_health")), 3)
                                                 if data["time_to_health_s"] is not None else None)
        else:
            steps.append({"step": "inner", "ok": False, "code": p.returncode, "stderr": p.stderr[:400], "stdout": p.stdout[:300]})
        # страница состояния может отсутствовать в проверяемой версии: это не скрывается, но отдельно помечается
        ok = all(s.get("ok") for s in steps)
        return finish(a, result, T0, tmp, ok, head)
    finally:
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)


def finish(a, result, T0, tmp, ok, head) -> int:
    result["total_seconds"] = round(time.monotonic() - T0, 3)
    result["all_steps_ok"] = ok
    result["failed_steps"] = [s["step"] for s in result["steps"] if not s.get("ok")]
    out_dir = Path(a.out_dir) if a.out_dir else REPO / "evidence/mvp/integration"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"clean_run_{head[:10]}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"clean_run: {'OK' if ok else 'FAIL'}; head {head[:10]}; шагов {len(result['steps'])}; "
          f"клон -> /health: {result.get('seconds_clone_to_health')} с; файл: {out}")
    if result["failed_steps"]:
        print("не прошли:", ", ".join(result["failed_steps"]))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("repo", nargs="?")
    ap.add_argument("--as-of", default="2026-12-02")
    ap.add_argument("--out-dir")
    ap.add_argument("--wheels", help="каталог офлайн-колёс (иначе $WHEELS)")
    ap.add_argument("--keep", action="store_true", help="не удалять временный каталог")
    ap.add_argument("--inner", action="store_true")
    for n in ("clone", "venv-python", "venv-root", "home", "inner-out"):
        ap.add_argument(f"--{n}")
    a = ap.parse_args()
    global DEFAULT_WHEELS
    if a.wheels:
        DEFAULT_WHEELS = Path(a.wheels)
    if a.inner:
        return inner(a)
    if not a.repo:
        ap.error("нужен путь к репозиторию")
    return outer(a)


if __name__ == "__main__":
    raise SystemExit(main())
