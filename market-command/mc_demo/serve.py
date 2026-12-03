"""Локальный сервер рабочего места. Только стандартная библиотека, только 127.0.0.1.

    python -m mc_demo.serve --port 8765

Отдаёт одну страницу (/), фрагменты экранов (/view/<экран>), блоки «откуда» записей индекса (/origin) и файлы шрифтов
страницы (/static/fonts/<имя>.woff2, только из списка файлов пакета). От браузера принимает только GET с параметрами
из белого списка (mc_demo.views.parse): выбор значения из объявленного набора. Путей к файлам, команд и JSON
сервер не принимает; тело запроса не читает. Каталоги данных задаёт оператор в командной строке.
"""
from __future__ import annotations

import argparse
import html
import io
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from .cases import CaseError, Rejected
from .i18n import LANGS, tr
from .page import page
from .views import SCREENS, State, origin_view, render

HOST = "127.0.0.1"      # адрес не настраивается: сервер не слушает внешние интерфейсы
MAX_TARGET = 4000       # длина строки запроса (текст утверждения до 500 знаков в кодировке адреса — до 3000)
MAX_PARAMS = 24
# parameters longer than 200 characters; the 500-character limit of the text is checked by the form whitelist (400)
LONG_PARAMS = {"w.c.text": 2000, "w.am.text": 600, "w.s.text": 2000}
FONT_DIR = Path(__file__).resolve().parent / "static" / "fonts"
JOURNAL = Path(__file__).resolve().parents[1] / "demo" / "journal" / "runs.jsonl"   # локальный файл, в git не попадает
FONT_PATH = re.compile(r"/static/fonts/([a-z0-9-]+\.woff2)")
FONTS = frozenset(p.name for p in FONT_DIR.glob("*.woff2") if FONT_PATH.fullmatch("/static/fonts/" + p.name))


def font_file(target: str) -> bytes | None:
    """Файл шрифта для адреса /static/fonts/<имя>.woff2 без параметров.

    Отдаются только файлы из списка, составленного при запуске по каталогу mc_demo/static/fonts: имя — строчные
    латинские буквы, цифры и дефис. Подкаталогов, «..», кодированных знаков и других расширений нет — на всё
    остальное сервер отвечает как на неизвестный адрес."""
    if len(target) > MAX_TARGET:
        return None
    m = FONT_PATH.fullmatch(target)
    if m is None or m.group(1) not in FONTS:
        return None
    return (FONT_DIR / m.group(1)).read_bytes()


# отчёт дела самодостаточен: свой CSS внутри страницы, ничего не загружается
CASE_POLICY = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def parse_query(raw: str) -> dict[str, str]:
    """Параметры запроса: без повторов, пустых имён и лишней длины. Значения проверяет белый список."""
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=bool(raw), encoding="utf-8", errors="strict",
                          max_num_fields=MAX_PARAMS)
    except (ValueError, UnicodeError) as exc:
        raise Rejected("строка запроса не разбирается") from exc
    out: dict[str, str] = {}
    for k, v in pairs:
        if not k or k in out or len(k) > 64 or len(v) > LONG_PARAMS.get(k, 200):
            raise Rejected("параметр запроса повторяется или слишком длинный")
        out[k] = v
    return out


def respond(state: State, target: str) -> tuple[int, str, str, str | None]:
    """Ответ на GET: (код, тип содержимого, тело, политика содержимого). Сеть не нужна: удобно для проверок."""
    if len(target) > MAX_TARGET:
        return 414, "text/plain", "запрос слишком длинный", None
    parts = urlsplit(target)
    lang = LANGS[0]
    try:
        query = parse_query(parts.query)
        if query.get("lang") in LANGS:
            lang = query["lang"]
        if parts.path == "/":
            body, policy = page(state, query)
            return 200, "text/html", body, policy
        if parts.path == "/health":
            if query:
                raise Rejected("у этого адреса нет параметров")
            return 200, "text/plain", "ok", None
        if parts.path == "/origin":   # блок «откуда» по запросу: источник и запись — только из белого списка
            if set(query) - {"set", "id", "lang"} or query.get("lang", lang) not in LANGS:
                raise Rejected("у этого адреса только параметры set, id и lang")
            return 200, "text/html", origin_view(state, lang, query.get("set", ""), query.get("id", "")), None
        if parts.path in ("/case.html", "/case.json"):   # F7: выгрузка дела только из журнала этого сервера
            if query:
                raise Rejected("у выгрузки дела нет параметров")
            from .workbench import case_export
            code, kind, body = case_export(state, parts.path.rsplit(".", 1)[1])
            return code, kind, body, CASE_POLICY if kind == "text/html" else None
        if parts.path.startswith("/view/") and parts.path[6:] in SCREENS:
            return 200, "text/html", render(state, parts.path[6:], query), None
    except Rejected:
        return 400, "text/html", f'<p class="origin-note warn">{html.escape(tr(lang)("rejected"))}</p>', None
    return 404, "text/html", f'<p class="origin-note warn">{html.escape(tr(lang)("not_found"))}</p>', None


