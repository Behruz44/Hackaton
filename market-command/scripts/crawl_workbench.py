"""Обход рабочего места по всем допустимым сочетаниям: устойчивость сервера перед показом.

    python scripts/crawl_workbench.py <репозиторий> [--out-dir evidence/mvp/integration] [--min-requests 2000] [--port N]

Поднимает `python -m mc_demo.serve --quiet --no-journal` из репозитория на свободном порту и запрашивает /view/workbench:
  F4 (w.fn=inv): все пары × все длины окна × все концы окон из списка страницы (select w.end), плюс по пары три случая
     с отметками данных (издержки, объём, маржа — числа, только отметки, одно число из двух);
  F3 (w.fn=screen): все пары каталога (w.in, w.out) × несколько окон (w.from, w.to из списка месяцев страницы);
  остальные w.fn (catalog, claim, det, econ, status): страница по умолчанию и каждое значение каждого параметра,
     найденное на странице, по одному изменению за раз (включая примеры форм F5 и F6 и все пары F8);
  язык uz для каждой функции.
Допустимыми считаются только значения, которые страница сама предлагает: ответ 400 на такое значение — находка.
В evidence пишутся: число запросов, коды, исключения из журнала сервера с адресом, медиана и p95 времени, 10 самых
медленных адресов; каждый 500 — отдельной записью. Сервер останавливается в конце. Запросы последовательные
(время ответа не искажается параллельной нагрузкой). Сети наружу нет: только 127.0.0.1.
"""
from __future__ import annotations

import argparse
import json
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OWN_REPO = HERE.parent
BASE_PATH = "/view/workbench"
BUTTON = re.compile(r'data-param="([^"]+)"\s+data-v="([^"]*)"')
SELECT = re.compile(r'<select data-param="([^"]+)">(.*?)</select>', re.S)
OPTION = re.compile(r'data-v="([^"]*)"')
LOG_FAIL = re.compile(r"сбой при обработке '([^']*)'")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


T_START = time.monotonic()


class Crawler:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}"
        self.records: list[dict] = []
        self.seen: set[str] = set()
        self.phase = ""

    def get(self, path: str, **params) -> tuple[int, str]:
        url = path + ("?" + urllib.parse.urlencode(params, safe="") if params else "")
        t = time.monotonic()
        try:
            with urllib.request.urlopen(self.base + url, timeout=120) as r:
                code, body = r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            code, body = e.code, e.read().decode("utf-8", "replace")
        except Exception as e:   # соединение сброшено, таймаут: тоже находка, а не падение обхода
            code, body = 0, f"{type(e).__name__}: {e}"
        sec = round(time.monotonic() - t, 4)
        if len(self.records) % 100 == 0:
            print(f"crawl: {len(self.records)} запросов, фаза {self.phase}, {time.monotonic() - T_START:.0f} с", file=sys.stderr, flush=True)
        self.records.append({"url": url, "code": code, "seconds": sec, "bytes": len(body.encode()), "phase": self.phase})
        return code, body

    def once(self, path: str, **params) -> tuple[int, str] | None:
        key = path + "?" + urllib.parse.urlencode(sorted(params.items()))
        if key in self.seen:
            return None
        self.seen.add(key)
        return self.get(path, **params)


def options_of(html: str) -> dict[str, list[str]]:
    """Все параметры страницы и их значения: кнопки выбора и списки месяцев."""
    out: dict[str, list[str]] = {}
    for body in (m.group(2) for m in SELECT.finditer(html)):
        pass
    for m in SELECT.finditer(html):
        out.setdefault(m.group(1), [])
        for v in OPTION.findall(m.group(2)):
            if v not in out[m.group(1)]:
                out[m.group(1)].append(v)
    plain = SELECT.sub("", html)
    for p, v in BUTTON.findall(plain):
        out.setdefault(p, [])
        if v not in out[p]:
            out[p].append(v)
    return out


