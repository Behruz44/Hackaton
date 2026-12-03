"""Agent 04 QA (04-A): automated user path through a running mc_demo server in headless Chrome (CDP), plus F9 probes.

usage: python -I -X utf8 userpath.py <market-command dir> <python exe> <out dir> [server port] [cdp port]

Starts the server and Chrome itself and always stops both. Not a manual test: clicks are element.click() from CDP,
typing is Input.insertText into the focused field followed by blur (the page's 'change' handler).
"""
# ruff: noqa: INP001 - a standalone script run by path, not part of a package
from __future__ import annotations

import atexit
import base64
import http.client as hc
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

PORT_ARG, DPORT_ARG = 4, 5
MC, PY, OUT = Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3]).resolve()
PORT = int(sys.argv[PORT_ARG]) if len(sys.argv) > PORT_ARG else 8772
DPORT = int(sys.argv[DPORT_ARG]) if len(sys.argv) > DPORT_ARG else 9333
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PROFILE = OUT.parent / "chrome_userpath_profile"
OUT.mkdir(parents=True, exist_ok=True)
BASE = f"http://127.0.0.1:{PORT}"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
RESULTS: list[tuple[str, str, str]] = []          # (item, verdict, detail)
LOG = (OUT / "userpath_log.txt").open("w", encoding="utf-8")  # one log handle for the whole run
HTTP_OK = 200
DEMO_STEPS = 6
TARGET_SHOWN = 120
WS_LEN16, WS_LEN64 = 126, 127                     # RFC 6455 payload length markers
WS_LEN16_LIMIT = 65536
PROBE_ERRORS = (OSError, hc.HTTPException, ValueError)


def log(*a: object) -> None:
    """Write one line to stdout and to the run log."""
    s = " ".join(str(x) for x in a)
    sys.stdout.write(s + "\n")
    sys.stdout.flush()
    LOG.write(s + "\n")
    LOG.flush()


def verdict(item: str, ok: bool, detail: str = "") -> None:  # noqa: FBT001 - the verdict is positional everywhere
    """Record one PASS/FAIL item."""
    RESULTS.append((item, "PASS" if ok else "FAIL", detail))
    log(f"[{'PASS' if ok else 'FAIL'}] {item}: {detail}")


def kill_tree(pid: int) -> None:
    """Stop a process and its children (Windows)."""
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)  # noqa: S603, S607


