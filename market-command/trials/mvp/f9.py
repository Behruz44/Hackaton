"""F9: чистая установка без сети и мусорный ввод (PROTOCOL.md, раздел 5).

Набор I — дерево коммита выгружается `git archive` в пустой каталог и запускается документированной командой в
пространстве имён без сети (`unshare -rn`; петля lo поднимается ioctl, наружу сети нет). Набор H — мусорные
HTTP-запросы к работающему серверу; пути и имена параметров форм испытатель находит обходом страниц сервера
(ссылки и формы HTML), а не чтением кода. Набор X — прямые вызовы функций с мусорными аргументами.
"""
from __future__ import annotations

import html
import http.client
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

from . import common

INSIDE = r'''
import fcntl, socket, struct, subprocess, sys, time, json, os, signal, http.client
d, cmd, port, status_path, probe_paths, out = sys.argv[1], json.loads(sys.argv[2]), int(sys.argv[3]), sys.argv[4], json.loads(sys.argv[5]), sys.argv[6]
s0 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
fl = struct.unpack("16sh", fcntl.ioctl(s0, 0x8913, struct.pack("16sh", b"lo", 0)))[1]
fcntl.ioctl(s0, 0x8914, struct.pack("16sh", b"lo", fl | 1))
res = {"interfaces": [n for _, n in socket.if_nameindex()]}
try:
    socket.create_connection(("1.1.1.1", 443), timeout=2); res["outbound"] = "reachable"
except OSError as e:
    res["outbound"] = "blocked: " + str(e)
def snap():
    m = {}
    for root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", ".git")]
        for f in files:
            p = os.path.join(root, f)
            try: m[os.path.relpath(p, d)] = (os.path.getsize(p), os.path.getmtime(p))
            except OSError: pass
    return m
before = snap()
t0 = time.time()
env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k not in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}
logp = "/tmp/w2_srv_%d_%d.log" % (port, os.getpid())
logf = open(logp, "wb")
p = subprocess.Popen([c.replace("{port}", str(port)) for c in cmd], cwd=d, stdout=logf, stderr=subprocess.STDOUT, env=env)
up = None
while time.time() - t0 < 60:
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5); c.request("GET", status_path)
        r = c.getresponse(); body = r.read(); up = time.time() - t0; res["status_code"] = r.status
        res["status_body_head"] = body[:3000].decode("utf-8", "replace"); break
    except OSError:
        time.sleep(0.5)
    if p.poll() is not None: break
res["listening_after_s"] = up
la = []
try:
    for l in open("/proc/net/tcp").read().splitlines()[1:]:
        f = l.split()
        if f[3] == "0A":
            la.append(f[1])
except OSError:
    pass
res["listen_sockets"] = la
probes = []
for path in probe_paths:
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=60); c.request("GET", path)
        r = c.getresponse(); r.read(); probes.append([path, r.status])
    except OSError as e:
        probes.append([path, "error: " + str(e)])
res["probes"] = probes
time.sleep(1)
jp = os.path.join(d, "demo", "journal", "runs.jsonl")
try:
    res["journal_lines"] = [json.loads(l) for l in open(jp, encoding="utf-8") if l.strip()]
except (OSError, ValueError) as e:
    res["journal_lines"] = "нет журнала: " + str(e)
after = snap()
res["changed_files"] = sorted(k for k in after if k not in before or after[k] != before[k])
p.send_signal(signal.SIGTERM); t1 = time.time()
try:
    p.wait(timeout=10); res["exit_after_sigterm_s"] = time.time() - t1; res["exit_code"] = p.returncode
except subprocess.TimeoutExpired:
    res["exit_after_sigterm_s"] = None; p.kill()
logf.close()
raw_log = open(logp, "rb").read()
res["server_output_head"] = raw_log[:3000].decode("utf-8", "replace")
os.unlink(logp)
json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
'''


def export_tree(commit: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix="w2_clean_"))
    arch = subprocess.run(["git", "archive", "--format=tar", commit], cwd=common.ROOT, check=True,
                          capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(d)], input=arch, check=True)
    return d