def crawl(c: Crawler, catalog_pairs: list[dict]) -> dict:
    c.phase = "start"
    code, home = c.get(BASE_PATH)
    c.get("/health")
    opts = options_of(home)
    fns, pairs, lengths = opts.get("w.fn", []), opts.get("w.pair", []), opts.get("w.len", [])
    info = {"fns": fns, "f4_pairs": pairs, "lengths": lengths, "catalog_pairs": len(catalog_pairs)}

    c.phase = "F4"
    ends_total = 0
    for pair in pairs:
        for length in lengths:
            code, page = c.once(BASE_PATH, **{"w.fn": "inv", "w.pair": pair, "w.len": length}) or (0, "")
            ends = options_of(page).get("w.end", [])
            ends_total += len(ends)
            for end in ends:
                c.once(BASE_PATH, **{"w.fn": "inv", "w.pair": pair, "w.len": length, "w.end": end})
    info["f4_window_ends_total"] = ends_total

    c.phase = "F4_data_marks"
    for pair in pairs:
        base = {"w.fn": "inv", "w.pair": pair}
        c.once(BASE_PATH, **base, **{"w.cost": "1", "w.cost0": "100", "w.cost1": "112.5"})
        c.once(BASE_PATH, **base, **{"w.cost": "1", "w.cost0": "100", "w.cost1": "112.5", "w.volume": "1", "w.volume0": "1000",
                                    "w.volume1": "900", "w.margin": "1", "w.margin0": "10", "w.margin1": "12"})
        c.once(BASE_PATH, **base, **{"w.cost": "1", "w.volume": "1"})
        c.once(BASE_PATH, **base, **{"w.cost": "1", "w.cost0": "100"})   # одно число из двух: страница подсказывает, ядро не вызывается

    c.phase = "F3"
    wins_per_pair = []
    for pr in catalog_pairs:
        code, page = c.once(BASE_PATH, **{"w.fn": "screen", "w.in": pr["input_id"], "w.out": pr["output_id"]}) or (0, "")
        o = options_of(page)
        months = sorted(o.get("w.from", []))
        wins = []
        if len(months) >= 2:
            wins = [(months[0], months[-1])]
            for span in (12, 24, 36):
                if len(months) > span:
                    wins.append((months[-1 - span], months[-1]))
            mid = len(months) // 2
            if mid >= 1 and mid + 1 < len(months):
                wins.append((months[0], months[mid]))
                wins.append((months[mid], months[-1]))
            wins.append((months[0], months[1]))   # самое короткое окно: два месяца
        wins = list(dict.fromkeys(wins))
        wins_per_pair.append(len(wins))
        for a, b in wins:
            c.once(BASE_PATH, **{"w.fn": "screen", "w.in": pr["input_id"], "w.out": pr["output_id"], "w.from": a, "w.to": b})
    info["f3_windows_per_pair_min"] = min(wins_per_pair) if wins_per_pair else 0

    c.phase = "other_fns"
    for fn in fns:
        code, page = c.once(BASE_PATH, **{"w.fn": fn}) or (0, "")
        for param, values in options_of(page).items():
            if param == "w.fn":
                continue
            for v in values:
                if v == "":
                    continue   # пустого значения нет в списках страницы: это подсказка поля, а не выбор
                if fn in ("screen", "overview") and param in ("w.from", "w.to"):
                    continue   # окно задаётся парой «с — по»: одиночный конец окна — недопустимое сочетание; пары обходятся ниже
                c.once(BASE_PATH, **{"w.fn": fn, param: v})
    c.phase = "overview_windows"   # обзор: окно «с — по» только парой, начало не позже конца
    code, page = c.once(BASE_PATH, **{"w.fn": "overview"}) or (0, "")
    months = sorted(options_of(page).get("w.from", []))
    if len(months) >= 2:
        wins = [(months[0], months[-1]), (months[0], months[1]), (months[-2], months[-1])]
        for span in (12, 24, 36):
            if len(months) > span:
                wins.append((months[-1 - span], months[-1]))
        for a, b in dict.fromkeys(wins):
            c.once(BASE_PATH, **{"w.fn": "overview", "w.from": a, "w.to": b})
    c.phase = "case_pages"   # F7: страница дела, выгрузки, текст утверждения (w.c.text) разной длины до предела 500 знаков
    c.once(BASE_PATH, **{"w.fn": "case"})
    c.once(BASE_PATH, **{"w.fn": "case", "lang": "uz"})
    for path in ("/case.html", "/case.json"):
        c.once(path)
    base_text = "Цена на муку выросла на 12 процентов за месяц, а цена на пшеницу не менялась. "
    lengths_text = (1, 2, 10, 50, 100, 200, 201, 300, 499, 500)
    for n in lengths_text:
        for tl in ("ru", "uz"):
            text = (base_text * (n // len(base_text) + 1))[:n].strip() or "а"
            c.once(BASE_PATH, **{"w.fn": "claim", "w.c.text": text, "w.c.tl": tl})
    info["case_text_lengths"] = list(lengths_text)
    c.phase = "lang_uz"
    for fn in fns:
        c.once(BASE_PATH, **{"w.fn": fn, "lang": "uz"})
    return info


def percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))] if s else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("repo")
    ap.add_argument("--out-dir")
    ap.add_argument("--min-requests", type=int, default=2000)
    ap.add_argument("--port", type=int)
    ap.add_argument("--interrupted", action="append", default=[], help="запись о прерванном прогоне (повторяемый параметр); попадает в evidence и не выдаётся за полный прогон")
    a = ap.parse_args()
    repo = Path(a.repo).resolve()
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown"
    pairs_p = subprocess.run([sys.executable, "-c", "import json,mc_mvp.catalog as c;print(json.dumps(c.pairs()))"], cwd=repo,
                             capture_output=True, text=True)
    if pairs_p.returncode:
        print("не удалось получить пары каталога:", pairs_p.stderr[-300:], file=sys.stderr)
        return 2
    catalog_pairs = json.loads(pairs_p.stdout)
    port = a.port or free_port()
    log = tempfile.NamedTemporaryFile("w+", prefix="mc_crawl_log_", suffix=".txt", delete=False)
    srv = subprocess.Popen([sys.executable, "-m", "mc_demo.serve", "--port", str(port), "--quiet", "--no-journal"], cwd=repo,
                           stdout=subprocess.DEVNULL, stderr=log)
    c = Crawler(port)
    t0 = time.monotonic()
    info, server_exit_during = {}, None
    try:
        for _ in range(100):
            if srv.poll() is not None:
                break
            try:
                urllib.request.urlopen(c.base + "/health", timeout=2).read()
                break
            except OSError:
                time.sleep(0.2)
        info = crawl(c, catalog_pairs)
        server_exit_during = srv.poll()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
    log.flush()
    log_text = Path(log.name).read_text(encoding="utf-8", errors="replace")
    Path(log.name).unlink(missing_ok=True)

    recs = c.records
    by_code: dict[str, int] = {}
    for r in recs:
        by_code[str(r["code"])] = by_code.get(str(r["code"]), 0) + 1
    times = [r["seconds"] for r in recs]
    slow = sorted(recs, key=lambda r: -r["seconds"])[:10]
    log_failures = [{"address": m.group(1), "line": line[:300]} for line in log_text.splitlines() if (m := LOG_FAIL.search(line))]
    tracebacks = [i for i, line in enumerate(log_text.splitlines()) if "Traceback" in line]
    err_500 = [{"url": r["url"], "code": r["code"], "phase": r["phase"]} for r in recs if r["code"] >= 500]
    unexpected = [{"url": r["url"], "code": r["code"], "phase": r["phase"]} for r in recs if r["code"] not in (200,) and r["code"] < 500]
    phases: dict[str, int] = {}
    for r in recs:
        phases[r["phase"]] = phases.get(r["phase"], 0) + 1
    result = {
        "head": head, "repository": repo.name, "requests": len(recs), "min_requests_required": a.min_requests,
        "requests_by_phase": phases, "codes": by_code, "crawl_info": info,
        "responses_500_or_above": err_500, "unexpected_non_200_below_500": unexpected,
        "server_log": {"bytes": len(log_text), "failures_with_address": log_failures, "traceback_lines": len(tracebacks),
                       "first_lines": log_text.splitlines()[:5]},
        "response_time_seconds": {"median": round(statistics.median(times), 4) if times else None,
                                  "p95": round(percentile(times, 0.95), 4), "max": max(times) if times else None,
                                  "total_crawl": round(time.monotonic() - t0, 2)},
        "slowest_10": [{"url": r["url"], "seconds": r["seconds"], "code": r["code"]} for r in slow],
        "interrupted_earlier_runs": [{"note": x, "complete": False} for x in a.interrupted],
        "server_stopped": srv.poll() is not None, "server_exited_during_crawl": server_exit_during is not None,
        "note": "допустимые значения взяты со страницы; 400 на такое значение — находка (unexpected_non_200_below_500). "
                "Обход проверяет устойчивость (коды, журнал, время), а не правильность чисел.",
    }
    result["ok"] = (len(recs) >= a.min_requests and not err_500 and not log_failures and not tracebacks and not unexpected
                    and not result["server_exited_during_crawl"] and result["server_stopped"] and by_code.get("0", 0) == 0)
    out_dir = Path(a.out_dir) if a.out_dir else OWN_REPO / "evidence/mvp/integration"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"crawl_{head[:10]}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"crawl: {'OK' if result['ok'] else 'FAIL'}; head {head[:10]}; запросов {len(recs)}; коды {by_code}; "
          f"медиана {result['response_time_seconds']['median']} с, p95 {result['response_time_seconds']['p95']} с; "
          f"500+: {len(err_500)}; журнал: {len(log_failures)} сбоев; {out}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