# ---------- minimal websocket (RFC 6455) client for CDP ----------
class WS:
    """Minimal websocket client: text frames only, enough for the Chrome DevTools Protocol."""

    def __init__(self, url: str) -> None:
        """Connect and complete the opening handshake."""
        m = re.match(r"ws://([^:/]+):(\d+)(/.*)", url)
        if m is None:
            msg = f"not a ws:// address: {url}"
            raise ValueError(msg)
        self.s = socket.create_connection((m.group(1), int(m.group(2))), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {m.group(3)} HTTP/1.1\r\nHost: {m.group(1)}:{m.group(2)}\r\n"
                        f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                        "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.s.recv(4096)
        if b" 101 " not in buf.split(b"\r\n")[0]:
            msg = f"websocket handshake refused: {buf[:200]!r}"
            raise RuntimeError(msg)
        self.rest = buf.split(b"\r\n\r\n", 1)[1]
        self.n = 0

    def _recv(self, k: int) -> bytes:
        while len(self.rest) < k:
            chunk = self.s.recv(65536)
            if not chunk:
                raise EOFError
            self.rest += chunk
        out, self.rest = self.rest[:k], self.rest[k:]
        return out

    def send(self, obj: dict[str, Any]) -> None:
        """Send one masked text frame with a JSON object."""
        data = json.dumps(obj).encode()
        hdr = bytearray([0x81])
        n = len(data)
        if n < WS_LEN16:
            hdr.append(0x80 | n)
        elif n < WS_LEN16_LIMIT:
            hdr.append(0x80 | WS_LEN16)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | WS_LEN64)
            hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        self.s.sendall(bytes(hdr) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> dict[str, Any]:
        """Receive one complete message (continuation frames joined) as JSON."""
        msg = b""
        while True:
            b0, b1 = self._recv(2)
            n = b1 & 0x7F
            if n == WS_LEN16:
                n = struct.unpack(">H", self._recv(2))[0]
            elif n == WS_LEN64:
                n = struct.unpack(">Q", self._recv(8))[0]
            payload = self._recv(n)
            op = b0 & 0x0F
            if op in {0x1, 0x0, 0x2}:
                msg += payload
                if b0 & 0x80:
                    out: dict[str, Any] = json.loads(msg.decode("utf-8"))
                    return out
            # ignore ping/pong/close

    def call(self, method: str, **params: object) -> dict[str, Any]:
        """CDP call; waits for the answer with the same id."""
        self.n += 1
        self.send({"id": self.n, "method": method, "params": params})
        while True:
            r = self.recv()
            if r.get("id") == self.n:
                if "error" in r:
                    msg = f"{method}: {r['error']}"
                    raise RuntimeError(msg)
                result: dict[str, Any] = r.get("result", {})
                return result


def ev(ws: WS, expr: str) -> Any:  # noqa: ANN401 - any JSON value from the page
    """Evaluate a JavaScript expression in the page and return its value."""
    r = ws.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
    if "exceptionDetails" in r:
        msg = f"JS: {expr[:80]}: {r['exceptionDetails'].get('text')}"
        raise RuntimeError(msg)
    return r["result"].get("value")


def settle(ws: WS, timeout: float = 60) -> bool:
    """Wait until the page is loaded and the view is not busy."""
    t0 = time.time()
    time.sleep(0.3)
    while time.time() - t0 < timeout:
        try:
            ok = ev(ws, "document.readyState==='complete' && !!document.getElementById('view') && "
                        "!document.getElementById('view').hasAttribute('aria-busy')")
        except (OSError, RuntimeError, EOFError, ValueError):
            ok = False
        if ok:
            time.sleep(0.4)
            return True
        time.sleep(0.25)
    return False


def nav(ws: WS, url: str) -> bool:
    """Full navigation to an address."""
    ws.call("Page.navigate", url=url)
    time.sleep(0.5)
    return settle(ws)


def shot(ws: WS, name: str) -> Path:
    """Full-page screenshot at width 1366."""
    h = ev(ws, "Math.min(Math.max(document.documentElement.scrollHeight, 900), 6000)")
    ws.call("Emulation.setDeviceMetricsOverride", width=1366, height=int(h), deviceScaleFactor=1, mobile=False)
    data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True)["data"]
    ws.call("Emulation.setDeviceMetricsOverride", width=1366, height=900, deviceScaleFactor=1, mobile=False)
    p = OUT / f"{name}.png"
    p.write_bytes(base64.b64decode(data))
    log(f"  screenshot {p.name} ({p.stat().st_size} B) url={ev(ws, 'location.pathname+location.search')}")
    return p


def click(ws: WS, css: str, *, full_nav: bool = False) -> None:
    """element.click() on the first element matching the selector."""
    found = ev(ws, f"(function(){{var e=document.querySelector({json.dumps(css)}); if(!e) return false; "
                   "e.scrollIntoView(); e.click(); return true;})()")
    if not found:
        msg = f"element not found: {css}"
        raise RuntimeError(msg)
    time.sleep(0.6 if full_nav else 0.2)
    settle(ws)


def type_into(ws: WS, css: str, text: str) -> None:
    """Focus a field, insert text, blur (fires the page's 'change' handler)."""
    ok = ev(ws, f"(function(){{var e=document.querySelector({json.dumps(css)}); if(!e) return false; e.focus(); "
                "e.value=''; return document.activeElement===e;})()")
    if not ok:
        msg = f"input not focusable: {css}"
        raise RuntimeError(msg)
    ws.call("Input.insertText", text=text)
    ev(ws, f"document.querySelector({json.dumps(css)}).blur()")   # native 'change' on blur
    time.sleep(0.3)
    settle(ws)


