#!/usr/bin/env python3
"""Браузерный сквозной прогон (T-INT-8): headless Chrome без сети, управление по CDP через websocket стандартной библиотеки.

    python3 scripts/browser_e2e.py <репозиторий> [--out <каталог>] [--chrome /usr/bin/google-chrome]

Что делает: поднимает `python -m mc_demo.serve` из репозитория (журнал во временном файле), запускает Chrome с
--no-proxy-server под `unshare -rn` (если доступен; иначе считает запросы наружу через CDP) и ходит по цепочке
настоящими щелчками мыши (Input.dispatchMouseEvent): каталог -> обзор -> «Подробно» -> «Исследовать эту пару» ->
ввод чисел -> «Проверить утверждение по этой паре» с текстом -> «Добавить в дело» -> страница дела -> скачивание
/case.html и /case.json браузером. Скачанные файлы сверяются с GET побайтно, хеши шагов дела — со страницами.
Ошибки консоли и запросы наружу считаются. Снимки 1280x800 и 1920x1080 каждого шага — в
evidence/mvp/integration/browser_<head>/. Отчёт — browser_<head>.json рядом. Новых пакетов не требуется.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZES = ((1280, 800), (1920, 1080))
SNIPPET = 200
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", ""}


# ---------------------------------------------------------------- websocket / CDP

class WebSocket:
    def __init__(self, url: str, timeout: float = 60):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=timeout)
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        path = u.path + (("?" + u.query) if u.query else "")
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket: рукопожатие оборвано")
            buf += chunk
        head, self.rest = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError("websocket: " + head.split(b"\r\n")[0].decode("latin1"))

    def _read(self, n: int) -> bytes:
        while len(self.rest) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("websocket закрыт")
            self.rest += chunk
        out, self.rest = self.rest[:n], self.rest[n:]
        return out

    def send(self, text: str) -> None:
        data = text.encode()
        n = len(data)
        head = bytearray([0x81])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = secrets.token_bytes(4)
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str | None:
        """Следующее текстовое сообщение; None — по тайм-ауту сокета."""
        msg = b""
        while True:
            try:
                b1, b2 = self._read(2)
            except socket.timeout:
                return None
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(n)
            if op == 0x8:
                raise ConnectionError("websocket закрыт сервером")
            if op == 0x9:  # ping -> pong
                self.sock.sendall(bytes([0x8A, 0x80 | len(payload)]) + b"\0\0\0\0" + payload[:0])
                continue
            if op in (0x1, 0x0, 0x2):
                msg += payload
                if fin:
                    return msg.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class CDP:
    def __init__(self, ws_url: str):
        self.ws = WebSocket(ws_url)
        self.ws.sock.settimeout(1.0)
        self.n = 0
        self.events: list[dict] = []

    def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 60):
        self.n += 1
        mid = self.n
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        end = time.time() + timeout
        while time.time() < end:
            raw = self.ws.recv()
            if raw is None:
                continue
            d = json.loads(raw)
            if d.get("id") == mid:
                if "error" in d:
                    raise RuntimeError(f"{method}: {d['error'].get('message')}")
                return d.get("result", {})
            if "method" in d:
                self.events.append(d)
        raise TimeoutError(f"{method}: нет ответа за {timeout} с")

    def pump(self, seconds: float = 0.3) -> None:
        end = time.time() + seconds
        while time.time() < end:
            raw = self.ws.recv()
            if raw is None:
                continue
            d = json.loads(raw)
            if "method" in d:
                self.events.append(d)


# ---------------------------------------------------------------- браузер

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Browser:
    """Одна вкладка Chrome; журнал консоли, исключений, сетевых запросов и загрузок."""

    def __init__(self, chrome: str, tmp: Path, download_dir: Path):
        self.port = free_port()
        self.download_dir = download_dir
        download_dir.mkdir(parents=True, exist_ok=True)
        args = [chrome, "--headless=new", "--no-proxy-server", "--disable-gpu", "--no-first-run",
                "--disable-extensions", "--disable-background-networking", "--disable-component-update",
                "--disable-sync", "--no-default-browser-check", "--hide-scrollbars", "--mute-audio",
                f"--remote-debugging-port={self.port}", f"--user-data-dir={tmp / 'profile'}", "about:blank"]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ver = None
        for _ in range(100):
            try:
                with OPENER.open(f"http://127.0.0.1:{self.port}/json/version", timeout=2) as r:
                    ver = json.load(r)
                break
            except Exception:
                if self.proc.poll() is not None:
                    raise RuntimeError("Chrome завершился при запуске")
                time.sleep(0.2)
        if not ver:
            raise RuntimeError("Chrome не открыл порт отладки")
        self.version = ver.get("Browser", "?")
        with OPENER.open(f"http://127.0.0.1:{self.port}/json/list", timeout=5) as r:
            page = next(t for t in json.load(r) if t.get("type") == "page")
        self.cdp = CDP(page["webSocketDebuggerUrl"])
        self.console_errors: list[str] = []
        self.external: list[str] = []
        self.requests = 0
        self.downloads: list[dict] = []
        self.size = (0, 0)
        for m in ("Page.enable", "Runtime.enable", "Network.enable", "Log.enable"):
            self.cdp.call(m)
        self.cdp.call("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(download_dir),
                                                        "eventsEnabled": True})

    # --- события
    def drain(self, seconds: float = 0.2) -> None:
        self.cdp.pump(seconds)
        ev, self.cdp.events = self.cdp.events, []
        for e in ev:
            m, p = e.get("method"), e.get("params", {})
            if m == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
                self.console_errors.append("console." + p["type"] + ": " + " ".join(
                    str(a.get("value", a.get("description", ""))) for a in p.get("args", []))[:SNIPPET])
            elif m == "Runtime.exceptionThrown":
                d = p.get("exceptionDetails", {})
                self.console_errors.append("исключение: " + str(d.get("exception", {}).get("description") or d.get("text"))[:SNIPPET])
            elif m == "Log.entryAdded" and p["entry"].get("level") == "error":
                self.console_errors.append("log: " + p["entry"].get("text", "")[:SNIPPET] + " " + p["entry"].get("url", "")[:80])
            elif m == "Network.requestWillBeSent":
                self.requests += 1
                u = urllib.parse.urlparse(p["request"]["url"])
                if u.scheme in ("http", "https", "ws", "wss", "ftp") and (u.hostname or "") not in LOCAL_HOSTS:
                    self.external.append(p["request"]["url"][:SNIPPET])
            elif m == "Network.loadingFailed" and not p.get("canceled"):
                self.console_errors.append("сеть: " + str(p.get("errorText")) + " " + str(p.get("blockedReason", "")))
            elif m in ("Browser.downloadWillBegin", "Page.downloadWillBegin"):
                self.downloads.append({"url": p.get("url"), "name": p.get("suggestedFilename"), "guid": p.get("guid"), "state": "begin"})
            elif m in ("Browser.downloadProgress", "Page.downloadProgress"):
                for d in self.downloads:
                    if d["guid"] == p.get("guid"):
                        d["state"] = p.get("state")

    # --- страница
    def js(self, expr: str):
        r = self.cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in r:
            raise RuntimeError("js: " + str(r["exceptionDetails"].get("exception", {}).get("description"))[:SNIPPET])
        return r["result"].get("value")

    def set_size(self, w: int, h: int) -> None:
        self.size = (w, h)
        self.cdp.call("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})

    def open(self, url: str) -> None:
        self.cdp.call("Page.navigate", {"url": url})
        self.settle()

    def settle(self, timeout: float = 20) -> None:
        end = time.time() + timeout
        time.sleep(0.15)
        while time.time() < end:
            self.drain(0.15)
            if self.js("document.readyState") == "complete":
                self.drain(0.25)
                return
        raise TimeoutError("страница не загрузилась")

    def text(self) -> str:
        return re.sub(r"[\s  ]+", " ", self.js("document.body ? document.body.innerText : ''") or "")

    def url(self) -> str:
        return self.js("location.href")

    def shot(self, path_base: Path) -> list[str]:
        out = []
        for w, h in SIZES:
            self.set_size(w, h)
            time.sleep(0.25)
            self.drain(0.1)
            r = self.cdp.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
            f = Path(f"{path_base}_{w}x{h}.png")
            f.write_bytes(base64.b64decode(r["data"]))
            out.append(f.name)
        self.set_size(*SIZES[0])
        return out

    # --- ввод
    def mouse_click(self, x: float, y: float) -> None:
        for t in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.cdp.call("Input.dispatchMouseEvent", {"type": t, "x": x, "y": y, "button": "left",
                                                         "buttons": 1 if t == "mousePressed" else 0, "clickCount": 1})

    def click_where(self, finder_js: str, what: str, wait: bool = True) -> str:
        """finder_js — выражение, возвращающее элемент. Прокручивает к нему, щёлкает мышью по центру."""
        info = self.js("""(() => { const el = (%s); if (!el) return null; el.scrollIntoView({block:'center', inline:'center'});
            const r = el.getBoundingClientRect(); return {x: r.left + r.width/2, y: r.top + r.height/2, w: r.width, h: r.height,
            href: el.getAttribute('href') || '', tag: el.tagName, text: (el.innerText||el.value||'').trim().slice(0,80)}; })()""" % finder_js)
        if not info or info["w"] < 1 or info["h"] < 1:
            raise LookupError(f"не найден или не виден: {what}")
        before = self.url()
        self.mouse_click(info["x"], info["y"])
        if wait:
            time.sleep(0.3)
            self.drain(0.3)
            try:
                self.settle()
            except TimeoutError:
                pass
        return info.get("href") or before

    def click_link(self, label: str, must: list[str] | None = None, what: str | None = None) -> str:
        m = json.dumps(must or [])
        return self.click_where(
            "Array.from(document.querySelectorAll('a')).find(a => (a.innerText||'').trim().startsWith(%s) && %s.every(s => decodeURIComponent(a.getAttribute('href')||'').includes(s)))"
            % (json.dumps(label), m), what or f"ссылка «{label}»")

    def type_into(self, finder_js: str, value: str, what: str) -> None:
        self.js("(() => { const el = (%s); el.focus(); el.select && el.select(); })()" % finder_js)
        self.cdp.call("Input.insertText", {"text": value})
        for t in ("keyDown", "keyUp"):
            self.cdp.call("Input.dispatchKeyEvent", {"type": t, "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13,
                                                      "text": "\r" if t == "keyDown" else ""})
        time.sleep(0.3)
        self.drain(0.3)
        self.settle()

    def close(self) -> None:
        try:
            self.cdp.call("Browser.close", timeout=5)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        self.cdp.ws.close()


# ---------------------------------------------------------------- сценарий

def get(base: str, target: str) -> bytes:
    with OPENER.open(base + target, timeout=60) as r:
        return r.read()


class Run:
    def __init__(self, shots: Path, br: Browser):
        self.steps: list[dict] = []
        self.shots = shots
        self.br = br
        self.pages: dict[str, str] = {}

    def step(self, sid: str, title: str, ok: bool, evidence: str, shot: bool = True, problems: list[str] | None = None) -> None:
        self.br.drain(0.2)
        errs_before = getattr(self, "_errs", 0)
        new_errs = self.br.console_errors[errs_before:]
        self._errs = len(self.br.console_errors)
        probs = list(problems or []) + [f"консоль: {e}" for e in new_errs]
        shots = self.br.shot(self.shots / sid) if shot else []
        self.pages[sid] = self.br.js("document.documentElement.outerHTML")
        status = "PASS" if ok and not probs else "FAIL"
        print(f"{status:5} {sid:20} {title}  {evidence[:120]}" + ("  !! " + "; ".join(probs)[:200] if probs else ""))
        self.steps.append({"id": sid, "title": title, "status": status, "evidence": evidence[:SNIPPET], "url": self.br.url()[:SNIPPET],
                           "screenshots": shots, "problems": probs})


def scenario(base: str, br: Browser, shots: Path, dl: Path) -> list[dict]:
    sys.path.insert(0, str(HERE))
    import e2e_scenario as es
    run = Run(shots, br)
    P = es.CHAIN_PAIR
    br.set_size(*SIZES[0])

    def attempt(sid, title, fn):
        try:
            fn()
        except Exception as e:  # шаг упал: записываем и идём дальше, если возможно
            run.step(sid, title, False, "", shot=False, problems=[f"{type(e).__name__}: {e}"[:SNIPPET]])
            return False
        return True

    # 1. каталог
    def s1():
        br.open(base + "/?screen=workbench&lang=ru&w.fn=catalog")
        t = br.text()
        n = br.js("new Set(Array.from(document.documentElement.outerHTML.matchAll(/wbcat:series\\.items\\.(\\d+)\\./g)).map(m=>m[1])).size")
        run.step("b1_catalog", "Каталог: ряды реальных данных", n == 42 and "Мука пшеничная первого сорта" in t, f"рядов {n}")
    attempt("b1_catalog", "Каталог", s1)

    # 2. обзор
    def s2():
        br.click_link("Обзор всех пар")
        rows = br.js("new Set(Array.from(document.documentElement.outerHTML.matchAll(/wbovr:rows\\.(\\d+)\\./g)).map(m=>m[1])).size")
        run.step("b2_overview", "Щелчок: обзор всех пар", "w.fn=overview" in br.url() and rows == 17, f"строк {rows}; {br.url()[-60:]}")
    attempt("b2_overview", "Обзор", s2)

    # 3. «Подробно»
    def s3():
        br.click_link("Подробно", [f"w.in={P['in']}", f"w.out={P['out']}"])
        m = re.search(r"status\s+(signal|no_signal|refused)", br.text())
        run.step("b3_screen", "Щелчок: «Подробно» — скрининг пары", "w.fn=screen" in br.url() and bool(m), f"скрининг: {m.group(1) if m else 'нет статуса'}")
        br.click_where("Array.from(document.querySelectorAll('a.go')).find(a => a.dataset.go === 'case-add')", "Добавить в дело (F3)")
        t = br.text()
        run.step("b3b_case_add", "Щелчок: «Добавить в дело» со страницы скрининга", "w.fn=case" in br.url(), br.url()[-70:])
        br.js("history.back()"); br.settle()
        br.js("history.back()") if "w.fn=screen" in br.url() else None
        br.settle()
    attempt("b3_screen", "Подробно", s3)

    # 4. «Исследовать эту пару»
    def s4():
        if "w.fn=overview" not in br.url():
            br.click_link("Обзор всех пар")
        br.click_link("Исследовать эту пару", [f"w.pair={P['pair']}"])
        t = br.text()
        m = re.search(r"(ОТКАЗ|ПОДТВЕРЖД\w*|ОПРОВЕРГ\w*|ВЕРДИКТ)", t)
        run.step("b4_inv", "Щелчок: «Исследовать эту пару»", "w.fn=inv" in br.url() and f"w.pair={P['pair']}" in br.url() and bool(m),
                 f"{m.group(1) if m else 'нет вердикта'}; {br.url()[-70:]}")
    attempt("b4_inv", "Исследовать", s4)

    # 5. ввод чисел
    def s5():
        for p in ("w.volume", "w.margin"):
            br.click_where("document.querySelector('button[data-param=\"%s\"]')" % p, p)
        for p, v in (("w.volume0", "1200"), ("w.volume1", "1100"), ("w.margin0", "0.2"), ("w.margin1", "0.3")):
            br.type_into("document.querySelector('input[data-param=\"%s\"]')" % p, v, p)
        u, t = br.url(), br.text()
        ok = all(f"{k}={v}" in u for k, v in (("w.volume0", "1200"), ("w.volume1", "1100"), ("w.margin0", "0.2"), ("w.margin1", "0.3")))
        ok = ok and "1200" in t and "1100" in t
        run.step("b5_numbers", "Ввод чисел volume и margin (клавиатура)", ok, "числа в адресе и на странице: " + ("да" if ok else "нет"))
        br.click_where("Array.from(document.querySelectorAll('a.go')).find(a => a.dataset.go === 'case-add')", "Добавить в дело (F4)")
        run.step("b5b_case_add", "Щелчок: «Добавить в дело» со страницы F4", "w.fn=case" in br.url(), br.url()[-70:])
        br.js("history.back()"); br.settle()
    attempt("b5_numbers", "Числа", s5)

    # 6. утверждение текстом
    def s6():
        br.click_link("Проверить утверждение по этой паре")
        text = "Цена на хлеб выросла на 5% с 2024-03 по 2025-03"
        br.type_into("document.querySelector('input[data-param=\"w.c.text\"]')", text, "текст утверждения")
        t = br.text()
        m = re.search(r"status\s+(\w+)", t)
        run.step("b6_claim", "Щелчок «Проверить утверждение по этой паре» и ввод текста", "w.fn=claim" in br.url() and bool(m),
                 f"статус F5: {m.group(1) if m else 'нет'}; {'текст в адресе' if 'w.c.text=' in br.url() else 'текста в адресе нет'}")
        br.click_where("Array.from(document.querySelectorAll('a.go')).find(a => a.dataset.go === 'case-add')", "Добавить в дело (F5)")
        run.step("b6b_case_add", "Щелчок: «Добавить в дело» со страницы F5", "w.fn=case" in br.url(), br.url()[-70:])
    attempt("b6_claim", "Утверждение", s6)

    # 7. страница дела
    def s7():
        t = br.text()
        links = br.js("Array.from(document.querySelectorAll('a')).map(a=>a.getAttribute('href')).filter(h=>/^\\/case\\.(html|json)$/.test(h||''))")
        run.step("b7_case", "Страница дела", "w.fn=case" in br.url() and sorted(links) == ["/case.html", "/case.json"],
                 f"ссылки выгрузки: {links}; шагов в тексте: {len(re.findall(r'sha256', t))}")
    attempt("b7_case", "Дело", s7)

    # 8. выгрузка дела браузером
    def s8():
        problems = []
        evid = []
        for name, mime in (("case.html", "text/html"), ("case.json", "application/json")):
            href = "/" + name
            # настоящий щелчок по ссылке страницы дела: браузер открывает выгрузку
            case_url = br.url()
            br.click_where("document.querySelector('a[href=\"%s\"]')" % href, "ссылка " + href)
            shown = br.url().endswith(href)
            # настоящая загрузка файла: ссылка с download, щелчок мышью
            before = {f.name for f in dl.iterdir()}
            br.js("(() => { const a = document.createElement('a'); a.href = %s; a.setAttribute('download', %s); a.id = '__dl'; a.textContent = 'скачать'; "
                  "a.style.cssText = 'position:fixed;left:10px;top:10px;z-index:99999;background:#ff0;padding:8px'; document.body.appendChild(a); })()"
                  % (json.dumps(href), json.dumps(name)))
            br.click_where("document.getElementById('__dl')", "скачивание " + name, wait=False)
            f = dl / name
            end = time.time() + 20
            while time.time() < end and not (f.exists() and not list(dl.glob("*.crdownload"))):
                br.drain(0.2)
            downloaded = f.read_bytes() if f.exists() else b""
            expected = get(base, href)
            same_dl = downloaded == expected
            evid.append(f"{name}: {len(expected)} байт; скачан==GET {'да' if same_dl else 'НЕТ'}")
            if not shown:
                problems.append(f"щелчок по {href} не открыл выгрузку")
            if not same_dl:
                problems.append(f"{name}: скачанный файл не совпадает с GET ({len(downloaded)} против {len(expected)} байт)")
            if name == "case.json":
                run.bundle = json.loads(downloaded.decode("utf-8")) if downloaded else None
            else:
                htm = downloaded.decode("utf-8", "replace")
                ext = re.findall(r'(?:src|href)\s*=\s*"(https?:)?//[^"]+"', htm)
                if ext:
                    problems.append("в /case.html есть внешние ресурсы")
            run.step("b8_" + name.replace(".", "_"), "Выгрузка через браузер: " + name, not problems, "; ".join(evid[-1:]), problems=list(problems))
            problems.clear()
            br.open(base + "/?screen=workbench&lang=ru&w.fn=case") if name == "case.html" else None
    attempt("b8_download", "Выгрузка", s8)

    # 9. хеши шагов дела против страниц
    def s9():
        bundle = getattr(run, "bundle", None)
        if not bundle:
            raise RuntimeError("нет /case.json")
        expected = []
        for sid, fn in (("b3_screen", es.CASE_FNS[0]), ("b5_numbers", es.CASE_FNS[1]), ("b6_claim", es.CASE_FNS[2])):
            expected.append((sid, fn, run.pages.get(sid, "")))
        ok, ev, probs = es.verify_bundle(bundle, expected)
        run.step("b9_hashes", "Хеши шагов дела = хеши на страницах шагов", ok, ev, shot=False, problems=probs if not ok else [])
    attempt("b9_hashes", "Хеши", s9)
    # 10. смысловые проверки (T-INT-9): ожидания заданы в e2e_scenario до обращения к серверу
    inv_url = base + f"/?screen=workbench&lang=ru&w.fn=inv&w.pair={P['pair']}&w.len=12&w.end={P['end']}"

    def f5_case(sid, text, want):
        def go():
            br.open(inv_url)
            br.click_link("Проверить утверждение по этой паре")
            br.type_into("document.querySelector('input[data-param=\"w.c.text\"]')", text, "текст")
            t = br.text()
            if want is None:
                has = es.SEM_MARK in t.lower()
                run.step(sid, f"F5 со страницы пары в браузере, текст без периодов «{text}»", not has,
                         "пометки «исправлено специалистом» нет" if not has else "на странице есть пометка «исправлено специалистом»",
                         problems=[] if not has else [])
            else:
                ok, ev = es.judge_f5(t, want)
                run.step(sid, f"F5 со страницы пары в браузере: «{text}»", ok, ev)
        attempt(sid, "F5 смысл", go)

    for sid, text, want in es.SEM_F5:
        f5_case(sid.replace("sem_", "b10_"), text, want)
    f5_case("b10_f5_noperiod", es.SEM_F5_NO_PERIODS[1], None)

    def entered_case():
        bundle = getattr(run, "bundle", None)
        if not bundle:
            raise RuntimeError("нет /case.json")
        ok, ev = es.judge_entered(bundle, es.SEM_ENTERED)
        run.step("b10_entered_in_case", "Введённые числа F4 в скачанном /case.json те же", ok, ev, shot=False)
    attempt("b10_entered_in_case", "Числа в деле", entered_case)
    return run.steps


def inner(a) -> int:
    repo = Path(a.repo).resolve()
    sys.path.insert(0, str(HERE))
    import clean_run as cr
    import e2e_scenario as es
    isolation = "нет"
    if a.isolated:
        cr.loopback_up()
        try:
            socket.create_connection(("93.184.216.34", 80), timeout=3).close()
            isolation = "ОШИБКА: внешний адрес достижим"
        except OSError:
            isolation = "unshare -rn: внешний адрес недостижим"
    head, branch = es.read_head(repo)
    out = Path(a.out or (HERE.parent / "evidence/mvp/integration"))
    shots = out / f"browser_{head}"
    shutil.rmtree(shots, ignore_errors=True)
    shots.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="mc_browser_"))
    port = free_port()
    flags = ["--quiet", "--journal", str(tmp / "runs.jsonl")]
    log = open(tmp / "server.log", "w")
    srv = subprocess.Popen([sys.executable, "-m", "mc_demo.serve", "--port", str(port), *flags], cwd=repo, stdout=log, stderr=log)
    base = f"http://127.0.0.1:{port}"
    br = None
    steps: list[dict] = []
    try:
        for _ in range(180):
            try:
                OPENER.open(base + "/health", timeout=2).read()
                break
            except Exception:
                if srv.poll() is not None:
                    raise RuntimeError("сервер завершился: " + (tmp / "server.log").read_text()[-300:])
                time.sleep(0.5)
        br = Browser(a.chrome, tmp, tmp / "downloads")
        steps = scenario(base, br, shots, tmp / "downloads")
        br.drain(0.5)
    except Exception as e:
        steps.append({"id": "setup", "title": "запуск", "status": "FAIL", "evidence": "", "problems": [f"{type(e).__name__}: {e}"[:SNIPPET]]})
    finally:
        if br:
            ext, errs, nreq, ver = list(br.external), list(br.console_errors), br.requests, br.version
            br.close()
        else:
            ext, errs, nreq, ver = [], [], 0, "?"
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except Exception:
            srv.kill()
    checks = [
        {"id": "console_errors", "title": "Ошибок консоли", "status": "PASS" if not errs else "FAIL", "evidence": f"{len(errs)}", "problems": errs[:10]},
        {"id": "external_requests", "title": "Запросов наружу", "status": "PASS" if not ext else "FAIL", "evidence": f"{len(ext)} из {nreq} запросов; {isolation}", "problems": ext[:10]},
    ]
    if a.isolated and not isolation.startswith("unshare"):
        checks.append({"id": "isolation", "title": "Сеть отключена", "status": "FAIL", "evidence": isolation, "problems": []})
    allsteps = steps + checks
    counts = {k: sum(1 for s in allsteps if s["status"] == k) for k in ("PASS", "FAIL")}
    report = {"head": head, "branch": branch, "browser": ver, "isolation": isolation, "viewports": [f"{w}x{h}" for w, h in SIZES],
              "counts": counts, "steps": allsteps}
    rp = out / f"browser_{head}.json"
    rp.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"{repo.name}@{head}: {counts}; {rp.name}; снимков: {len(list(shots.glob('*.png')))}")
    return 0 if counts["FAIL"] == 0 else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--out")
    ap.add_argument("--chrome", default="/usr/bin/google-chrome")
    ap.add_argument("--isolated", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.isolated:
        return inner(a)
    cmd = [sys.executable, str(Path(__file__).resolve()), a.repo, "--isolated", "--chrome", a.chrome] + (["--out", a.out] if a.out else [])
    for prefix in (["unshare", "-n"], ["unshare", "-rn"]):
        probe = subprocess.run(prefix + ["true"], capture_output=True)
        if probe.returncode == 0:
            return subprocess.call(prefix + cmd)
    print("unshare недоступен: только счётчик запросов наружу через CDP", file=sys.stderr)
    a.isolated = False
    return inner(a)


if __name__ == "__main__":
    sys.exit(main())
