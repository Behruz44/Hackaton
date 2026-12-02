"""Проверка страницы в настоящем браузере без графической оболочки: живой пересчёт и блок «откуда».

Браузер управляется по протоколу отладки через петлевой интерфейс; клиент протокола написан на стандартной
библиотеке (сокет и разбор кадров), сторонних пакетов нет. Сценарий повторяет действия зрителя: меняет выбор
в списке, ждёт новый фрагмент, нажимает на число и переключает тему. Модуль вызывается из mc_demo.offline.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

HOST = "127.0.0.1"

HELPERS = """
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  async function settled() {
    for (var i = 0; i < 200 && document.getElementById('view').getAttribute('aria-busy'); i++) { await wait(50); }
    await wait(100);
  }
  async function until(test) { for (var i = 0; i < 200 && !test(); i++) { await wait(50); } return test(); }
  function status() { return document.querySelector('.hero .status').textContent; }
  function external() {
    return performance.getEntriesByType('resource').map(function (e) { return e.name; })
      .filter(function (n) { return n.indexOf(location.origin + '/') !== 0; });
  }
  async function fonts() {
    await document.fonts.ready;
    var out = [];
    document.fonts.forEach(function (f) {
      if (f.status === 'loaded') { out.push(f.family.replace(/"/g, '') + ' ' + f.weight + ' ' + f.style); }
    });
    return out.sort();
  }
"""

# Synthetic case: change a list value, origin block, technical-IDs toggle (the design has no theme button), reset.
ACTIONS = """
(async function () {""" + HELPERS + """
  async function choose() {
    var sel = document.querySelector('select[data-param="%(param)s"]');
    var options = Array.prototype.slice.call(sel.options);
    sel.selectedIndex = options.findIndex(function (o) { return o.getAttribute('data-v') === '%(value)s'; });
    sel.dispatchEvent(new Event('change', {bubbles: true}));
    await settled();
  }
  var out = {};
  out.status_before = status();
  await choose();
  out.status_after = status();
  out.check_line = document.querySelector('.hero .check strong').textContent;
  out.address = location.search;
  out.origin_hidden_before_click = document.getElementById('origin').classList.contains('empty');
  document.querySelector('#view .num').click();
  out.origin_hidden_after_click = document.getElementById('origin').classList.contains('empty');
  out.origin_text_length = document.getElementById('origin-body').textContent.length;
  var before = document.body.classList.contains('ids');
  document.getElementById('ids').click();
  out.ids_changed = document.body.classList.contains('ids') !== before;
  document.getElementById('ids').click();
  document.querySelector('[data-reset]').click();
  await settled();
  out.status_after_reset = status();
  await choose();
  document.querySelector('#view .num').click();
  out.fonts_loaded = await fonts();
  out.external_requests = external();
  out.dom = document.documentElement.outerHTML;
  return JSON.stringify(out);
})()
"""

# Реальный случай: выбор пары и месяца окна кнопками.
REAL_ACTIONS = """
(async function () {""" + HELPERS + """
  var out = {};
  out.case_before = location.search;
  out.pair_before = document.querySelector('[data-param="pair"].on').getAttribute('data-v');
  out.month_before = document.querySelector('[data-param="t1"].on').getAttribute('data-v');
  document.querySelector('[data-param="pair"][data-v="%(pair)s"]').click();
  await settled();
  out.pair_after = document.querySelector('[data-param="pair"].on').getAttribute('data-v');
  document.querySelector('[data-param="t1"][data-v="%(month)s"]').click();
  await settled();
  out.month_after = document.querySelector('[data-param="t1"].on').getAttribute('data-v');
  out.status_after = document.querySelector('.reallimits p.big').textContent;
  out.check_line = document.querySelector('.reallimits .check strong').textContent;
  out.address = location.search;
  out.notes_shown = !!document.querySelector('.realnotes .badge.real');
  out.external_requests = external();
  out.dom = document.documentElement.outerHTML;
  return JSON.stringify(out);
})()
"""

# Мониторинг: блок «откуда» записи индекса приходит по запросу; из него открывается вход расчёта.
MONITOR_ACTIONS = """
(async function () {""" + HELPERS + """
  var out = {}, body = document.getElementById('origin-body');
  var cell = document.querySelector('#view table .num[data-lazy]');
  out.index_source = cell.getAttribute('data-src');
  cell.click();
  out.calc_origin_loaded = await until(function () { return !!body.querySelector('dl'); });
  out.calc_origin_inputs = body.querySelectorAll('li').length;
  var input = body.querySelector('li .num[data-lazy]');
  out.input_source = input ? input.getAttribute('data-src') : null;
  if (input) {
    var before = body.innerHTML;
    input.click();
    out.input_origin_loaded = await until(function () { return body.innerHTML !== before && !!body.querySelector('dl'); });
  }
  out.origin_dom = '<div>' + body.innerHTML + '</div>';
  out.external_requests = external();
  out.dom = document.documentElement.outerHTML;
  return JSON.stringify(out);
})()
"""


class Socket:
    """Минимальный клиент WebSocket: текстовые кадры, без расширений."""

    def __init__(self, port: int, path: str):
        self.s = socket.create_connection((HOST, port), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        self.s.sendall((f"GET {path} HTTP/1.1\r\nHost: {HOST}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode("ascii"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.s.recv(1)
            if not chunk:
                raise OSError("браузер закрыл соединение отладки")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise OSError("браузер не принял соединение отладки")

    def _read(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self.s.recv(n - len(data))
            if not chunk:
                raise OSError("соединение отладки оборвано")
            data += chunk
        return data

    def send(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        n = len(payload)
        if n < 126:
            head = struct.pack("!BB", 0x81, 0x80 | n)
        elif n < 65536:
            head = struct.pack("!BBH", 0x81, 0x80 | 126, n)
        else:
            head = struct.pack("!BBQ", 0x81, 0x80 | 127, n)
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def receive(self) -> str:
        message = b""
        while True:
            first, second = self._read(2)
            n = second & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            data = self._read(n)
            opcode = first & 0x0F
            if opcode == 0x8:
                raise OSError("браузер закрыл соединение отладки")
            if opcode in (0x0, 0x1):
                message += data
                if first & 0x80:
                    return message.decode("utf-8")

    def call(self, ident: int, method: str, params: dict) -> dict:
        self.send(json.dumps({"id": ident, "method": method, "params": params}))
        while True:
            answer = json.loads(self.receive())
            if answer.get("id") == ident:
                return answer

    def close(self) -> None:
        self.s.close()


def interact(binary: str, profile: str, url: str, script: str, ready: str = ".hero .status",
             shot: Path | None = None, size: tuple[int, int] = (1280, 800)) -> dict:
    """Открывает страницу, ждёт элемент ready и выполняет сценарий действий. Возвращает наблюдения сценария."""
    proc = subprocess.Popen(
        [binary, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
         "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--disable-sync",
         "--disable-default-apps", "--no-proxy-server", "--remote-debugging-port=0", f"--user-data-dir={profile}",
         f"--window-size={size[0]},{size[1]}", url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = Path(profile) / "DevToolsActivePort"
        deadline = time.monotonic() + 30
        while not port_file.is_file() or not port_file.read_text(encoding="ascii").strip():
            if time.monotonic() > deadline:
                raise OSError("браузер не открыл порт отладки")
            time.sleep(0.1)
        port = int(port_file.read_text(encoding="ascii").split()[0])
        opener = build_opener(ProxyHandler({}))
        target = None
        while target is None:
            with opener.open(f"http://{HOST}:{port}/json/list", timeout=10) as resp:
                pages = [x for x in json.loads(resp.read().decode("utf-8")) if x.get("type") == "page"]
            target = next((x for x in pages if x.get("url", "").startswith(url.split("?")[0])), None)
            if target is None:
                if time.monotonic() > deadline:
                    raise OSError("страница в браузере не открылась")
                time.sleep(0.1)
        ws = Socket(port, "/" + target["webSocketDebuggerUrl"].split("/", 3)[3])
        try:
            loaded = f"document.readyState === 'complete' && !!document.querySelector({json.dumps(ready)})"
            while not ws.call(1, "Runtime.evaluate", {"expression": loaded, "returnByValue": True}) \
                    .get("result", {}).get("result", {}).get("value"):
                if time.monotonic() > deadline:
                    raise OSError("страница не загрузилась")
                time.sleep(0.1)
            answer = ws.call(2, "Runtime.evaluate", {"expression": script, "awaitPromise": True,
                                                     "returnByValue": True})
            result = answer.get("result", {})
            if "exceptionDetails" in result or "value" not in result.get("result", {}):
                raise OSError("сценарий действий в браузере завершился ошибкой: "
                              + json.dumps(result.get("exceptionDetails", result), ensure_ascii=False)[:300])
            out = json.loads(result["result"]["value"])
            if shot is not None:
                # снимок — конечное состояние: дождаться конца появления панелей и прорисовки линий графика
                settle = ("Promise.all(document.getAnimations().map("
                          "function (a) { return a.finished.catch(function () {}); }))")
                ws.call(4, "Runtime.evaluate", {"expression": settle, "awaitPromise": True, "returnByValue": True})
                png = ws.call(3, "Page.captureScreenshot", {"format": "png"}).get("result", {}).get("data")
                if png:
                    shot.parent.mkdir(parents=True, exist_ok=True)
                    shot.write_bytes(base64.b64decode(png))
            return out
        finally:
            ws.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
