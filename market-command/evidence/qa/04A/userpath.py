"""Agent 04 QA (04-A): automated user path through a running mc_demo server in headless Chrome (CDP), plus F9 probes.

usage: python -I -X utf8 userpath.py <market-command dir> <python exe> <out dir> [server port] [cdp port]

Starts the server and Chrome itself and always stops both. Not a manual test: clicks are element.click() from CDP,
typing is Input.insertText into the focused field followed by blur (the page's 'change' handler).
"""
import base64, http.client as hc, json, os, re, socket, struct, subprocess, sys, time, urllib.request
from pathlib import Path

MC, PY, OUT = Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3]).resolve()
PORT = int(sys.argv[4]) if len(sys.argv) > 4 else 8772
DPORT = int(sys.argv[5]) if len(sys.argv) > 5 else 9333
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PROFILE = OUT.parent / "chrome_userpath_profile"
OUT.mkdir(parents=True, exist_ok=True)
BASE = f"http://127.0.0.1:{PORT}"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
RESULTS = []          # (item, verdict, detail)
LOG = open(OUT / "userpath_log.txt", "w", encoding="utf-8")


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    LOG.write(s + "\n"); LOG.flush()


def verdict(item, ok, detail=""):
    RESULTS.append((item, "PASS" if ok else "FAIL", detail))
    log(f"[{'PASS' if ok else 'FAIL'}] {item}: {detail}")