def view_text(ws: WS) -> str:
    """Visible text of the view."""
    return str(ev(ws, "document.getElementById('view').innerText"))


def qs(ws: WS) -> str:
    """Decoded query string of the current address."""
    return str(ev(ws, "decodeURIComponent(location.search)"))


def _raw_request(raw: bytes) -> tuple[int | None, bytes]:
    s = socket.create_connection(("127.0.0.1", PORT), timeout=30)
    s.sendall(raw)
    data = b""
    try:
        while True:
            c = s.recv(65536)
            if not c:
                break
            data += c
    except TimeoutError:
        pass
    s.close()
    line = data.split(b"\r\n", 1)[0].decode("latin-1")
    m = re.match(r"HTTP/1\.\d (\d{3})", line)
    return (int(m.group(1)) if m else None), data


def http(method: str, target: str, host: str | None = None, body: bytes | None = None) -> tuple[int, bytes]:
    """One HTTP request to the server with an explicit Host header."""
    c = hc.HTTPConnection("127.0.0.1", PORT, timeout=60)
    c.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", host or f"127.0.0.1:{PORT}")
    if body is not None:
        c.putheader("Content-Length", str(len(body)))
    c.endheaders(body)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def _wait_health(srv: subprocess.Popen[bytes]) -> tuple[bool, float]:
    t0 = time.time()
    up = False
    while time.time() - t0 < 180 and srv.poll() is None:  # noqa: PLR2004 - start timeout, s
        try:
            up = opener.open(BASE + "/health", timeout=2).read() == b"ok"
            if up:
                break
        except OSError:
            time.sleep(0.5)
    return up, time.time() - t0


def _check_startup(journal: Path) -> None:
    start_lines = (OUT / "server.log").read_text(encoding="utf-8", errors="replace").splitlines()[:4]
    for ln in start_lines:
        log("  server:", ln)
    verdict("F9 самопроверка при старте (stdout сервера)", any("самопроверка PASS" in ln for ln in start_lines),
            next((ln for ln in start_lines if "самопроверка" in ln), "нет строки"))
    first = json.loads(journal.read_text(encoding="utf-8").splitlines()[0]) if journal.exists() else {}
    params = first.get("params") or {}
    verdict("F9 запись server_start в журнале до первого запроса",
            first.get("function") == "F9" and params.get("event") == "server_start"
            and params.get("selfcheck") == "PASS",
            json.dumps({k: first.get(k) for k in ("at", "function", "status")}, ensure_ascii=False)
            + " params.selfcheck=" + str(params.get("selfcheck")))


def _start_chrome() -> tuple[subprocess.Popen[bytes], WS]:
    PROFILE.mkdir(parents=True, exist_ok=True)
    chrome = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--no-proxy-server",  # noqa: S603
                               "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={PROFILE}",
                               f"--remote-debugging-port={DPORT}", "--window-size=1366,900", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wsurl = None
    for _ in range(60):
        try:
            tabs = json.loads(opener.open(f"http://127.0.0.1:{DPORT}/json/list", timeout=2).read())
            wsurl = next(t["webSocketDebuggerUrl"] for t in tabs if t.get("type") == "page")
            break
        except (OSError, ValueError, StopIteration):
            time.sleep(0.5)
    if wsurl is None:
        msg = "no Chrome page target"
        raise RuntimeError(msg)
    ws = WS(wsurl)
    ws.call("Page.enable")
    ws.call("Runtime.enable")
    ws.call("Emulation.setDeviceMetricsOverride", width=1366, height=900, deviceScaleFactor=1, mobile=False)
    ev(ws, "1")
    return chrome, ws


