"""Офлайн-пакет защиты из integration: код из git archive, офлайн-колёса, run_demo.sh/.bat, манифест sha256.

    python scripts/build_defense_pkg.py [--repo <integration>] [--wheels <каталог>] [--out-dir <каталог>] [--keep]

Результат: <out>/MARKET_COMMAND_mvp_<head>.zip и evidence/mvp/integration/defense_pkg_<head>.json (этого репозитория).
Что делает:
  1. git archive HEAD репозитория integration (только закоммитированное) -> market-command/ в пакете;
  2. колёса копируются из каталога колёс (только чтение): $WHEELS/--wheels, иначе ../../stage/defense_pkg/wheels
     относительно этого репозитория; run_demo.sh и run_demo.bat запускают `python -m mc_demo.serve` (рабочее место);
  3. MANIFEST.sha256: sha256 каждого файла пакета (кроме самого манифеста);
  4. сканер по манифесту: сырой файл 1329 (по имени, по sha256 и по тексту метаданных с контактами), закрытые
     материалы (пути private/, final_run-ввод, *.private.json), абсолютные пути, почта и телефоны;
  5. проверка: архив читается заново, каждый файл сверяется с манифестом, распаковывается в новый каталог и
     run_demo.sh запускается под unshare -n: /health 200 и «Самопроверка пройдена» на /view/workbench?w.fn=status;
  6. .bat — сухая проверка (его запустить нельзя): пути, команды, окончания строк, кодировка.
Время от распаковки до /health записывается. Старый пакет защиты не читается и не изменяется, кроме колёс (чтение).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
ROOT = REPO.parents[1]
PERSONAL_FIELDS = frozenset({"Responsible officer name", "Phone number :", "Email"})
PASS_TEXT, FAIL_TEXT = "Самопроверка пройдена", "Самопроверка не пройдена"
WHEEL_REQ = "jsonschema==4.26.0"
FIXED_TIME = (2026, 11, 29, 0, 0, 0)
ABS_PATH = re.compile(rb"(/home/[A-Za-z0-9_.-]+/|/Users/[A-Za-z0-9_.-]+/|[A-Za-z]:\\+Users\\|/roo[t]/[A-Za-z0-9_.-])")   # /tmp/... — системный временный каталог, адреса машины и пользователя не раскрывает: не считается
EMAIL = re.compile(rb"[\w.+-]+@[\w-]+(?:\.[A-Za-z][A-Za-z-]+)+")   # домен с буквенной зоной: «метод@0.2.0», «wght@400» — не почта
GLUE = re.compile(rb"""["']\s*\+?\s*["']""")   # граница двух соседних строковых литералов
PHONELIKE = re.compile(rb"\+?\d[\d\s()-]{7,}\d")
PHONE = re.compile(rb"\+998[\s()-]*\d[\d\s()-]{7,}\d")
# Адреса, которые не являются контактами человека: служебные и из условий лицензии.
EMAIL_OK = re.compile(rb"^(noreply@anthropic\.com|[\w.+-]+@(?:[\w-]+\.)*(?:example|test|invalid|localhost)(?:\.[a-z]+)?|[\w.+-]+@users\.noreply\.github\.com)$")

RUN_SH = """#!/usr/bin/env bash
# MARKET COMMAND — рабочее место специалиста, запуск без сети (Linux, macOS). Нужен Python 3.12 или 3.13.
# Интернет не нужен: зависимость (jsonschema) ставится из папки wheels. Порт: PORT=8765 (по умолчанию).
# CHECK=1 bash run_demo.sh — перед запуском ещё прогнать проверку чисел (mc_demo.check --sample 12, около минуты).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-python3}"
PORT="${PORT:-8765}"
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
if [ ! -x "$HERE/.venv/bin/python" ]; then
  "$PY" -m venv "$HERE/.venv"
  "$HERE/.venv/bin/python" -m pip install --quiet --no-index --find-links "$HERE/wheels" __REQ__
fi
cd "$HERE/market-command"
if [ "${CHECK:-0}" = "1" ]; then
  "$HERE/.venv/bin/python" -m mc_demo.check --sample 12
fi
echo "Рабочее место: http://127.0.0.1:${PORT}/   (раздел «Состояние и журнал» — самопроверка; остановить: Ctrl+C)"
exec "$HERE/.venv/bin/python" -m mc_demo.serve --port "$PORT"
"""

RUN_BAT = """@echo off
rem MARKET COMMAND - rabochee mesto specialista, zapusk bez seti (Windows).
rem Nuzhen Python 3.12 ili 3.13 (python.org, galochka "Add python.exe to PATH"). Internet ne nuzhen.
rem Port: set PORT=8765 (po umolchaniyu). Proverka chisel pered zapuskom: set CHECK=1
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
set HERE=%~dp0
if "%PORT%"=="" set PORT=8765
if not exist "%HERE%.venv\\Scripts\\python.exe" (
  python -m venv "%HERE%.venv" || goto :fail
  "%HERE%.venv\\Scripts\\python.exe" -m pip install --quiet --no-index --find-links "%HERE%wheels" __REQ__ || goto :fail
)
cd /d "%HERE%market-command"
if "%CHECK%"=="1" (
  "%HERE%.venv\\Scripts\\python.exe" -m mc_demo.check --sample 12 || goto :fail
)
start "" http://127.0.0.1:%PORT%/
echo Server: http://127.0.0.1:%PORT%/  (ostanovit: Ctrl+C)
"%HERE%.venv\\Scripts\\python.exe" -m mc_demo.serve --port %PORT%
goto :eof
:fail
echo Ne udalos zapustit. Prover Python 3.12/3.13 v PATH i papku wheels.
pause
exit /b 1
"""

README = """# MARKET COMMAND: offline package

A competition analyst's workstation. Work in progress: a working prototype, not a finished product. No network
access is needed.

| Platform | Command | Python |
|---|---|---|
| Linux, macOS | `bash run_demo.sh` | 3.12 or 3.13 |
| Windows | `run_demo.bat` | 3.12 or 3.13 from python.org |

Then open http://127.0.0.1:8765/ . Self-check of the frozen core and data: the "Status and run log" section of the
interface. Stop with Ctrl+C. `MANIFEST.sha256` lists the sha256 of every file of the package.

The raw file of dataset 1329 is not included (its metadata contains contact details): its sha256 cannot be compared
with the snapshot manifest, so the snapshot status is NOT_VERIFIED; the flat file and the rest of the pipeline work.
"""


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def loopback_up() -> None:
    import fcntl
    import struct
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    flags = struct.unpack("16sH14s", fcntl.ioctl(s, 0x8913, struct.pack("16sH14s", b"lo", 0, b"")))[1]
    fcntl.ioctl(s, 0x8914, struct.pack("16sH14s", b"lo", flags | 1, b""))
    s.close()


def curl(url: str, env: dict) -> tuple[int, str]:
    p = subprocess.run(["curl", "-sS", "--max-time", "10", "-w", "\n%{http_code}", url], env=env, capture_output=True, text=True)
    body, _, code = p.stdout.rpartition("\n")
    return int(code or 0), body


def clean_env(home: Path, **extra) -> dict:
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8", **extra}


# --- Сборка -----------------------------------------------------------------------------------------------

def write_build_json(code: Path, head: str, repo: Path) -> None:
    """market-command/BUILD.json: какая сборка в пакете (страница «Состояние и журнал» показывает head). Пишется до
    манифеста, поэтому попадает в MANIFEST.sha256; значения — только хеш, время и версия, сканеру нечего находить."""
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', (code / "mc_mvp" / "__init__.py").read_text(encoding="utf-8"), re.M)
    VERSION = m.group(1) if m else None   # версия берётся из самого пакета, а не из окружения сборки
    # Время — время коммита, а не текущее: две сборки одного коммита дают одинаковый архив (сборщик детерминирован).
    ct = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%ct", head], capture_output=True, text=True,
                        check=True).stdout.strip()
    built = datetime.datetime.fromtimestamp(int(ct), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {"head": head[:10], "built_at_utc": built, "mvp_version": VERSION}
    (code / "BUILD.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_tree(repo: Path, wheels: Path, pkg: Path) -> str:
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    code = pkg / "market-command"
    code.mkdir(parents=True)
    arc = subprocess.Popen(["git", "-C", str(repo), "archive", "--format=tar", "HEAD"], stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(code)], stdin=arc.stdout, check=True)
    arc.stdout.close()
    if arc.wait():
        raise SystemExit("git archive не удался")
    write_build_json(code, head, repo)
    shutil.copytree(wheels, pkg / "wheels")
    (pkg / "run_demo.sh").write_text(RUN_SH.replace("__REQ__", WHEEL_REQ), encoding="utf-8")
    (pkg / "run_demo.sh").chmod(0o755)
    (pkg / "run_demo.bat").write_bytes(RUN_BAT.replace("__REQ__", WHEEL_REQ).replace("\n", "\r\n").encode("ascii"))
    (pkg / "README.md").write_text(README, encoding="utf-8")
    return head


def write_manifest(pkg: Path) -> list[str]:
    lines = []
    for p in sorted(x for x in pkg.rglob("*") if x.is_file() and x.name != "MANIFEST.sha256"):
        lines.append(f"{sha256(p)}  ./{p.relative_to(pkg).as_posix()}")
    (pkg / "MANIFEST.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lines


def contact_strings(raw: Path | None) -> tuple[list[bytes], str | None]:
    """Контактные значения из метаданных локального сырого файла (не сохраняются и не печатаются) и его sha256."""
    if raw is None or not raw.is_file():
        return [], None
    out = []
    # Личные контакты: имя ответственного, телефон, почта. Название организации («подготовил», отдел) контактом не считается.
    for e in json.loads(raw.read_text(encoding="utf-8"))[0]["metadata"]:
        if e.get("name_en") in PERSONAL_FIELDS:
            for k, v in e.items():
                if k.startswith("value_") and isinstance(v, str) and len(v.strip()) >= 5:
                    out.append(v.strip().encode())
    return sorted(set(out)), sha256(raw)


def _raw_phone_digits(contacts: list[bytes]) -> set[str]:
    """Цифры номеров из полей контакта сырого файла (любая запись: пробелы, скобки, дефисы не важны)."""
    out = set()
    for c in contacts:
        d = re.sub(rb"\D", b"", c).decode()
        if len(d) >= 9:
            out.add(d)
            out.add(d[-9:])   # без кода страны
    return out


def scan(pkg: Path, manifest_lines: list[str], raw: Path | None) -> dict:
    contacts, raw_sha = contact_strings(raw)
    findings: list[dict] = []
    raw_phone_digits = _raw_phone_digits(contacts)

    def hit(kind, path, detail=""):
        findings.append({"kind": kind, "file": path, **({"detail": detail} if detail else {})})

    entries = [(l.split("  ./", 1)[0], l.split("  ./", 1)[1]) for l in manifest_lines]
    for h, rel in entries:
        low = rel.lower()
        if re.search(r"(^|/)data/raw/[^/]+/sdmx_data_\d+\.json$", low) or re.search(r"(^|/)sdmx_data_\d+\.json$", low):
            hit("raw_file_by_name", rel)
        if raw_sha and h == raw_sha:
            hit("raw_file_by_sha256", rel)
        if re.search(r"(^|/)private(/|$)", low) or low.endswith(".private.json") or "/stage/final_run/" in "/" + low:
            hit("closed_material_path", rel)
        if rel.startswith("wheels/") and rel.endswith(".whl"):
            continue
        data = (pkg / rel).read_bytes()
        if b"\x00" in data[:4096]:
            continue
        m = ABS_PATH.search(data)
        if m:
            hit("absolute_path", rel, f"смещение {m.start()}")
        # Второй проход: текст со склеенными строковыми литералами (номер, записанный в коде несколькими соседними
        # строками, склеивается в одну): номер, разбитый на части в коде, иначе не виден. Склеивается пара соседних литералов через пробелы, переводы строк и «+».
        glued = GLUE.sub(b"", data)
        for variant, tag in ((data, ""), (glued, " (после склейки строковых литералов)")) if glued != data else ((data, ""),):
            for c in contacts:
                if c in variant:
                    hit("raw_metadata_contact_value", rel, "значение из метаданных сырого файла (не печатается)" + tag)
            if raw_phone_digits:   # любой номер из поля контакта сырого файла, в любой записи (с «+», пробелами, слитно)
                for m in PHONELIKE.finditer(variant):
                    d = re.sub(rb"\D", b"", m.group(0)).decode()
                    if d in raw_phone_digits or d[-9:] in raw_phone_digits:
                        hit("raw_file_contact_phone", rel, "номер из поля контакта сырого файла (не печатается)" + tag)
            for m in PHONE.finditer(variant):
                digits = re.sub(rb"\D", b"", m.group(0)).decode()
                if set(digits[5:]) <= {"0"}:
                    continue
                hit("phone", rel, f"смещение {m.start()}" + tag)
            for m in EMAIL.finditer(variant):
                if not EMAIL_OK.match(m.group(0)):
                    hit("email", rel, f"смещение {m.start()}" + tag)
    seen, uniq = set(), []
    for f in findings:   # одна и та же находка в двух проходах записывается один раз
        k = (f["kind"], f["file"], f.get("detail", "").replace(" (после склейки строковых литералов)", ""))
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    findings[:] = uniq
    return {"files_scanned": len(entries), "findings": findings, "raw_file_available_for_contact_scan": bool(contacts),
            "note": "значения контактов в отчёт не попадают; если сырой файл недоступен, поиск идёт только по шаблонам "
                    "почты и телефона и по имени/sha256 файла" if not contacts else
                    "поиск по значениям метаданных сырого файла, шаблонам почты/телефона, имени и sha256 файла"}


def scanner_selftest(raw: Path | None) -> dict:
    """Проверка самого сканера на синтетических файлах: номер из поля контакта сырого файла, разбитый в коде на 2 и на 3 строковых
    литерала, цельный и чистый файл. Номер существует только во временном каталоге, он не печатается и не сохраняется."""
    contacts, _ = contact_strings(raw)
    digits = sorted(_raw_phone_digits(contacts), key=len, reverse=True)
    if not digits:
        return {"ran": False, "ok": False, "reason": "сырой файл недоступен: проверка на номере из поля контакта невозможна"}
    d = digits[0]
    num = f"+{d[:3]} {d[3:5]} {d[5:8]}-{d[8:10]}-{d[10:]}" if len(d) >= 12 else d
    with tempfile.TemporaryDirectory() as t:
        tp = Path(t)
        cases = {"two_literals.py": f'PHONE = "{num[:7]}" + "{num[7:]}"\n',
                 "three_literals.py": f'PHONE = ("{num[:5]}"\n         "{num[5:10]}" + "{num[10:]}")\n',
                 "whole.txt": f"тел. {num}\n", "clean.py": 'LABEL = "телефон"\nX = "a" + "b"\n'}
        for n, body in cases.items():
            (tp / n).write_text(body, encoding="utf-8")
        lines = [f"{sha256(tp / n)}  ./{n}" for n in sorted(cases)]
        res = scan(tp, lines, raw)
    hit_files = {f["file"] for f in res["findings"] if f["kind"] in ("raw_file_contact_phone", "phone")}
    ok = hit_files == {"two_literals.py", "three_literals.py", "whole.txt"}
    return {"ran": True, "ok": ok, "caught": sorted(hit_files), "expected": ["three_literals.py", "two_literals.py", "whole.txt"],
            "clean_file_not_flagged": "clean.py" not in hit_files}


def dry_check_bat(pkg: Path) -> dict:
    raw = (pkg / "run_demo.bat").read_bytes()
    text = raw.decode("ascii")   # не ASCII -> UnicodeDecodeError: так и должно быть
    problems = []
    if b"\r\n" not in raw or re.search(rb"(?<!\r)\n", raw):
        problems.append("окончания строк не CRLF")
    refs = {"wheels": "wheels", "market-command": "market-command"}
    for rel in refs.values():
        if not (pkg / rel).is_dir():
            problems.append(f"нет каталога {rel}")
    if not (pkg / "market-command/mc_demo/serve.py").is_file():
        problems.append("нет market-command/mc_demo/serve.py")
    wanted = ["-m mc_demo.serve --port %PORT%", "-m pip install --quiet --no-index --find-links \"%HERE%wheels\" " + WHEEL_REQ,
              "python -m venv \"%HERE%.venv\"", "cd /d \"%HERE%market-command\"", ".venv\\Scripts\\python.exe"]
    for w in wanted:
        if w not in text.replace("\\\\", "\\"):
            problems.append(f"нет команды/пути: {w}")
    if re.search(r"[A-Za-z]:\\|/home/", text):
        problems.append("абсолютный путь в .bat")
    if not any((pkg / "wheels").glob("*win_amd64.whl")):
        problems.append("в wheels нет колеса для Windows (win_amd64)")
    return {"checked": "сухая проверка: .bat на Windows не запускался", "problems": problems, "ok": not problems}


def make_zip(pkg: Path, top: str, out: Path) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(x for x in pkg.rglob("*") if x.is_file()):
            zi = zipfile.ZipInfo(f"{top}/{p.relative_to(pkg).as_posix()}", FIXED_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (0o755 if p.suffix == ".sh" else 0o644) << 16
            z.writestr(zi, p.read_bytes())


def verify_zip_against_manifest(zp: Path, top: str) -> dict:
    with zipfile.ZipFile(zp) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        man = z.read(f"{top}/MANIFEST.sha256").decode().splitlines()
        want = {l.split("  ./", 1)[1]: l.split("  ./", 1)[0] for l in man}
        bad, seen = [], set()
        for n in names:
            rel = n[len(top) + 1:]
            if rel == "MANIFEST.sha256":
                continue
            seen.add(rel)
            if want.get(rel) != hashlib.sha256(z.read(n)).hexdigest():
                bad.append(rel)
        missing = sorted(set(want) - seen)
    return {"members": len(names), "manifest_entries": len(want), "mismatch": bad, "missing": missing, "ok": not bad and not missing}


# --- Проверка распакованного пакета под unshare -n ---------------------------------------------------------------

def inner_run(a) -> int:
    pkg, home = Path(a.pkg), Path(a.home)
    loopback_up()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    env = clean_env(home, PORT=str(port))
    t0 = time.monotonic()
    srv = subprocess.Popen(["bash", str(pkg / "run_demo.sh")], cwd=pkg, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    res = {"port": port}
    try:
        code = 0
        while time.monotonic() - t0 < 90 and srv.poll() is None:
            code, body = curl(f"http://127.0.0.1:{port}/health", env)
            if code == 200:
                break
            time.sleep(0.25)
        res.update({"health_http_code": code, "seconds_run_demo_to_health": round(time.monotonic() - t0, 3), "server_exit": srv.poll()})
        c2, page = curl(f"http://127.0.0.1:{port}/view/workbench?w.fn=status", env)
        res.update({"workbench_http_code": c2, "selfcheck_passed_text": PASS_TEXT in page, "selfcheck_failed_text": FAIL_TEXT in page})
        ext = socket.socket()
        ext.settimeout(1)
        try:
            ext.connect(("93.184.216.34", 80))
            res["network"] = "внешний адрес доступен: изоляция не сработала"
        except OSError as exc:
            res["network"] = f"внешний адрес недоступен ({exc.strerror})"
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
    Path(a.inner_out).write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    return 0


def run_unpacked(zp: Path, top: str, tmp: Path) -> dict:
    dest = tmp / "unpacked"
    dest.mkdir()
    t0 = time.monotonic()
    with zipfile.ZipFile(zp) as z:
        z.extractall(dest)
        for info in z.infolist():
            mode = info.external_attr >> 16
            if mode:
                os.chmod(dest / info.filename, mode)
    unpack = round(time.monotonic() - t0, 3)
    pkg, home, out = dest / top, tmp / "home", tmp / "inner.json"
    home.mkdir()
    cmd = [sys.executable, str(Path(__file__).resolve()), "--inner", "--pkg", str(pkg), "--home", str(home), "--inner-out", str(out)]
    t1 = time.monotonic()
    isolation = None
    for prefix in (["unshare", "-n"], ["unshare", "-rn"]):
        p = subprocess.run([*prefix, *cmd], env=clean_env(home), capture_output=True, text=True, timeout=300)
        if out.exists():
            isolation = " ".join(prefix)
            break
    if not out.exists():
        return {"ok": False, "isolation": isolation, "stderr": p.stderr[:400]}
    r = json.loads(out.read_text(encoding="utf-8"))
    r.update({"isolation": isolation, "seconds_unpack": unpack,
              "seconds_unpack_to_health": round(unpack + r["seconds_run_demo_to_health"], 3), "seconds_total_step": round(time.monotonic() - t1 + unpack, 3)})
    r["ok"] = (r["health_http_code"] == 200 and r["workbench_http_code"] == 200 and r["selfcheck_passed_text"]
               and not r["selfcheck_failed_text"] and r["network"].startswith("внешний адрес недоступен"))
    return r


def main() -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--repo", default=str(ROOT / "ws" / "integration"))
    ap.add_argument("--wheels", default=os.environ.get("WHEELS") or str(ROOT / "stage" / "defense_pkg" / "wheels"))
    ap.add_argument("--out-dir", default=str(ROOT / "out"))
    ap.add_argument("--raw", default=None, help="локальный сырой файл набора 1329 для поиска его контактных значений в пакете "
                                              "(по умолчанию — в data/raw репозитория, если лежит)")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--inner", action="store_true")
    for n in ("pkg", "home", "inner-out"):
        ap.add_argument(f"--{n}")
    a = ap.parse_args()
    if a.inner:
        return inner_run(a)
    repo, wheels, out_dir = Path(a.repo), Path(a.wheels), Path(a.out_dir)
    if not wheels.is_dir():
        print(f"нет каталога колёс: {wheels}", file=sys.stderr)
        return 2
    raw = Path(a.raw) if a.raw else next(iter((repo / "data/raw").glob("*/sdmx_data_*.json")), None)
    tmp = Path(tempfile.mkdtemp(prefix="mc_defense_build_"))
    T0 = time.monotonic()
    try:
        pkg = tmp / "pkg"
        pkg.mkdir()
        head = build_tree(repo, wheels, pkg)
        h10 = head[:10]
        top = f"MARKET_COMMAND_mvp_{h10}"
        lines = write_manifest(pkg)
        scanner = scan(pkg, lines, raw)
        scanner["selftest"] = scanner_selftest(raw)
        if not scanner["selftest"]["ok"]:
            scanner["findings"].append({"kind": "scanner_selftest_failed", "file": "-"})
        bat = dry_check_bat(pkg)
        out_dir.mkdir(parents=True, exist_ok=True)
        zp = out_dir / f"{top}.zip"
        make_zip(pkg, top, zp)
        zcheck = verify_zip_against_manifest(zp, top)
        run = run_unpacked(zp, top, tmp) if zcheck["ok"] else {"ok": False, "skipped": "архив не совпал с манифестом"}
        result = {"head": head, "repository": repo.name, "package": zp.name, "zip_sha256": sha256(zp), "zip_bytes": zp.stat().st_size,
                  "files": len(lines), "wheels": sorted(x.name for x in wheels.glob("*.whl")), "external_dependency": WHEEL_REQ,
                  "excluded_by_design": ["сырой файл 1329 (вне git, контакты в метаданных)", "всё из закрытого каталога оценщика (в git не лежит)"],
                  "scanner": scanner, "zip_vs_manifest": zcheck, "bat_dry_check": bat, "unpacked_run_under_unshare_n": run,
                  "windows_note": "run_demo.bat запустить нельзя (нет Windows): проверены только пути, команды, CRLF и ASCII",
                  "total_seconds": round(time.monotonic() - T0, 3)}
        ok = not scanner["findings"] and zcheck["ok"] and bat["ok"] and run.get("ok", False)
        result["ok"] = ok
        ev = REPO / "evidence/mvp/integration"
        ev.mkdir(parents=True, exist_ok=True)
        (ev / f"defense_pkg_{h10}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"build_defense_pkg: {'OK' if ok else 'FAIL'}; head {h10}; файлов {len(lines)}; находок сканера {len(scanner['findings'])}; "
              f"распаковка -> /health: {run.get('seconds_unpack_to_health')} с; {zp}")
        return 0 if ok else 1
    finally:
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