class Handler(BaseHTTPRequestHandler):
    server_version = "mc_demo"
    sys_version = ""
    state: State
    quiet = False

    def _send(self, code: int, kind: str, body: str | bytes, policy: str | None = None, head_only: bool = False,
              cache: str = "no-store") -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", f"{kind}; charset=utf-8" if isinstance(body, str) else kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", policy or "default-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    def _host_ok(self) -> bool:
        """Запрос адресован самому серверу: защита от подмены имени узла страницей из сети."""
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"{HOST}:{port}", f"localhost:{port}")

    def do_GET(self) -> None:  # noqa: N802 - имя задаёт http.server
        if not self._host_ok():
            self._send(400, "text/plain", "неверный заголовок Host")
            return
        font = font_file(self.path)
        if font is not None:   # шрифт страницы: неизменяемый файл пакета, браузер может держать его в кеше
            self._send(200, "font/woff2", font, cache="max-age=86400")
            return
        try:
            code, kind, body, policy = respond(self.state, self.path)
        except Exception as exc:  # сбой экрана не должен ронять сервер; подробности — в журнале оператора
            print(f"mc_demo: сбой при обработке {self.path!r}: {type(exc).__name__}: {exc}", file=sys.stderr)
            code, kind, body, policy = 500, "text/plain", "внутренний сбой; подробности в журнале сервера", None
        self._send(code, kind, body, policy)

    def _refuse(self) -> None:
        self.send_response(405)
        self.send_header("Allow", "GET")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _refuse  # noqa: N815

    def log_message(self, fmt: str, *args) -> None:
        if not self.quiet:
            sys.stderr.write("mc_demo: " + fmt % args + "\n")


def make_server(state: State, port: int, quiet: bool = False) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"state": state, "quiet": quiet})
    server = ThreadingHTTPServer((HOST, port), handler)
    server.daemon_threads = True
    return server


def main(argv: list[str] | None = None) -> int:
    # Russian status lines must print when stdout is a pipe with a legacy code page (Windows cp1252)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="python -m mc_demo.serve", description="Рабочее место аналитика MARKET COMMAND")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", type=Path, default=None, help="каталог данных мониторинга (по умолчанию demo/sample)")
    ap.add_argument("--cases", type=Path, default=None, help="каталог случаев (по умолчанию demo/cases)")
    ap.add_argument("--signals", type=Path, default=None,
                    help="файл сигналов переноса издержек (mc_screen.signal/0.1); по умолчанию handoffs/w9/*.json, "
                         "а если их нет — пример формата")
    ap.add_argument("--claims", type=Path, action="append", default=[],
                    help="передача с реальными утверждениями PROOF ENGINE; можно указать несколько раз")
    ap.add_argument("--quiet", action="store_true", help="не печатать строку на каждый запрос")
    ap.add_argument("--journal", type=Path, default=JOURNAL,
                    help="журнал запусков функций рабочего места, JSON Lines (по умолчанию demo/journal/runs.jsonl)")
    ap.add_argument("--no-journal", action="store_true", help="не вести журнал запусков")
    ap.add_argument("--ai-docs", type=Path, default=None,
                    help="папка входящих документов для проверки (txt, pdf с текстовым слоем); по умолчанию "
                         "демонстрационные документы data/ai_demo_docs")
    ap.add_argument("--ai-live", action="store_true",
                    help="разрешить режим live: извлечение полей вызовом claude -p на этой машине")
    args = ap.parse_args(argv)
    try:
        state = State(args.data, args.cases, signals_path=args.signals, claims_paths=tuple(args.claims),
                      journal_path=None if args.no_journal else args.journal, ai_docs=args.ai_docs,
                      ai_live=args.ai_live)
    except (CaseError, OSError, ValueError) as exc:
        print(f"mc_demo: запуск невозможен: {exc}", file=sys.stderr)
        return 2
    sc = state.selfcheck   # F9: самопроверка при старте — замороженное ядро, данные, версии, модули
    print(f"mc_demo: самопроверка {sc['result']}: заморозка — {sc['freeze']['reason']}; данные "
          f"{sum(d['result'] == 'PASS' for d in sc['data'])}/{len(sc['data'])}; модули функций готовы "
          f"{sc['modules_ready']}/{sc['modules_total']}; ядро {sc['versions']['core_tag']}, mc_mvp {sc['versions']['mvp']}",
          file=sys.stderr if sc["result"] != "PASS" else sys.stdout, flush=True)
    if sc["result"] != "PASS":
        print(f"mc_demo: ВНИМАНИЕ: самопроверка не пройдена ({', '.join(sc['failed'])}); экран «Рабочее место» "
              "показывает предупреждение", file=sys.stderr)
    from .workbench import journal_start
    journal_start(state)   # F9: запись о запуске (версии, итог самопроверки) — до первого запроса
    if state.journal is not None:
        print(f"mc_demo: журнал запусков: {state.journal.path}", flush=True)
    print(f"mc_demo: папка входящих документов: {state.ai_inbox.directory}; режим live "
          f"{'разрешён' if state.ai_live else 'выключен'}", flush=True)
    if state.monitor is None:
        print(f"mc_demo: данные мониторинга не прочитаны: {state.monitor_error}", file=sys.stderr)
    for f in state.signals:
        if f.error or not f.hash_ok:
            print(f"mc_demo: файл сигналов {f.rel}: {f.error or 'content_hash не сошёлся'}", file=sys.stderr)
    if not state.static.ok:
        print(f"mc_demo: пакет из передач потоков не прошёл проверки: {state.static.error or 'см. экран'}", file=sys.stderr)
    try:
        server = make_server(state, args.port, args.quiet)
    except OSError as exc:
        print(f"mc_demo: порт {args.port} занят или недоступен: {exc}", file=sys.stderr)
        return 2
    print(f"mc_demo: откройте в браузере  http://{HOST}:{server.server_address[1]}/   (остановка: Ctrl+C)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