def _path_a_investigation(ws: WS) -> None:
    nav(ws, BASE + "/?screen=workbench&w.fn=catalog&theme=light")
    shot(ws, "A01_catalog")
    cat = view_text(ws)
    verdict("A1 каталог F1 открыт", "Хлеб" in cat and "Каталог" in cat,
            f"{len(cat)} знаков текста; есть «Хлеб»: {'Хлеб' in cat}")
    click(ws, "a.go[data-go=overview]", full_nav=True)
    shot(ws, "A02_overview_monitoring")
    has_row = ev(ws, "!!document.querySelector('a.go[data-go=inv][data-pair=bread_flour1]')")
    verdict("A2 обзор всех пар (F3) содержит пару bread_flour1 со ссылкой на расследование", has_row, qs(ws))
    click(ws, "a.go[data-go=inv][data-pair=bread_flour1]", full_nav=True)
    q_inv = qs(ws)
    shot(ws, "A03_investigation")
    inv0 = view_text(ws)
    verdict("A3 расследование F4 bread_flour1 открыто", "w.pair=bread_flour1" in q_inv and "w.fn=inv" in q_inv, q_inv)
    click(ws, "button.pick.tick[data-param='w.volume']")
    type_into(ws, "input[data-param='w.volume0']", "1200")
    type_into(ws, "input[data-param='w.volume1']", "1100")
    click(ws, "button.pick.tick[data-param='w.margin']")
    type_into(ws, "input[data-param='w.margin0']", "0.2")
    type_into(ws, "input[data-param='w.margin1']", "0.3")
    q_data = qs(ws)
    shot(ws, "A04_investigation_with_volume_margin")
    inv1 = view_text(ws)
    (OUT / "A04_view.txt").write_text(inv1, encoding="utf-8")
    okq = all(x in q_data for x in ("w.volume=1", "w.volume0=1200", "w.volume1=1100", "w.margin=1", "w.margin0=0.2",
                                     "w.margin1=0.3"))
    verdict("A4 объём и маржа введены через форму (адрес содержит все 6 параметров), страница пересчитана",
            okq and inv1 != inv0, q_data)


def _path_a_claim_and_case(ws: WS) -> str:
    click(ws, "a.go[data-go=claim]", full_nav=True)
    q_claim = qs(ws)
    shot(ws, "A05_claim_from_pair")
    verdict("A5 переход «проверить утверждение» со страницы пары (товар и периоды пары в ссылке)",
            "w.fn=claim" in q_claim and "w.c.lk.product" in q_claim, q_claim)
    claim_link_url = str(ev(ws, "location.href"))
    type_into(ws, "input[data-text]", "Цена на хлеб выросла на 5% с марта 2024 по март 2025")
    q_c = qs(ws)
    shot(ws, "A06_claim_bread_result")
    ctext = view_text(ws)
    (OUT / "A06_view.txt").write_text(ctext, encoding="utf-8")
    log("  claim url:", q_c)
    has_add = ev(ws, "!!document.querySelector('a.go[data-go=case-add]')")
    verdict("A6 утверждение о хлебе разобрано и проверено (есть результат и ссылка «Добавить в дело»)",
            "w.c.text=" in q_c and has_add, "ссылка «Добавить в дело»: " + str(has_add))
    click(ws, "a.go[data-go=case-add]", full_nav=True)
    q_case = qs(ws)
    shot(ws, "A07_case_after_add")
    case_txt = view_text(ws)
    (OUT / "A07_view.txt").write_text(case_txt, encoding="utf-8")
    has_files = ev(ws, "!!document.querySelector('a.go[data-go=case-html]') && "
                       "!!document.querySelector('a.go[data-go=case-json]')")
    verdict("A7 «Добавить в дело»: страница дела, ссылки /case.html и /case.json",
            "w.fn=case" in q_case and has_files, q_case)
    st, ch = http("GET", "/case.html")
    (OUT / "case.html").write_bytes(ch)
    st2, cj = http("GET", "/case.json")
    (OUT / "case.json").write_bytes(cj)
    try:
        doc = json.loads(cj.decode("utf-8"))
    except ValueError:
        doc = {}
    steps = doc.get("steps") or []
    log("  case.json keys:", sorted(doc)[:30])
    log("  case.json status:", doc.get("status"), "steps:", len(steps), "fns:", [s.get("fn") for s in steps])
    verdict("A8 выгрузка /case.html и /case.json (HTTP 200, дело со статусом ok и шагом claims_live.check)",
            st == HTTP_OK and st2 == HTTP_OK and doc.get("status") == "ok"
            and any(s.get("fn") == "claims_live.check" for s in steps),
            f"case.html {st} {len(ch)} B; case.json {st2} {len(cj)} B status={doc.get('status')} steps={len(steps)}")
    nav(ws, BASE + "/case.html")
    ws.call("Emulation.setDeviceMetricsOverride", width=1366, height=900, deviceScaleFactor=1, mobile=False)
    data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True)["data"]
    (OUT / "A08_case_html.png").write_bytes(base64.b64decode(data))
    return claim_link_url