def clean_install(commit: str, cmd: list[str], port: int, status_path: str, probe_paths: list[str]) -> dict:
    d = export_tree(commit)
    with tempfile.TemporaryDirectory(prefix="w2_f9_") as td:
        ins, out = Path(td) / "inside.py", Path(td) / "out.json"
        ins.write_text(INSIDE, encoding="utf-8")
        p = subprocess.run(["unshare", "-rn", sys.executable, "-I", str(ins), str(d), json.dumps(cmd), str(port),
                            status_path, json.dumps(probe_paths), str(out)], capture_output=True, text=True,
                           timeout=300)
        res = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"crash": p.stderr[-2000:]}
    res["tree"] = commit
    subprocess.run(["rm", "-rf", str(d)])
    return res


# ---------------------------------------------------------------- обход страниц: пути и параметры форм

FORM_RE = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.S | re.I)
ATTR_RE = re.compile(r'(\w[\w-]*)\s*=\s*"([^"]*)"|(\w[\w-]*)\s*=\s*\'([^\']*)\'', re.S)
INPUT_RE = re.compile(r"<(input|select|textarea)\b([^>]*)>", re.I)
HREF_RE = re.compile(r'href\s*=\s*"(/[^"#]*)"', re.I)


def _attrs(s: str) -> dict:
    out = {}
    for m in ATTR_RE.finditer(s):
        k, v = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        out[k.lower()] = html.unescape(v)
    return out