# ---------- minimal websocket (RFC 6455) client for CDP ----------
class WS:
    def __init__(self, url):
        m = re.match(r"ws://([^:/]+):(\d+)(/.*)", url)
        self.s = socket.create_connection((m.group(1), int(m.group(2))), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {m.group(3)} HTTP/1.1\r\nHost: {m.group(1)}:{m.group(2)}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.s.recv(4096)
        assert b" 101 " in buf.split(b"\r\n")[0], buf[:200]
        self.rest = buf.split(b"\r\n\r\n", 1)[1]
        self.n = 0

    def _recv(self, k):
        while len(self.rest) < k:
            chunk = self.s.recv(65536)
            if not chunk:
                raise EOFError
            self.rest += chunk
        out, self.rest = self.rest[:k], self.rest[k:]
        return out

    def send(self, obj):
        data = json.dumps(obj).encode()
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126); hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127); hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        self.s.sendall(bytes(hdr) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        msg = b""
        while True:
            b0, b1 = self._recv(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._recv(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._recv(8))[0]
            payload = self._recv(n)
            op = b0 & 0x0F
            if op in (0x1, 0x0, 0x2):
                msg += payload
                if b0 & 0x80:
                    return json.loads(msg.decode("utf-8"))
            # ignore ping/pong/close

    def call(self, method, **params):
        self.n += 1
        self.send({"id": self.n, "method": method, "params": params})
        while True:
            r = self.recv()
            if r.get("id") == self.n:
                if "error" in r:
                    raise RuntimeError(f"{method}: {r['error']}")
                return r.get("result", {})


def ev(ws, expr):
    r = ws.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
    if "exceptionDetails" in r:
        raise RuntimeError(f"JS: {expr[:80]}: {r['exceptionDetails'].get('text')}")
    return r["result"].get("value")


def settle(ws, timeout=60):
    t0 = time.time()
    time.sleep(0.3)
    while time.time() - t0 < timeout:
        try:
            ok = ev(ws, "document.readyState==='complete' && !!document.getElementById('view') && "
                        "!document.getElementById('view').hasAttribute('aria-busy')")
        except Exception:
            ok = False
        if ok:
            time.sleep(0.4)
            return True
        time.sleep(0.25)
    return False


def nav(ws, url):
    ws.call("Page.navigate", url=url)
    time.sleep(0.5)
    return settle(ws)


def shot(ws, name):
    h = ev(ws, "Math.min(Math.max(document.documentElement.scrollHeight, 900), 6000)")
    ws.call("Emulation.setDeviceMetricsOverride", width=1366, height=int(h), deviceScaleFactor=1, mobile=False)
    data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True)["data"]
    ws.call("Emulation.setDeviceMetricsOverride", width=1366, height=900, deviceScaleFactor=1, mobile=False)
    p = OUT / f"{name}.png"
    p.write_bytes(base64.b64decode(data))
    log(f"  screenshot {p.name} ({p.stat().st_size} B) url={ev(ws, 'location.pathname+location.search')}")
    return p


def click(ws, css, full_nav=False):
    found = ev(ws, f"(function(){{var e=document.querySelector({json.dumps(css)}); if(!e) return false; e.scrollIntoView(); e.click(); return true;}})()")
    if not found:
        raise RuntimeError(f"element not found: {css}")
    time.sleep(0.6 if full_nav else 0.2)
    settle(ws)


def type_into(ws, css, text):
    ok = ev(ws, f"(function(){{var e=document.querySelector({json.dumps(css)}); if(!e) return false; e.focus(); e.value=''; return document.activeElement===e;}})()")
    if not ok:
        raise RuntimeError(f"input not focusable: {css}")
    ws.call("Input.insertText", text=text)
    ev(ws, f"document.querySelector({json.dumps(css)}).blur()")   # native 'change' on blur
    time.sleep(0.3)
    settle(ws)


def view_text(ws):
    return ev(ws, "document.getElementById('view').innerText")


def qs(ws):
    return ev(ws, "decodeURIComponent(location.search)")


def http(method, target, host=None, body=None, raw=None):
    if raw is not None:
        s = socket.create_connection(("127.0.0.1", PORT), timeout=30)
        s.sendall(raw)
        data = b""
        try:
            while True:
                c = s.recv(65536)
                if not c:
                    break
                data += c
        except socket.timeout:
            pass
        s.close()
        line = data.split(b"\r\n", 1)[0].decode("latin-1")
        m = re.match(r"HTTP/1\.\d (\d{3})", line)
        return (int(m.group(1)) if m else None), data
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


def main():
    journal = OUT / "runs.jsonl"
    if journal.exists():
        journal.unlink()
    srv_log = open(OUT / "server.log", "w", encoding="utf-8", errors="replace")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    srv = subprocess.Popen([PY, "-m", "mc_demo.serve", "--port", str(PORT), "--journal", str(journal)], cwd=MC, env=env,
                           stdout=srv_log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    import atexit
    atexit.register(lambda: subprocess.run(["taskkill", "/PID", str(srv.pid), "/T", "/F"], capture_output=True))
    chrome = None
    try:
        t0 = time.time()
        up = False
        while time.time() - t0 < 180 and srv.poll() is None:
            try:
                up = opener.open(BASE + "/health", timeout=2).read() == b"ok"
                if up:
                    break
            except Exception:
                time.sleep(0.5)
        log(f"server health: {'ok' if up else 'NOT UP'} after {time.time() - t0:.1f} s")
        if not up:
            return 3
        srv_log.flush()
        start_lines = (OUT / "server.log").read_text(encoding="utf-8", errors="replace").splitlines()[:4]
        for l in start_lines:
            log("  server:", l)
        verdict("F9 самопроверка при старте (stdout сервера)", any("самопроверка PASS" in l for l in start_lines),
                next((l for l in start_lines if "самопроверка" in l), "нет строки"))
        first = json.loads(journal.read_text(encoding="utf-8").splitlines()[0]) if journal.exists() else {}
        verdict("F9 запись server_start в журнале до первого запроса",
                first.get("function") == "F9" and (first.get("params") or {}).get("event") == "server_start"
                and (first.get("params") or {}).get("selfcheck") == "PASS",
                json.dumps({k: first.get(k) for k in ("at", "function", "status")}, ensure_ascii=False)
                + " params.selfcheck=" + str((first.get("params") or {}).get("selfcheck")))

        PROFILE.mkdir(parents=True, exist_ok=True)
        chrome = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--no-proxy-server",
                                   "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={PROFILE}",
                                   f"--remote-debugging-port={DPORT}", "--window-size=1366,900", "about:blank"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wsurl = None
        for _ in range(60):
            try:
                tabs = json.loads(opener.open(f"http://127.0.0.1:{DPORT}/json/list", timeout=2).read())
                wsurl = next(t["webSocketDebuggerUrl"] for t in tabs if t.get("type") == "page")
                break
            except Exception:
                time.sleep(0.5)
        ws = WS(wsurl)
        ws.call("Page.enable"); ws.call("Runtime.enable")
        ws.call("Emulation.setDeviceMetricsOverride", width=1366, height=900, deviceScaleFactor=1, mobile=False)
        ev(ws, "1")
        errors = []

        # ---- path A: catalog -> overview (monitoring) -> bread_flour1 -> investigation with data -> claim -> case
        nav(ws, BASE + "/?screen=workbench&w.fn=catalog&theme=light")
        shot(ws, "A01_catalog")
        cat = view_text(ws)
        verdict("A1 каталог F1 открыт", "Хлеб" in cat and "Каталог" in cat, f"{len(cat)} знаков текста; есть «Хлеб»: {'Хлеб' in cat}")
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
        click(ws, "a.go[data-go=claim]", full_nav=True)
        q_claim = qs(ws)
        shot(ws, "A05_claim_from_pair")
        verdict("A5 переход «проверить утверждение» со страницы пары (товар и периоды пары в ссылке)",
                "w.fn=claim" in q_claim and "w.c.lk.product" in q_claim, q_claim)
        claim_link_url = ev(ws, "location.href")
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
        has_files = ev(ws, "!!document.querySelector('a.go[data-go=case-html]') && !!document.querySelector('a.go[data-go=case-json]')")
        verdict("A7 «Добавить в дело»: страница дела, ссылки /case.html и /case.json", "w.fn=case" in q_case and has_files, q_case)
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
                st == 200 and st2 == 200 and doc.get("status") == "ok" and any(s.get("fn") == "claims_live.check" for s in steps),
                f"case.html {st} {len(ch)} B; case.json {st2} {len(cj)} B status={doc.get('status')} steps={len(steps)}")
        nav(ws, BASE + "/case.html")
        ws.call("Emulation.setDeviceMetricsOverride", width=1366, height=900, deviceScaleFactor=1, mobile=False)
        data = ws.call("Page.captureScreenshot", format="png", captureBeyondViewport=True)["data"]
        (OUT / "A08_case_html.png").write_bytes(base64.b64decode(data))

        # ---- path B: bananas from the bread pair page -> refusal, not a bread check
        nav(ws, claim_link_url)
        type_into(ws, "input[data-text]", "Цена на бананы выросла на 5% с марта 2024 по март 2025")
        q_b = qs(ws)
        shot(ws, "B01_claim_bananas_from_bread_pair")
        btxt = view_text(ws)
        (OUT / "B01_view.txt").write_text(btxt, encoding="utf-8")
        frag = opener.open(BASE + "/view/workbench?" + ev(ws, "(function(){var u=new URLSearchParams(location.search); u.delete('screen'); u.delete('theme'); return u.toString();})()"), timeout=60).read().decode("utf-8")
        (OUT / "B01_fragment.html").write_text(frag, encoding="utf-8")
        log("  bananas url:", q_b)
        log("  bananas hero:", ev(ws, "(function(){var h=document.querySelector('#view .hero'); return h? h.className+' | '+h.innerText.slice(0,300):'no hero'})()"))
        b_add = ev(ws, "!!document.querySelector('a.go[data-go=case-add]')")
        log("  bananas: case-add link present:", b_add)

        # ---- path C: demo mode steps 1..6
        nav(ws, BASE + "/?screen=workbench&w.fn=demo&w.step=1&theme=light")
        demo_ok = []
        for step in range(1, 7):
            q = qs(ws)
            shot(ws, f"C0{step}_demo_step{step}")
            txt = view_text(ws)
            (OUT / f"C0{step}_view.txt").write_text(txt, encoding="utf-8")
            good = f"w.step={step}" in q or (step == 1 and "w.step" not in q)
            bad = "внутренний сбой" in txt or "Запрос отклонён" in txt
            demo_ok.append(good and not bad)
            log(f"  demo step {step}: url ok={good} error_text={bad} chars={len(txt)}")
            if step < 6:
                click(ws, "a.go[data-go=demo-next]", full_nav=True)
        has_case_links = ev(ws, "!!document.querySelector('a[data-go=case-html]') && !!document.querySelector('a[data-go=case-json]')")
        verdict("C1 режим демонстрации: шаги 1–6 открываются кнопкой «дальше», шаг 6 даёт ссылки на дело",
                all(demo_ok) and has_case_links, f"шаги: {demo_ok}; ссылки дела на шаге 6: {has_case_links}")
        st, cj2 = http("GET", "/case.json")
        (OUT / "case_after_demo.json").write_bytes(cj2)
        d2 = json.loads(cj2.decode("utf-8"))
        log("  case after demo:", d2.get("status"), [s.get("fn") for s in d2.get("steps") or []])

        # ---- journal: DEMO entries
        nav(ws, BASE + "/?screen=workbench&w.fn=status&theme=light")
        shot(ws, "D01_status_journal")
        st_txt = view_text(ws)
        lines = [json.loads(l) for l in journal.read_text(encoding="utf-8").splitlines() if l.strip()]
        fns = {}
        for e in lines:
            fns[e.get("function")] = fns.get(e.get("function"), 0) + 1
        demo_steps = sorted({(e.get("params") or {}).get("step") for e in lines if e.get("function") == "DEMO"})
        log("  journal entries by function:", fns, "DEMO steps:", demo_steps)
        verdict("D1 в журнале запусков есть записи DEMO для шагов 1–6 (файл) и они видны на экране F9",
                demo_steps == [1, 2, 3, 4, 5, 6] and "DEMO" in st_txt, f"{fns}; DEMO steps {demo_steps}")
        ws.call("Browser.close") if False else None
    finally:
        if chrome is not None:
            subprocess.run(["taskkill", "/PID", str(chrome.pid), "/T", "/F"], capture_output=True)
    try:
        f9_probes()
    finally:
        subprocess.run(["taskkill", "/PID", str(srv.pid), "/T", "/F"], capture_output=True)
        srv_log.close()
        import shutil
        shutil.rmtree(PROFILE, ignore_errors=True)
    srv_text = (OUT / "server.log").read_text(encoding="utf-8", errors="replace")
    crashes = [l for l in srv_text.splitlines() if "сбой при обработке" in l or "Traceback" in l]
    verdict("F9 нет внутренних сбоев (500/Traceback) в журнале сервера за весь прогон", not crashes, f"{len(crashes)}: {crashes[:3]}")
    (OUT / "results.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=1), encoding="utf-8")
    log("SUMMARY:", sum(r[1] == "PASS" for r in RESULTS), "PASS,", sum(r[1] == "FAIL" for r in RESULTS), "FAIL")
    return 0 if all(r[1] == "PASS" for r in RESULTS) else 1


def f9_probes():
    """Garbage input: a refusal is expected (4xx/501), neither 200 nor 500; the server is alive afterwards."""
    long_text = "%D0%B0" * 501
    cases = [
        # (description, method, target, expected codes, extra)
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
        ("текст 501 знак", "GET", "/?screen=workbench&w.fn=claim&w.c.text=" + long_text, {400, 414}),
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
    res_rows = []
    all_ok = True
    for desc, m, target, want in cases:
        body = b"x=1" if desc == "POST с телом" else None
        try:
            code, data = http(m, target, body=body)
        except Exception as exc:
            code, data = None, repr(exc).encode()
        ok = code in want
        all_ok &= ok
        res_rows.append({"case": desc, "method": m, "target": target[:120] + ("…" if len(target) > 120 else ""),
                         "len": len(target), "code": code, "want": sorted(want), "ok": ok,
                         "body": data[:160].decode("utf-8", "replace")})
        log(f"  [{'ok' if ok else 'XX'}] {code} {m} {desc} ({len(target)} зн.)")
    raw_cases = [
        ("чужой Host", b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n", {400}),
        ("Host с другим портом", f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{PORT + 1}\r\n\r\n".encode(), {400}),
        ("без Host (HTTP/1.0)", b"GET / HTTP/1.0\r\n\r\n", {400}),
        ("мусорная строка запроса", b"\x00\xff\xfe garbage\r\n\r\n", {400}),
        ("HTTP/0.9", b"GET /\r\n\r\n", {400, None}),
        ("версия HTTP/9.9", b"GET / HTTP/9.9\r\nHost: x\r\n\r\n", {400, 505}),
        ("101 заголовок", b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n" % PORT
         + b"".join(b"X-%d: y\r\n" % i for i in range(101)) + b"\r\n", {431, 400}),
        ("заголовок 70000 знаков", b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX: " % PORT + b"a" * 70000 + b"\r\n\r\n",
         {400, 431}),
    ]
    for desc, raw, want in raw_cases:
        try:
            code, data = http(None, None, raw=raw)
        except Exception as exc:
            code, data = None, repr(exc).encode()
        ok = code in want
        all_ok &= ok
        res_rows.append({"case": desc, "raw": raw[:80].decode("latin-1"), "code": code, "want": sorted(x for x in want if x),
                         "ok": ok, "body": data[:160].decode("utf-8", "replace")})
        log(f"  [{'ok' if ok else 'XX'}] {code} RAW {desc}")
    alive = http("GET", "/health")
    (OUT / "F9_garbage_input.json").write_text(json.dumps(res_rows, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = [r for r in res_rows if not r["ok"]]
    verdict("F9 отказ на мусорном вводе (параметры, длинный адрес, не-GET, заголовки)", all_ok,
            f"{len(res_rows) - len(bad)}/{len(res_rows)} как ожидалось; расхождения: "
            + "; ".join(f"{r['case']}→{r['code']}" for r in bad))
    verdict("F9 сервер жив после мусорного ввода (/health)", alive[0] == 200 and alive[1] == b"ok", str(alive))


if __name__ == "__main__":
    sys.exit(main())