def _path_b(ws: WS, claim_link_url: str) -> None:
    nav(ws, claim_link_url)
    type_into(ws, "input[data-text]", "Цена на бананы выросла на 5% с марта 2024 по март 2025")
    q_b = qs(ws)
    shot(ws, "B01_claim_bananas_from_bread_pair")
    btxt = view_text(ws)
    (OUT / "B01_view.txt").write_text(btxt, encoding="utf-8")
    query = ev(ws, "(function(){var u=new URLSearchParams(location.search); u.delete('screen'); u.delete('theme'); "
                   "return u.toString();})()")
    frag = opener.open(BASE + "/view/workbench?" + query, timeout=60).read().decode("utf-8")
    (OUT / "B01_fragment.html").write_text(frag, encoding="utf-8")
    log("  bananas url:", q_b)
    log("  bananas hero:", ev(ws, "(function(){var h=document.querySelector('#view .hero'); "
                                  "return h? h.className+' | '+h.innerText.slice(0,300):'no hero'})()"))
    b_add = ev(ws, "!!document.querySelector('a.go[data-go=case-add]')")
    log("  bananas: case-add link present:", b_add)


def _path_c(ws: WS) -> None:
    nav(ws, BASE + "/?screen=workbench&w.fn=demo&w.step=1&theme=light")
    demo_ok = []
    for step in range(1, DEMO_STEPS + 1):
        q = qs(ws)
        shot(ws, f"C0{step}_demo_step{step}")
        txt = view_text(ws)
        (OUT / f"C0{step}_view.txt").write_text(txt, encoding="utf-8")
        good = f"w.step={step}" in q or (step == 1 and "w.step" not in q)
        bad = "внутренний сбой" in txt or "Запрос отклонён" in txt
        demo_ok.append(good and not bad)
        log(f"  demo step {step}: url ok={good} error_text={bad} chars={len(txt)}")
        if step < DEMO_STEPS:
            click(ws, "a.go[data-go=demo-next]", full_nav=True)
    has_case_links = ev(ws, "!!document.querySelector('a[data-go=case-html]') && "
                            "!!document.querySelector('a[data-go=case-json]')")
    verdict("C1 режим демонстрации: шаги 1–6 открываются кнопкой «дальше», шаг 6 даёт ссылки на дело",
            all(demo_ok) and has_case_links, f"шаги: {demo_ok}; ссылки дела на шаге 6: {has_case_links}")
    _, cj2 = http("GET", "/case.json")
    (OUT / "case_after_demo.json").write_bytes(cj2)
    d2 = json.loads(cj2.decode("utf-8"))
    log("  case after demo:", d2.get("status"), [s.get("fn") for s in d2.get("steps") or []])