def get(port: int, path: str, method: str = "GET", timeout: float = 30.0, raw: bytes | None = None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    t0 = time.perf_counter()
    if raw is not None:
        c.connect()
        c.sock.sendall(raw)
        r = http.client.HTTPResponse(c.sock, method="GET")
        r.begin()
    else:
        c.request(method, path)
        r = c.getresponse()
    body = r.read() if method != "HEAD" else b""
    return r.status, body, time.perf_counter() - t0


def crawl(port: int, start: str = "/", limit: int = 60) -> dict:
    seen, queue, forms = set(), [start], {}
    while queue and len(seen) < limit:
        p = queue.pop(0)
        if p in seen:
            continue
        seen.add(p)
        try:
            st, body, _ = get(port, p)
        except OSError:
            continue
        text = body.decode("utf-8", "replace")
        for m in HREF_RE.finditer(text):
            u = urllib.parse.urlsplit(html.unescape(m.group(1)))
            if u.path not in seen and not u.path.startswith("/static"):
                queue.append(u.path)
        for fm in FORM_RE.finditer(text):
            a = _attrs(fm.group(1))
            action = urllib.parse.urlsplit(a.get("action") or p).path or p
            names = []
            for im in INPUT_RE.finditer(fm.group(2)):
                ia = _attrs(im.group(2))
                if ia.get("name"):
                    names.append(ia["name"])
            forms.setdefault(action, sorted(set(names)))
    return {"pages": sorted(seen), "forms": forms}


MARK = "<script>w2xss()</script>"
GARBAGE = ["", " ", "0", "-1", "1e309", "NaN", "inf", "-inf", "9" * 400, "../../etc/passwd", "..%2f..%2fetc%2fpasswd",
           "%00", "\x00", "'; DROP TABLE x; --", "\"><img src=x onerror=alert(1)>", MARK, "2026-13", "2026-00",
           "0000-01", "9999-12", "😀" * 50, "a" * 8000, "None", "null", "[]", "{}", "true", "2021-01-01",
           "\udcff\udcfe", "%ff%fe", "%c0%af", "<img src=x onerror=w2marker()>", "Хлеб", "bread_first", "up", "down", "percent", "yes", "unknown", "%", "%zz", "%E0%A4%A", "+", "&&", "=="]


def _q(rng, names: list[str]) -> str:
    parts = []
    k = rng.randint(0, max(1, len(names) + 3))
    for _ in range(k):
        n = rng.choice(names + ["x", "", "a" * 300, "__proto__", "port"]) if names else "x"
        v = rng.choice(GARBAGE) if rng.random() < 0.8 else str(rng.uniform(-1e12, 1e12))
        mode = rng.random()
        if rng.random() < 0.12:
            v = MARK
        if mode < 0.7:
            parts.append(urllib.parse.quote(n, safe="", errors="surrogateescape") + "=" +
                         urllib.parse.quote(v, safe="", errors="surrogateescape"))
        elif mode < 0.85:
            parts.append(n + "=" + v.replace(" ", "+")[:2000])        # не кодировано
        else:
            parts.append(urllib.parse.quote(n, safe="", errors="surrogateescape"))   # без значения
    return "&".join(parts)


def fuzz_requests(root: str, forms: dict, pages: list[str], n: int, suffix: str = "") -> list[dict]:
    paths = sorted(set(forms) | set(pages)) or ["/"]
    out = []
    for i in range(n):
        rng = common.case_rng(root, "F9", "H" + suffix, i)
        r = rng.random()
        if r < 0.08:
            method = rng.choice(["POST", "PUT", "DELETE", "PATCH"])
        elif r < 0.11:
            method = "HEAD"
        else:
            method = "GET"
        path = rng.choice(paths)
        if rng.random() < 0.05:
            path = rng.choice(["/nope", "/../../etc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "//", "/" + "x" * 3000,
                               "/static/../../mc_mvp/__init__.py"])
        q = _q(rng, forms.get(path, []))
        out.append({"i": i, "method": method, "target": path + ("?" + q if q else ""),
                    "xss": MARK in urllib.parse.unquote_plus(q)})
    return out


def send(port: int, req: dict) -> dict:
    target = req["target"]
    try:
        raw = (f"{req['method']} {target} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n").encode(
            "utf-8", "surrogateescape")
        st, body, sec = get(port, target, req["method"], timeout=30.0, raw=raw)
        return {"status": st, "seconds": sec, "len": len(body),
                "xss_reflected": req["xss"] and MARK.encode() in body}
    except (OSError, http.client.HTTPException) as e:
        return {"status": None, "error": f"{type(e).__name__}: {e}", "seconds": None, "xss_reflected": False}


def server_alive(port: int, status_path: str) -> bool:
    try:
        st, _, _ = get(port, status_path, timeout=10)
        return st == 200
    except OSError:
        return False


def start_server(tree: Path, cmd: list[str], port: int, status_path: str):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    p = subprocess.Popen([c.replace("{port}", str(port)) for c in cmd], cwd=tree, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, env=env)
    t0 = time.time()
    while time.time() - t0 < 60:
        if server_alive(port, status_path):
            return p
        if p.poll() is not None:
            break
        time.sleep(0.5)
    p.kill()
    raise RuntimeError("сервер не поднялся за 60 с")


# ---------------------------------------------------------------- X: прямые вызовы с мусором

def garbage_value(rng):
    pool = [None, "", " ", "x" * 5000, -1, 0, 10 ** 30, -10 ** 30, float("nan"), float("inf"), float("-inf"), 1.5,
            True, False, [], {}, [None], {"a": 1}, "2026-13", "2021-01", "1900-01", "bread_flour1", "flour_first",
            "Рис", b"bytes", object(), ("t",), "😀", "\x00", "../../etc/passwd", "1e309", "NaN"]
    return rng.choice(pool)


def garbage_calls(root: str, funcs: list[tuple[str, str, int]], n: int, suffix: str = "") -> list[dict]:
    """funcs: (модуль, функция, число позиционных аргументов) — только функции, которые есть в дереве."""
    out = []
    for i in range(n):
        rng = common.case_rng(root, "F9", "X" + suffix, i)
        mod, fn, nargs = funcs[i % len(funcs)]
        if nargs == 1:                 # функции формы: словарь с мусорными полями
            if rng.random() < 0.15:
                args = [garbage_value(rng)]
            else:
                keys = ["product", "period_a", "period_b", "direction", "magnitude", "unit", "qualifier",
                        "tolerance", "claimed_share", "unflagged_records", "flagged_positive", "sample_size",
                        "observed_misses", "alpha", "family_size", "data_kind", "x", ""]
                args = [{rng.choice(keys): garbage_value(rng) for _ in range(rng.randint(0, 10))}]
        else:
            args = [garbage_value(rng) for _ in range(nargs)]
        out.append({"i": i, "module": mod, "func": fn, "args": args})
    return out


def judge_call(call: dict) -> tuple[bool, str]:
    if not call["ok"]:
        return False, "исключение: " + call["error"]
    r = call["result"]
    if not isinstance(r, dict):
        return False, f"ответ не словарь: {type(r).__name__}"
    st = r.get("status")
    if st == "refused" and not reason_text(r.get("refusal_reason")):
        return False, "отказ без причины"
    return True, ""


def reason_text(rr) -> str | None:
    """Причина отказа: строка или словарь с непустым текстом (text/reason/message)."""
    if isinstance(rr, str):
        return rr if rr.strip() else None
    if isinstance(rr, dict):
        for k in ("text", "reason", "message"):
            if isinstance(rr.get(k), str) and rr[k].strip():
                return rr[k]
    return None