def _journal_check(ws: WS, journal: Path) -> None:
    nav(ws, BASE + "/?screen=workbench&w.fn=status&theme=light")
    shot(ws, "D01_status_journal")
    st_txt = view_text(ws)
    lines = [json.loads(ln) for ln in journal.read_text(encoding="utf-8").splitlines() if ln.strip()]
    fns: dict[str, int] = {}
    for e in lines:
        fns[e.get("function")] = fns.get(e.get("function"), 0) + 1
    steps = {(e.get("params") or {}).get("step") for e in lines if e.get("function") == "DEMO"}
    demo_steps = sorted(s for s in steps if s is not None)
    log("  journal entries by function:", fns, "DEMO steps:", demo_steps)
    verdict("D1 в журнале запусков есть записи DEMO для шагов 1–6 (файл) и они видны на экране F9",
            demo_steps == [1, 2, 3, 4, 5, 6] and "DEMO" in st_txt, f"{fns}; DEMO steps {demo_steps}")


def main() -> int:
    """Run paths A-D in Chrome, then the F9 probes; write results.json; exit code 0 only if all PASS."""
    journal = OUT / "runs.jsonl"
    if journal.exists():
        journal.unlink()
    srv_log = (OUT / "server.log").open("w", encoding="utf-8", errors="replace")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    srv = subprocess.Popen([PY, "-m", "mc_demo.serve", "--port", str(PORT), "--journal", str(journal)],  # noqa: S603
                           cwd=MC, env=env, stdout=srv_log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    atexit.register(kill_tree, srv.pid)
    chrome = None
    try:
        up, waited = _wait_health(srv)
        log(f"server health: {'ok' if up else 'NOT UP'} after {waited:.1f} s")
        if not up:
            return 3
        srv_log.flush()
        _check_startup(journal)
        chrome, ws = _start_chrome()
        # ---- path A: catalog -> overview (monitoring) -> bread_flour1 -> investigation with data -> claim -> case
        _path_a_investigation(ws)
        claim_link_url = _path_a_claim_and_case(ws)
        # ---- path B: bananas from the bread pair page -> refusal, not a bread check
        _path_b(ws, claim_link_url)
        # ---- path C: demo mode steps 1..6
        _path_c(ws)
        # ---- journal: DEMO entries
        _journal_check(ws, journal)
    finally:
        if chrome is not None:
            kill_tree(chrome.pid)
    try:
        f9_probes()
    finally:
        kill_tree(srv.pid)
        srv_log.close()
        shutil.rmtree(PROFILE, ignore_errors=True)
    srv_text = (OUT / "server.log").read_text(encoding="utf-8", errors="replace")
    crashes = [ln for ln in srv_text.splitlines() if "сбой при обработке" in ln or "Traceback" in ln]
    verdict("F9 нет внутренних сбоев (500/Traceback) в журнале сервера за весь прогон", not crashes,
            f"{len(crashes)}: {crashes[:3]}")
    (OUT / "results.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=1), encoding="utf-8")
    log("SUMMARY:", sum(r[1] == "PASS" for r in RESULTS), "PASS,", sum(r[1] == "FAIL" for r in RESULTS), "FAIL")
    return 0 if all(r[1] == "PASS" for r in RESULTS) else 1


LONG_TEXT = "%D0%B0" * 501
PROBES: list[tuple[str, str, str, set[int]]] = [
    # (description, method, target, expected codes)
    ("неизвестный экран", "GET", "/?screen=nope", {400}),
    ("неизвестная тема", "GET", "/?theme=x", {400}),
    ("неизвестный язык", "GET", "/?lang=xx", {400}),
    ("повтор параметра", "GET", "/?lang=ru&lang=ru", {400}),
    ("параметр без '='", "GET", "/?abc", {400}),
    ("пустое имя параметра", "GET", "/?=1", {400}),
    ("битый UTF-8 в значении", "GET", "/?screen=workbench&w.c.text=%FF%FE&w.fn=claim", {400}),
    ("битое %-кодирование", "GET", "/?screen=%ZZ", {400}),
    ("25 параметров", "GET", "/?" + "&".join(f"p{i}=1" for i in range(25)), {400}),
    ("значение 201 знак", "GET", "/?screen=" + "a" * 201, {400}),
    ("неизвестная функция", "GET", "/?screen=workbench&w.fn=rm", {400}),
    ("неизвестная пара", "GET", "/?screen=workbench&w.fn=inv&w.pair=../../etc", {400}),
    ("окно вне списка", "GET", "/?screen=workbench&w.fn=inv&w.pair=bread_flour1&w.end=2099-01", {400}),
    ("длина окна вне списка", "GET", "/?screen=workbench&w.fn=inv&w.len=7", {400}),
    ("число не число", "GET", "/?screen=workbench&w.fn=inv&w.volume=1&w.volume0=1e5&w.volume1=2", {400}),
    ("число без отметки", "GET", "/?screen=workbench&w.fn=inv&w.volume0=1&w.volume1=2", {400}),
    ("отметка не 0/1", "GET", "/?screen=workbench&w.fn=inv&w.volume=2", {400}),
    ("NaN", "GET", "/?screen=workbench&w.fn=inv&w.volume=1&w.volume0=NaN&w.volume1=1", {400}),
    ("шаг демо 7", "GET", "/?screen=workbench&w.fn=demo&w.step=7", {400}),
    ("шаг демо вне demo", "GET", "/?screen=workbench&w.fn=inv&w.step=2", {400}),
    ("шаг дела 0", "GET", "/?screen=workbench&w.fn=case&w.add=0", {400}),
    ("шаг дела не существует", "GET", "/?screen=workbench&w.fn=case&w.add=999999", {400}),
    ("текст 501 знак", "GET", "/?screen=workbench&w.fn=claim&w.c.text=" + LONG_TEXT, {400, 414}),
    ("управляющий знак в тексте", "GET", "/?screen=workbench&w.fn=claim&w.c.text=%D1%85%01", {400}),
    ("U+2028 в тексте", "GET", "/?screen=workbench&w.fn=claim&w.c.text=%E2%80%A8", {400}),
    ("язык текста вне списка", "GET", "/?screen=workbench&w.fn=claim&w.c.tl=en&w.c.text=x", {400}),
    ("поле формы не существует", "GET", "/?screen=workbench&w.fn=claim&w.c.evil=1", {400}),
    ("пример не существует", "GET", "/?screen=workbench&w.fn=claim&w.c.ex=nope", {400}),
    ("журнал F6 путём", "GET", "/?screen=workbench&w.fn=det&w.d.journal=..%2F..%2Fdata", {400}),
    ("неизвестный параметр w.", "GET", "/?screen=workbench&w.zzz=1", {400}),
    ("неизвестный параметр", "GET", "/?screen=workbench&evil=1", {400}),
    ("месяцы обзора наоборот", "GET", "/?screen=workbench&w.fn=overview&w.from=2025-01&w.to=2024-01", {400}),
    ("/health с параметром", "GET", "/health?x=1", {400}),
    ("/case.json с параметром", "GET", "/case.json?x=1", {400}),
    ("/case.html с параметром", "GET", "/case.html?a=b", {400}),
    ("/origin чужой параметр", "GET", "/origin?file=/etc/passwd", {400}),
    ("/origin неизвестная запись", "GET", "/origin?set=..%2F..&id=x", {400, 404}),
    ("/view неизвестный экран", "GET", "/view/../../serve.py", {404}),
    ("шрифт с ..", "GET", "/static/fonts/../serve.py", {404}),
    ("шрифт закодированный ..", "GET", "/static/fonts/%2e%2e%2fserve.py", {404}),
    ("шрифт не из списка", "GET", "/static/fonts/x.woff2", {404}),
    ("файл пакета", "GET", "/mc_demo/serve.py", {404}),
    ("неизвестный путь", "GET", "/etc/passwd", {404}),
    ("абсолютный URI в строке запроса", "GET", "http://evil.example/", {400, 404}),
    ("адрес 4001 знак", "GET", "/?screen=workbench&x=" + "a" * 3990, {414}),
    ("адрес 70000 знаков", "GET", "/?" + "a" * 70000, {414}),
    ("POST", "POST", "/", {405}), ("POST с телом", "POST", "/case.json", {405}),
    ("PUT", "PUT", "/", {405}), ("DELETE", "DELETE", "/case.json", {405}), ("PATCH", "PATCH", "/", {405}),
    ("OPTIONS", "OPTIONS", "/", {405}), ("HEAD", "HEAD", "/", {405}),
    ("TRACE", "TRACE", "/", {405, 501}), ("CONNECT", "CONNECT", "127.0.0.1:1", {400, 405, 501}),
    ("метод-мусор", "FOO", "/", {405, 501}),
]


def _raw_probes() -> list[tuple[str, bytes, set[int | None]]]:
    return [
        ("чужой Host", b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n", {400}),
        ("Host с другим портом", f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{PORT + 1}\r\n\r\n".encode(), {400}),
        ("без Host (HTTP/1.0)", b"GET / HTTP/1.0\r\n\r\n", {400}),
        ("мусорная строка запроса", b"\x00\xff\xfe garbage\r\n\r\n", {400}),
        ("HTTP/0.9", b"GET /\r\n\r\n", {400, None}),
        ("версия HTTP/9.9", b"GET / HTTP/9.9\r\nHost: x\r\n\r\n", {400, 505}),
        ("101 заголовок", b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n" % PORT
         + b"".join(b"X-%d: y\r\n" % i for i in range(101)) + b"\r\n", {431, 400}),
        ("заголовок 70000 знаков", b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX: " % PORT + b"a" * 70000
         + b"\r\n\r\n", {400, 431}),
    ]


def f9_probes() -> None:
    """Garbage input: a refusal is expected (4xx/501), neither 200 nor 500; the server is alive afterwards."""
    res_rows = []
    all_ok = True
    for desc, m, target, want in PROBES:
        body = b"x=1" if desc == "POST с телом" else None
        code: int | None
        try:
            code, data = http(m, target, body=body)
        except PROBE_ERRORS as exc:
            code, data = None, repr(exc).encode()
        ok = code in want
        all_ok &= ok
        res_rows.append({"case": desc, "method": m,
                         "target": target[:TARGET_SHOWN] + ("…" if len(target) > TARGET_SHOWN else ""),
                         "len": len(target), "code": code, "want": sorted(want), "ok": ok,
                         "body": data[:160].decode("utf-8", "replace")})
        log(f"  [{'ok' if ok else 'XX'}] {code} {m} {desc} ({len(target)} зн.)")
    for desc, raw, raw_want in _raw_probes():
        try:
            code, data = _raw_request(raw)
        except PROBE_ERRORS as exc:
            code, data = None, repr(exc).encode()
        ok = code in raw_want
        all_ok &= ok
        res_rows.append({"case": desc, "raw": raw[:80].decode("latin-1"), "code": code,
                         "want": sorted(x for x in raw_want if x is not None), "ok": ok,
                         "body": data[:160].decode("utf-8", "replace")})
        log(f"  [{'ok' if ok else 'XX'}] {code} RAW {desc}")
    alive = http("GET", "/health")
    (OUT / "F9_garbage_input.json").write_text(json.dumps(res_rows, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = [r for r in res_rows if not r["ok"]]
    verdict("F9 отказ на мусорном вводе (параметры, длинный адрес, не-GET, заголовки)", all_ok,
            f"{len(res_rows) - len(bad)}/{len(res_rows)} как ожидалось; расхождения: "
            + "; ".join(f"{r['case']}→{r['code']}" for r in bad))
    verdict("F9 сервер жив после мусорного ввода (/health)", alive[0] == HTTP_OK and alive[1] == b"ok", str(alive))


if __name__ == "__main__":
    sys.exit(main())
