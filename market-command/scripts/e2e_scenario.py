#!/usr/bin/env python3
"""Сквозной сценарий специалиста через HTTP на сборке MVP.

    python3 scripts/e2e_scenario.py <каталог репозитория> [--out <каталог отчёта>] [--keep-log]

Поднимает `python -m mc_demo.serve --port <свободный> --no-journal --quiet` из каталога репозитория (только
чтение: байт-код не пишется), ждёт /health, проходит шаги специалиста GET-запросами и пишет
<out>/e2e_<короткий head>.json. Каждый шаг: PASS, FAIL или MISSING (экрана или модуля ещё нет), время,
адрес, доказательство (фрагмент текста страницы не длиннее 200 знаков). Несовместимости модулей (код 500,
сбой в журнале сервера, расхождение числа между страницей и функцией) — отдельными записями.
Сервер останавливается в любом случае. Код возврата: 0 — нет FAIL и несовместимостей; 1 — есть; 2 — сервер не поднялся.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # без прокси: сервер на 127.0.0.1
SNIPPET = 200
STARTUP_SECONDS = 90
WB = "/view/workbench"
SCREEN_WINDOW = "w.from=2021-06&w.to=2026-10"

# значения функций, которые страница обязана показывать теми же числами: считаются в репозитории, а не здесь
PROBE = r'''
import json, sys
out = {}
def safe(name, fn):
    try:
        out[name] = fn()
    except Exception as exc:
        out[name] = {"error": type(exc).__name__}
safe("catalog_n", lambda: len(__import__("mc_mvp.catalog", fromlist=["x"]).list_series()))
def claim():
    from mc_mvp import claims_live as cl
    ex = {e["id"]: e for e in cl.fields().get("examples", [])}
    form = (ex.get("supported") or {}).get("form")
    return cl.check(dict(form))["verdict"]["status"] if form else None
safe("claim_status", claim)
def det():
    from mc_mvp import blindspot_live as bl
    ex = {e["id"]: e["claim"] for e in bl.examples()}
    real = {**ex["supported"], "data_kind": "real"}
    plan = bl.plan(real)
    out = {"status": plan["status"], "required_n": plan.get("required_n"), "m_star": plan.get("m_star"),
           "check_real": bl.check(real)["status"], "check_synth": bl.check(ex["supported"])["status"]}
    if hasattr(bl, "example_claim"):
        out["journal"] = {e["id"]: {"got": bl.check(bl.example_claim(e))["status"], "want": e["expected_status"]}
                          for e in bl.examples()}
    return out
safe("det", det)
def screen():
    from mc_mvp import screening_live as sl
    r = sl.run("flour_first", "bread_first", "2021-06", "2026-10")
    return {"status": r.get("status")}
safe("screen", screen)
TEXT = "Цена хлеба пшеничного из муки 1-го сорта в октябре 2026 выросла на 15% по сравнению с сентябрем 2026"
def parsed():
    from mc_mvp import claims_text as ct, claims_live as cl
    r = ct.parse(TEXT, "ru")
    res = {"fields": r["fields"], "ready": r["ready_for_check"], "parse_status": r["status"]}
    if r["ready_for_check"]:
        res["verdict_status"] = cl.check(dict(r["fields"]))["verdict"]["status"]
    return res
safe("claim_text", parsed)
def econ():
    from mc_mvp import econ as e
    n = e.note("bread_flour1")
    return {"status": n["status"], "titles": [x["title"] for x in n.get("sections", [])], "sources": len(n.get("sources", []))}
safe("econ", econ)
def entered():
    from mc_mvp import investigate as inv
    r = inv.run("bread_flour1", "2024-03", "2025-03", ["volume", "margin"],
                values={"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]})
    return {"status": r["status"], "n": len(r.get("entered_changes") or []),
            "volume_change": next((e["change"]["value"] for e in r.get("entered_changes") or [] if e["data"] == "volume"), None)}
safe("entered", entered)
safe("pair_ids", lambda: [p["id"] for p in __import__("mc_mvp.catalog", fromlist=["x"]).pairs()])
print(json.dumps(out))
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def to_text(raw: str) -> str:
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def snippet(text: str, at: int = 0, before: int = 40) -> str:
    start = max(0, at - before)
    return text[start:start + SNIPPET]


class Client:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}"
        self.seen: list[tuple[str, str]] = []

    def get(self, target: str) -> dict:
        t0 = time.perf_counter()
        try:
            with OPENER.open(self.base + target, timeout=120) as r:
                code, body = r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            code, body = exc.code, exc.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            code, body = 0, f"{type(exc).__name__}"
        self.seen.append((target, body))
        return {"code": code, "html": body, "text": to_text(body), "seconds": round(time.perf_counter() - t0, 3)}


class Report:
    def __init__(self):
        self.steps, self.incompat = [], []

    def add(self, step_id, title, address, status, evidence, seconds, note=None):
        self.steps.append({"id": step_id, "title": title, "address": address, "status": status,
                           "seconds": seconds, "evidence": evidence[:SNIPPET], **({"note": note} if note else {})})

    def bad(self, step_id, address, what, response):
        self.incompat.append({"step": step_id, "address": address, "what": what, "response": response[:SNIPPET]})


CONTACT_FIELDS = ("Responsible officer name", "Phone number :", "Email")
RAW_FILE = "data/raw/siat_1329_20261125/sdmx_data_1329.json"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONEISH = re.compile(r"\+?\d[\d\s()-]{7,}\d")
EXTRA_PAGES = ["/"] + [f"/view/{n}" for n in ("workbench", "monitor", "signals", "investigation", "proof", "blindspot",
                                                "journal", "limits", "case", "overview")]
WB_FNS = ("inv", "catalog", "screen", "claim", "det", "econ", "status")


def contact_values(repo: Path) -> dict | None:
    """Значения контактных полей метаданных сырого файла: только в памяти, наружу не выводятся."""
    try:
        doc = json.loads((repo / RAW_FILE).read_text(encoding="utf-8"))
        meta = doc[0]["metadata"]
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None
    emails, phones, names = set(), set(), set()
    for entry in meta:
        if entry.get("name_en") not in CONTACT_FIELDS:
            continue
        for key, v in entry.items():
            if not key.startswith("value") or not isinstance(v, str):
                continue
            emails.update(m.lower() for m in EMAIL.findall(v))
            for m in PHONEISH.findall(v):
                d = re.sub(r"\D", "", m)
                if len(d) >= 9:
                    phones.add(d[-9:])
            if entry["name_en"] == "Responsible officer name":
                names.add(v.strip().lower())
                names.update(w.lower() for w in re.findall(r"[^\W\d_]{5,}", v))
    return {"emails": emails, "phones": phones, "names": names}


def contact_scan(c: Client, probe: dict, rep: Report) -> None:
    t0 = time.perf_counter()
    values = contact_values(c.repo)
    if values is None or not any(values.values()):
        rep.add("contacts_absent", "Контакты метаданных сырого файла не показаны ни на одной странице",
                RAW_FILE, "MISSING", "сырого файла или контактных полей нет", 0.0)
        return
    for target in EXTRA_PAGES + [f"{WB}?w.fn={fn}" for fn in WB_FNS] + \
            [f"{WB}?w.fn=econ&w.pair={p}" for p in probe.get("pair_ids") or []] + [f"{WB}?w.fn=status&lang=uz",
                                                                                   "/view/limits?lang=uz"]:
        c.get(target)
    seen: dict[str, str] = {}
    for target, body in c.seen:
        seen.setdefault(target, body)
    hits = []
    for target, body in seen.items():
        text = to_text(body).lower()
        low = body.lower()
        kinds = set()
        if any(e in low for e in values["emails"]):
            kinds.add("почта")
        if any(re.sub(r"\D", "", m)[-9:] in values["phones"] for m in PHONEISH.findall(to_text(body))
               if len(re.sub(r"\D", "", m)) >= 9):
            kinds.add("телефон")
        if any(re.search(r"(?<![^\W\d_])" + re.escape(n) + r"(?![^\W\d_])", text) for n in values["names"]):
            kinds.add("имя")
        if kinds:
            hits.append((target, sorted(kinds)))
    ev = f"просмотрено страниц: {len(seen)}; совпадений с контактами: {len(hits)}"
    if hits:
        shown = "; ".join(f"{t.split('?')[0]}{'?' + t.split('?')[1][:25] if '?' in t else ''} [{','.join(k)}]" for t, k in hits[:3])
        for t, k in hits:
            rep.bad("contacts_absent", t, "на странице значение из контактного поля метаданных сырого файла: " + ", ".join(k),
                    "значение не приводится")
        rep.add("contacts_absent", "Контакты метаданных сырого файла не показаны ни на одной странице", "все просмотренные страницы",
                "FAIL", (ev + ": " + shown)[:SNIPPET], round(time.perf_counter() - t0, 3), "значения не печатаются")
    else:
        rep.add("contacts_absent", "Контакты метаданных сырого файла не показаны ни на одной странице", "все просмотренные страницы",
                "PASS", ev, round(time.perf_counter() - t0, 3), "сверка по почте, телефону и имени; значения не печатаются")



def find(text: str, pattern: str):
    m = re.search(pattern, text)
    return m


# ====================================================================================================
# T-INT-9: смысловые проверки. Ожидания заданы здесь, из вводимых данных, ДО обращения к серверу.
# ====================================================================================================

SEM_PAIR = {"pair": "bread_flour1", "len": 12, "end": "2026-10"}
SEM_F5 = [  # (id шага, текст, ожидание): период A - более поздний, B - ранний; значения из текста
    ("sem_f5_months", "Цена на хлеб выросла на 5% с марта 2024 по март 2025",
     {"product_has": "хлеб", "period_a": "2025-03", "period_b": "2024-03", "magnitude": 5.0, "direction": "выросла"}),
    ("sem_f5_iso", "Цена на хлеб выросла на 5% с 2024-03 по 2025-03",
     {"product_has": "хлеб", "period_a": "2025-03", "period_b": "2024-03", "magnitude": 5.0, "direction": "выросла"}),
]
SEM_F5_NO_PERIODS = ("sem_f5_noperiod", "Цена на хлеб выросла на 5%")
SEM_MARK = "исправлено специалистом"
SEM_ENTERED = {"volume": (1200.0, 1100.0), "margin": (0.2, 0.3)}  # то, что вводится в шаге ввода чисел
VERDICT_SENT = re.compile(r"«([^»]+)»[^.]*?в периоде (\d{4}-\d{2}) (выросла|снизилась|не изменилась)(?: на ([\d.,]+))?.*?по сравнению с периодом (\d{4}-\d{2})")


def parse_verdict_sentence(text: str) -> dict | None:
    m = VERDICT_SENT.search(text)
    if not m:
        return None
    return {"product": m.group(1), "period_a": m.group(2), "direction": m.group(3),
            "magnitude": float(m.group(4).replace(",", ".")) if m.group(4) else None, "period_b": m.group(5)}


def judge_f5(text: str, want: dict) -> tuple[bool, str]:
    got = parse_verdict_sentence(text)
    if not got:
        return False, "в вердикте не найдено предложение «в периоде A … по сравнению с периодом B»"
    diffs = []
    if want["product_has"] not in got["product"].lower():
        diffs.append(f"товар «{got['product']}» без «{want['product_has']}»")
    for k in ("period_a", "period_b", "direction", "magnitude"):
        if got[k] != want[k]:
            diffs.append(f"{k}: ожидалось {want[k]}, на странице {got[k]}")
    ev = f"A {got['period_a']}, B {got['period_b']}, {got['direction']} на {got['magnitude']}; товар «{got['product'][:30]}»"
    return (not diffs), ("ожидание выполнено: " + ev) if not diffs else "; ".join(diffs)[:SNIPPET]


def judge_entered(bundle: dict, entered: dict) -> tuple[bool, str]:
    steps = [s for s in (bundle or {}).get("steps", []) if s.get("fn") == "investigate.run"]
    ec = None
    for s_ in reversed(steps):
        ec = (s_.get("result") or {}).get("entered_changes")
        if ec:
            break
    if not ec:
        return False, "в /case.json нет result.entered_changes ни у одного шага F4"
    by = {e.get("data"): e for e in ec}
    diffs, seen = [], []
    for name, (v0, v1) in entered.items():
        e = by.get(name)
        if not e:
            diffs.append(f"{name}: нет в деле")
            continue
        got = (e.get("start_value"), e.get("end_value"))
        seen.append(f"{name} {got[0]}→{got[1]}")
        if got != (v0, v1):
            diffs.append(f"{name}: введено {v0}→{v1}, в деле {got[0]}→{got[1]}")
    return (not diffs), ("введённые значения в /case.json: " + "; ".join(seen)) if not diffs else "; ".join(diffs)[:SNIPPET]


def semantic_checks(c: "Client", rep: "Report") -> None:
    """Три смысловые проверки: F5 со страницы пары (два формата периодов), текст без периодов, числа F4 в деле."""
    P = SEM_PAIR
    inv_t = f"{WB}?w.fn=inv&w.pair={P['pair']}&w.len={P['len']}&w.end={P['end']}"
    inv = c.get(inv_t)
    claim_link = next((h for h in link_targets(inv["html"]) if "w.fn=claim" in h and "w.c.product=" in h), None)
    base = claim_link or f"{WB}?w.fn=claim&w.c.product=" + urllib.parse.quote("Хлеб пшеничный из муки 1-го сорта")

    def f5(text):
        return c.get(base + "&w.c.text=" + urllib.parse.quote(text))

    for sid, text, want in SEM_F5:
        r = f5(text)
        ok, ev = judge_f5(r["text"], want) if r["code"] == 200 else (False, f"HTTP {r['code']}")
        if not ok:
            rep.bad(sid, "claim со страницы пары + w.c.text", "вердикт F5 не соответствует введённому тексту", ev)
        rep.add(sid, f"F5 со страницы пары: «{text}»", base[:80] + "&w.c.text=…", "PASS" if ok else "FAIL", ev, r["seconds"])
    sid, text = SEM_F5_NO_PERIODS
    r = f5(text)
    has = SEM_MARK in r["text"].lower()
    ok = r["code"] == 200 and not has
    ev = "пометки «исправлено специалистом» нет" if ok else (f"HTTP {r['code']}" if r["code"] != 200 else "на странице есть пометка «исправлено специалистом» для текста без периодов")
    if not ok:
        rep.bad(sid, "claim со страницы пары + w.c.text", "пометка о правке периодов без периодов в тексте", ev)
    rep.add(sid, f"F5 со страницы пары: текст без периодов «{text}»", base[:80] + "&w.c.text=…", "PASS" if ok else "FAIL", ev, r["seconds"])
    # числа F4 -> дело
    q = inv_t + "&w.volume=1&w.volume0=1200&w.volume1=1100&w.margin=1&w.margin0=0.2&w.margin1=0.3"
    r = c.get(q)
    add = next((h for h in link_targets(r["html"]) if "w.add=" in h), None)
    if r["code"] != 200 or not add:
        rep.add("sem_entered_in_case", "Числа F4 (объём, маржа) попали в /case.json теми значениями, что введены", q, "FAIL",
                "нет страницы F4 с числами или ссылки «Добавить в дело»", r["seconds"])
        return
    c.get(add)
    j = c.get("/case.json")
    try:
        bundle = json.loads(j["text"]) if j["code"] == 200 else None
    except ValueError:
        bundle = None
    ok, ev = judge_entered(bundle, SEM_ENTERED)
    if not ok:
        rep.bad("sem_entered_in_case", "/case.json", "введённые числа в деле искажены", ev)
    rep.add("sem_entered_in_case", "Числа F4 (объём, маржа) попали в /case.json теми значениями, что введены", "/case.json", "PASS" if ok else "FAIL", ev, j["seconds"])


def run_steps(c: Client, probe: dict, rep: Report) -> None:
    def page(step_id, title, target, check, missing_when_404=True):
        r = c.get(target)
        if r["code"] == 500:
            rep.bad(step_id, target, "HTTP 500", r["text"])
            rep.add(step_id, title, target, "FAIL", r["text"], r["seconds"], "сервер ответил 500")
            return r
        if r["code"] == 404 and missing_when_404:
            rep.add(step_id, title, target, "MISSING", r["text"] or "404", r["seconds"], "экрана нет")
            return r
        if r["code"] != 200:
            rep.add(step_id, title, target, "FAIL", r["text"] or f"HTTP {r['code']}", r["seconds"], f"HTTP {r['code']}")
            return r
        status, evidence, note = check(r)
        rep.add(step_id, title, target, status, evidence, r["seconds"], note)
        return r

    # 1. health
    r = c.get("/health")
    rep.add("health", "Сервер отвечает", "/health", "PASS" if r["code"] == 200 and r["text"] == "ok" else "FAIL",
            f"HTTP {r['code']} {r['text'][:50]}", r["seconds"])

    # 2. самопроверка
    def status_check(r):
        t = r["text"]
        m = find(t, r"Самопроверка пройдена")
        if m:
            return "PASS", snippet(t, m.start(), 0), None
        m = find(t, r"Самопроверка")
        return "FAIL", snippet(t, m.start() if m else 0, 0), "самопроверка не пройдена"
    page("selfcheck", "F9 Самопроверка при старте пройдена", f"{WB}?w.fn=status", status_check)

    # 3. каталог
    def catalog_check(r):
        idx = {int(i) for i in re.findall(r"wbcat:series\.items\.(\d+)\.", r["html"])}
        n = len(idx)
        ev = f"рядов на странице: {n}; функция: {probe.get('catalog_n')}"
        if n != 42:
            return "FAIL", ev, "ожидается 42 ряда"
        if probe.get("catalog_n") != n:
            rep.bad("catalog", f"{WB}?w.fn=catalog", "расхождение числа рядов страницы и функции", ev)
            return "FAIL", ev, "страница и функция расходятся"
        return "PASS", ev, None
    page("catalog", "F1 Каталог: 42 ряда", f"{WB}?w.fn=catalog", catalog_check)

    # 4. скрининг
    screen_t = f"{WB}?w.fn=screen&w.in=flour_first&w.out=bread_first"

    def screen_check(r):
        t = r["text"]
        if "Скрининг пары модуль в разработке" in t:
            return "MISSING", "F3 в меню: модуль в разработке", "модуль screening_live не принят в сборку"
        m = find(t, r"status\s+(signal|no_signal|refused)\b")
        if not m:
            return "FAIL", snippet(t, 0), "статус скрининга на странице не найден"
        got = m.group(1)
        if got != "signal":
            return "FAIL", snippet(t, m.start(), 0), f"ожидается signal, получено {got}"
        return "PASS", snippet(t, m.start(), 0), None
    r = page("screen", "F3 Скрининг flour_first → bread_first: signal", screen_t, screen_check)
    if rep.steps[-1]["status"] in ("PASS", "FAIL") and r["code"] == 200:
        r2 = c.get(f"{screen_t}&{SCREEN_WINDOW}")
        m = find(r2["text"], r"status\s+(signal|no_signal|refused)\b")
        fn_status = (probe.get("screen") or {}).get("status")
        if m and fn_status and m.group(1) != fn_status:
            rep.bad("screen", f"{screen_t}&{SCREEN_WINDOW}", "расхождение статуса страницы и функции",
                    f"страница {m.group(1)}, функция {fn_status}")

    # 5. расследование
    def inv_check(r):
        t = r["text"]
        m = find(t, r"(ОТКАЗ|ПОДТВЕРЖД\w*|ОПРОВЕРГ\w*|ВЕРДИКТ)\s*[:\s]")
        if not m:
            return "FAIL", snippet(t, 0), "блок вердикта или отказа не найден"
        return "PASS", snippet(t, m.start(), 0), None
    page("investigate", "F4 Расследование bread_flour1, 12 мес., конец 2026-10",
         f"{WB}?w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2026-10", inv_check)

    # 6. утверждение
    def claim_check(r):
        t = r["text"]
        m = find(t, r"статус модуля:\s*(\w+)")
        if not m:
            return "FAIL", snippet(t, 0), "статус проверки утверждения не найден"
        ev = snippet(t, m.start(), 0)
        if probe.get("claim_status") and m.group(1) != probe["claim_status"]:
            rep.bad("claim", f"{WB}?w.fn=claim&w.c.ex=supported", "расхождение статуса страницы и функции",
                    f"страница {m.group(1)}, функция {probe['claim_status']}")
            return "FAIL", ev, "страница и функция расходятся"
        return "PASS", ev, None
    page("claim", "F5 Утверждение (пример supported) даёт статус", f"{WB}?w.fn=claim&w.c.ex=supported", claim_check)

    # 6б. утверждение из текста: разбор -> форма -> проверка
    ct = probe.get("claim_text") or {}
    base = f"{WB}?w.fn=claim"
    r0 = c.get(base)
    has_text_input = r0["code"] == 200 and bool(re.search(r"<textarea|name=\"w\.c\.text\"|w\.c\.text", r0["html"]))
    if r0["code"] == 404:
        rep.add("claim_text_ui", "F5 Ввод утверждения текстом в интерфейсе", base, "MISSING", "экрана нет", r0["seconds"])
    else:
        rep.add("claim_text_ui", "F5 Ввод утверждения текстом в интерфейсе", base, "PASS" if has_text_input else "MISSING",
                "поле ввода текста на форме есть" if has_text_input else "на форме claim нет поля ввода текста; разбор claims_text есть только как функция",
                r0["seconds"], None if has_text_input else "ожидается подключение разбора текста к интерфейсу")
    if ct.get("ready") and r0["code"] == 200:
        from urllib.parse import urlencode
        target = base + "&" + urlencode({f"w.c.{k}": str(v) for k, v in ct["fields"].items()})

        def parsed_check(r):
            t = r["text"]
            m = find(t, r"статус модуля:\s*(\w+)")
            if not m:
                return "FAIL", snippet(t, 0), "статус проверки не найден"
            ev = f"разбор: {ct['parse_status']}; страница {m.group(1)}; функция {ct.get('verdict_status')}"
            if ct.get("verdict_status") and m.group(1) != ct["verdict_status"]:
                rep.bad("claim_parsed", target, "расхождение статуса страницы и функции", ev)
                return "FAIL", ev, "страница и функция расходятся"
            return "PASS", ev, None
        page("claim_parsed", "F5 Поля из разбора текста → форма → проверка", target, parsed_check)
    else:
        rep.add("claim_parsed", "F5 Поля из разбора текста → форма → проверка", base, "FAIL",
                f"разбор текста не дал готовых полей: {ct}", 0.0)

    # 6в. справка экономиста
    econ = probe.get("econ") or {}

    def econ_check(r):
        t = r["text"]
        m = find(t, r"статус модуля:\s*(\w+)")
        if not m or m.group(1) != "ok" or "pair_id bread_flour1" not in t:
            return "FAIL", snippet(t, m.start() if m else 0, 0), "справка по bread_flour1 не показана"
        missing = [x for x in econ.get("titles", []) if x not in t]
        ev = f"статус ok; разделов в функции {len(econ.get('titles', []))}, не найдено на странице {len(missing)}"
        if missing or not econ.get("titles"):
            rep.bad("econ", f"{WB}?w.fn=econ&w.pair=bread_flour1", "разделы справки функции не совпадают со страницей", ev)
            return "FAIL", ev, "страница и функция расходятся"
        return "PASS", ev, None
    page("econ", "F8 Справка экономиста: bread_flour1", f"{WB}?w.fn=econ&w.pair=bread_flour1", econ_check)

    # 7. детектор: синтетика и реальные данные
    def det_synth(r):
        t = r["text"]
        m = find(t, r"status\s+(supported_within_limits|refuted|insufficient_evidence|refused)")
        if not m:
            return "FAIL", snippet(t, 0), "статус проверки заявления о детекторе не найден"
        want = (probe.get("det") or {}).get("check_synth")
        if want and m.group(1) != want:
            rep.bad("detector", f"{WB}?w.fn=det&w.d.ex=supported", "расхождение статуса страницы и функции",
                    f"страница {m.group(1)}, функция {want}")
            return "FAIL", snippet(t, m.start(), 0), "страница и функция расходятся"
        if m.group(1) != "insufficient_evidence":
            return "FAIL", snippet(t, m.start(), 0), "без журнала протокола определённого вердикта быть не должно"
        reason = find(t, r"insufficient_reason\s+([^.]*не проверены[^.]*)")
        if not reason:
            return "FAIL", snippet(t, m.start(), 0), "нет причины «не проверены»"
        return "PASS", f"insufficient_evidence; {reason.group(1)}"[:SNIPPET], "пример без журнала: вердикта нет, причина названа"
    page("detector_synthetic", "F6 Пример без журнала протокола: insufficient_evidence, причина «не проверены»",
         f"{WB}?w.fn=det&w.d.ex=supported", det_synth)

    jr = (probe.get("det") or {}).get("journal")
    if jr is None:
        rep.add("detector_journal", "F6 Пример с демонстрационным журналом (protocol_journal): определённый вердикт",
                "blindspot_live.check(example_claim)", "MISSING", "в этой сборке нет blindspot_live.example_claim", 0.0)
    else:
        bad = {k: v for k, v in jr.items() if v["got"] != v["want"]}
        sup = jr.get("supported", {}).get("got")
        ev = "; ".join(f"{k}: {v['got']}" for k, v in jr.items())
        if bad or sup not in ("supported_within_limits",):
            rep.bad("detector_journal", "blindspot_live.check(example_claim)", "вердикт с журналом не равен ожидаемому", ev)
        rep.add("detector_journal", "F6 Пример с демонстрационным журналом (protocol_journal): определённый вердикт",
                "blindspot_live.check(example_claim)", "FAIL" if bad else "PASS", ev[:SNIPPET], 0.0,
                "проверено функцией: в интерфейсе журнал приложить нельзя (поле protocol_journal на странице не принимается)")

    def det_real(r):
        t = r["text"]
        m = find(t, r"План проверки на реальных данных\s+status\s+plan\s+definite\s+нет")
        if not m:
            return "FAIL", snippet(t, 0), "блока плана для реальных данных нет"
        if re.search(r"status\s+(supported_within_limits|refuted)\b", t):
            return "FAIL", snippet(t, m.start(), 0), "по реальным данным показан определённый вердикт"
        ev = snippet(t, m.start(), 0)
        n = find(t, r"required_n\s+(\d+)")
        want = (probe.get("det") or {}).get("required_n")
        if n and want is not None and int(n.group(1)) != want:
            rep.bad("detector_real", f"{WB}?w.fn=det&w.d.ex=supported&w.d.data_kind=real",
                    "расхождение required_n страницы и функции", f"страница {n.group(1)}, функция {want}")
            return "FAIL", ev, "страница и функция расходятся"
        return "PASS", ev, None
    page("detector_real", "F6 План проверки для реальных данных, без вердикта",
         f"{WB}?w.fn=det&w.d.ex=supported&w.d.data_kind=real", det_real)

    # 8. качество и границы
    def limits_check(r):
        t = r["text"]
        m = find(t, r"Закрытая финальная оценка[^A-Za-z]{0,40}FAIL")
        if not m:
            return "FAIL", snippet(t, 0), "закрытая оценка FAIL на экране не видна"
        return "PASS", snippet(t, m.start(), 0), None
    page("limits", "Экран «Качество и границы»: закрытая оценка FAIL видна", "/view/limits", limits_check)

    # 9. F7 дело: F3 → F4 (с числами) → F5 (текстом) → «Добавить в дело» на каждом → /case.json и /case.html
    from urllib.parse import urlencode
    ct_text = (probe.get("claim_text") or {}).get("text") or "Цена хлеба пшеничного из муки 1-го сорта в октябре 2026 выросла на 15% по сравнению с октябрем 2025"
    case_pages = [
        ("case_screen", CASE_FNS[0], c.get(f"{WB}?w.fn=screen&w.in=flour_first&w.out=bread_first&w.from=2021-01&w.to=2026-10")),
        ("case_inv", CASE_FNS[1], c.get(f"{WB}?w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2026-10&w.volume=1&w.volume0=1200"
                                        "&w.volume1=1100&w.margin=1&w.margin0=0.2&w.margin1=0.3")),
        ("case_claim", CASE_FNS[2], c.get(f"{WB}?w.fn=claim&" + urlencode({"w.c.text": ct_text, "w.c.tl": "ru"}))),
    ]
    if any(r["code"] == 404 for _, _, r in case_pages):
        rep.add("case_file", "F7 Дело: F3 → F4 с числами → F5 текстом → «Добавить в дело» → /case.json, /case.html", "/case.json",
                "MISSING", "страницы шагов или дела нет (404)", 0.0)
    else:
        fl = case_flow(c, case_pages)
        problems = fl["case_problems"] + fl["save_problems"]
        off = fl["case"] is not None and "Журнал запусков выключен" in fl["case"]["text"]
        if off:
            problems = ["журнал запусков выключен: дело собирается только на сервере с журналом"] + problems
        n_steps = len((fl["json"] or {}).get("steps") or [])
        rep.add("case_file", "F7 Дело: F3 → F4 с числами → F5 текстом → «Добавить в дело» → /case.json, /case.html",
                "/?screen=workbench&w.fn=case; /case.json; /case.html", "FAIL" if problems else "PASS",
                ("; ".join(problems) if problems else
                 f"в JSON {n_steps} шага в порядке F3, F4, F5, хеши равны страницам; в /case.html нет внешних ресурсов")[:SNIPPET],
                fl["seconds"])
        for prob in problems:
            if "content_hash" in prob or "не совпадают" in prob:
                rep.bad("case_file", "/case.json", "расхождение дела и страниц шагов", prob)

    # 9а. F4 при отказе ядра: наблюдённая цена товара на странице и в деле
    obs_page = case_pages[1][2]
    if any(r["code"] == 404 for _, _, r in case_pages):
        rep.add("investigate_observed", "F4 при отказе ядра: наблюдённая цена товара 6282,9 → 6403,2 на странице и в /case.json",
                "/view/workbench?w.fn=inv", "MISSING", "страниц нет (404)", 0.0)
    else:
        t_ = re.sub(r"(?<=\d)[\s\u00a0\u202f](?=\d)", "", obs_page["text"])
        on_page = bool(re.search(r"6282[.,]9", t_)) and bool(re.search(r"6403[.,]2", t_))
        refused_core = "Отказ: ответ не выдан" in obs_page["text"]
        steps_json = (fl["json"] or {}).get("steps") or []
        inv_step = next((x for x in steps_json if x.get("fn") == "investigate.run"), {})
        nums = {k["path"]: k["value"] for k in inv_step.get("key_numbers") or []}
        in_case = nums.get("result.observed_changes.0.start_value") == 6282.9 and nums.get("result.observed_changes.0.end_value") == 6403.2
        problems = []
        if not refused_core:
            problems.append("ядро не отказало: сценарий для отказа неприменим")
        if not on_page:
            problems.append("наблюдённой цены 6282,9 → 6403,2 нет на странице F4")
        if not in_case:
            problems.append("наблюдённой цены нет в key_numbers /case.json")
        if problems:
            rep.bad("investigate_observed", "/view/workbench?w.fn=inv", "наблюдённая цена товара потеряна", "; ".join(problems))
        rep.add("investigate_observed", "F4 при отказе ядра: наблюдённая цена товара 6282,9 → 6403,2 на странице и в /case.json",
                "/view/workbench?w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2026-10; /case.json", "FAIL" if problems else "PASS",
                ("; ".join(problems) if problems else "отказ ядра; на странице и в /case.json цена товара 6282,9 → 6403,2")[:SNIPPET], 0.0)

    # 9в. F6 с журналом из списка (w.d.journal)
    jb = f"{WB}?w.fn=det&w.d.ex=supported&w.d.journal="
    results = {}
    for name in ("detector_supported", "forged_sample_replaced", "no_such_journal"):
        results[name] = c.get(jb + name)
    stat = {}
    for name, r in results.items():
        m = find(r["text"], r"status\s+(\w+)\s+definite\s+(да|нет)")
        stat[name] = (r["code"], m.group(1) if m else None)
    probs = []
    if results["detector_supported"]["code"] == 404:
        rep.add("detector_journal_ui", "F6 с журналом из списка: подтверждённый — вердикт, подмена выборки — без вердикта, чужое имя — 400",
                jb, "MISSING", "страницы нет (404)", 0.0)
    else:
        if stat["detector_supported"] != (200, "supported_within_limits"):
            probs.append(f"detector_supported: {stat['detector_supported']}, ожидается (200, supported_within_limits)")
        if stat["forged_sample_replaced"] != (200, "insufficient_evidence"):
            probs.append(f"forged_sample_replaced: {stat['forged_sample_replaced']}, ожидается (200, insufficient_evidence)")
        elif "sample_matches_committed_draw — violated" not in results["forged_sample_replaced"]["text"]:
            probs.append("подмена выборки: нет причины sample_matches_committed_draw — violated")
        if results["no_such_journal"]["code"] != 400:
            probs.append(f"имя вне списка: HTTP {results['нет_такого_журнала']['code']}, ожидается 400")
        for pr in probs:
            rep.bad("detector_journal_ui", jb, "журнал F6 в интерфейсе ведёт себя не так, как заявлено", pr)
        rep.add("detector_journal_ui", "F6 с журналом из списка: подтверждённый — вердикт, подмена выборки — без вердикта, чужое имя — 400",
                jb + "…", "FAIL" if probs else "PASS",
                ("; ".join(probs) if probs else "detector_supported → supported_within_limits; forged_sample_replaced → insufficient_evidence (violated); чужое имя → 400")[:SNIPPET],
                sum(r["seconds"] for r in results.values()))

    # 9б. F4 с введёнными числами: при отказе ядра числа специалиста должны быть видны
    ent = probe.get("entered") or {}
    ent_t = (f"{WB}?w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2025-03&w.volume=1&w.volume0=1200&w.volume1=1100"
             "&w.margin=1&w.margin0=0.2&w.margin1=0.3")

    def entered_check(r):
        t = re.sub(r"(?<=\d)[\s\u00a0\u202f](?=\d)", "", r["text"])
        shown = {"1200": "1200" in t, "1100": "1100" in t, "0,2|0.2": bool(re.search(r"0[.,]2\b", t)),
                 "0,3|0.3": bool(re.search(r"0[.,]3\b", t)), "−8,33|-8.33": bool(re.search(r"8[.,]33", t))}
        ev = f"функция: статус {ent.get('status')}, entered_changes {ent.get('n')}; на странице показано {sum(shown.values())} из 5 чисел"
        if ent.get("n") and not all(shown.values()):
            rep.bad("investigate_entered", ent_t, "функция возвращает entered_changes, страница числа специалиста не показывает",
                    ev + "; нет: " + ", ".join(k for k, v in shown.items() if not v))
            return "FAIL", "entered_changes не показан: " + ev[:150], "владелец рабочего места: вывести entered_changes на экран F4"
        if not ent.get("n"):
            return "FAIL", ev, "функция не вернула entered_changes"
        return "PASS", ev, None
    page("investigate_entered", "F4 с введёнными volume+margin (bread_flour1, 2024-03…2025-03): числа специалиста видны",
         ent_t, entered_check)

    # 9в. контакты из метаданных сырого файла не попадают ни на одну страницу
    contact_scan(c, probe, rep)

    # 10. обзор всех пар
    ov_t = f"{WB}?w.fn=overview"
    r = c.get(ov_t)
    if r["code"] == 404:
        rep.add("overview", "Обзор всех пар каталога одной таблицей", ov_t, "MISSING", "экрана обзора нет (404)", r["seconds"],
                "ожидается от T-UI-1")
    elif r["code"] != 200:
        rep.add("overview", "Обзор всех пар каталога одной таблицей", ov_t, "FAIL", f"HTTP {r['code']}", r["seconds"])
    else:
        rows = len({int(i) for i in re.findall(r"wbovr:rows\.(\d+)\.", r["html"])})
        go = len(re.findall(r"Исследовать эту пару", r["text"]))
        det = len(re.findall(r"Подробно", r["text"]))
        ok = rows == 17 and go == 17 and det == 17 and "Холм" in r["text"]
        rep.add("overview", "Обзор всех пар каталога одной таблицей", ov_t, "PASS" if ok else "FAIL",
                f"строк {rows}; ссылок «Исследовать эту пару» {go}; «Подробно» {det}; Холм {'есть' if 'Холм' in r['text'] else 'нет'}",
                r["seconds"])


def read_head(repo: Path) -> tuple[str, str]:
    def git(*a):
        r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else "unknown"
    return git("rev-parse", "--short=8", "HEAD"), git("rev-parse", "--abbrev-ref", "HEAD")


# ====================================================================================================
# Режим --clean: свежий клон, офлайн-окружение, сеть отключена, связная цепочка шагов специалиста
# ====================================================================================================

CHAIN_PAIR = {"pair": "bread_flour1", "in": "flour_first", "out": "bread_first", "start": "2025-10", "end": "2026-10"}
SHA = re.compile(r"sha256:([0-9a-f]{64})")
HASH64 = re.compile(r"(?:sha256:)?([0-9a-f]{64})")
CHAIN_PROBE = r'''
import json
out = {}
def safe(name, fn):
    try:
        out[name] = fn()
    except Exception as exc:
        out[name] = {"error": type(exc).__name__}
TEXT = "Цена хлеба пшеничного из муки 1-го сорта в октябре 2026 выросла на 15% по сравнению с октябрем 2025"
def claim():
    from mc_mvp import claims_text as ct, claims_live as cl
    r = ct.parse(TEXT, "ru")
    res = {"fields": r["fields"], "ready": r["ready_for_check"], "text": TEXT}
    if r["ready_for_check"]:
        res["verdict_status"] = cl.check(dict(r["fields"]))["verdict"]["status"]
    return res
safe("claim", claim)
safe("screen", lambda: {"status": __import__("mc_mvp.screening_live", fromlist=["x"]).run("flour_first", "bread_first", "2025-10", "2026-10").get("status")})
print(json.dumps(out))
'''


def link_targets(raw: str) -> list[str]:
    out = [html.unescape(h) for h in re.findall(r'(?:href|data-href|action)="([^"]+)"', raw)]
    return [h for h in out if not h.startswith("#")]


def anchors(raw: str) -> list[tuple[str, str]]:
    return [(html.unescape(h), re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", t))).strip())
            for h, t in re.findall(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw, flags=re.S)]


def find_anchor(raw: str, label: str, must: list[str]):
    for h, t in anchors(raw):
        if t == label and all(x in h for x in must):
            return h
    return None


def transition(frm: str, to: str, raw: str, fn: str | None, context: list[str]) -> dict:
    """Есть ли на странице ссылка на следующий шаг, которая несёт контекст (пара, окно)."""
    cands = [h for h in link_targets(raw) if (f"w.fn={fn}" in h if fn else to in h)]
    linked = [h for h in cands if all(x in h for x in context)]
    if linked:
        return {"from": frm, "to": to, "linked": True, "link": linked[0][:SNIPPET]}
    menu = bool(fn and re.search(rf'data-param="w\.fn"[^>]*data-v="{fn}"|data-v="{fn}"[^>]*data-param="w\.fn"', raw))
    why = "на странице нет ссылки на следующий шаг с контекстом " + "+".join(context)
    if menu:
        why += "; есть только пункт меню без пары и окна"
    return {"from": frm, "to": to, "linked": False, "reason": "переход не связан: " + why}


def verify_bundle(bundle: dict, expected: list[tuple[str, str, str]]) -> tuple[bool, str, list[str]]:
    """expected: (id шага цепочки, имя функции, html страницы шага). Хеш шага пакета должен стоять на странице шага."""
    steps = bundle.get("steps") if isinstance(bundle, dict) else None
    if not isinstance(steps, list):
        return False, "в JSON дела нет списка steps", []
    used, problems = set(), []
    for step_id, fn, page_html in expected:
        idx = next((i for i, st in enumerate(steps) if i not in used and st.get("fn") == fn), None)
        if idx is None:
            problems.append(f"{step_id}: в деле нет шага {fn}")
            continue
        used.add(idx)
        h = steps[idx].get("hash")
        m = HASH64.search(h) if isinstance(h, str) else None
        if not m:
            problems.append(f"{step_id}: у шага дела нет content_hash")
        elif m.group(1) not in page_html:
            seen = sorted({x[:10] for x in HASH64.findall(page_html)})[:2]
            problems.append(f"{step_id}: хеш шага дела {m.group(1)[:10]} не показан на странице шага (на ней: {', '.join(seen) or 'нет хешей'})")
    ok = not problems
    return ok, ("все %d шагов цепочки есть в деле, хеши совпали со страницами" % len(expected)) if ok else "; ".join(problems), problems


EXTERNAL = re.compile(r"""(?:src|href|action)\s*=\s*["']?\s*(?:https?:)?//|url\(\s*["']?(?:https?:)?//|@import|<script\b|<link\b|<iframe\b|<img\b|<object\b|<embed\b""", re.I)
CASE_FNS = ["screening_live.run", "investigate.run", "claims_live.check"]


def case_flow(c: Client, picks: list) -> dict:
    """«Добавить в дело» на каждой странице шага (ссылкой), затем страница дела, /case.json и /case.html.

    picks: [(id шага, имя функции, ответ страницы шага)]. Хеш каждого шага в JSON дела должен стоять на странице
    этого шага; порядок шагов в деле — порядок picks; /case.html не ссылается на внешние ресурсы."""
    out = {"links": {}, "problems": [], "case_problems": [], "save_problems": [], "case": None, "json": None, "html": None, "seconds": 0.0}
    last = None
    for step_id, fn, r in picks:
        link = find_anchor(r["html"], "Добавить в дело", ["w.fn=case", "w.add="])
        out["links"][step_id] = link
        if link is None:
            out["case_problems"].append(f"{step_id}: на странице шага нет ссылки «Добавить в дело»")
            continue
        last = c.get(link)
        out["seconds"] += last["seconds"]
        if last["code"] != 200:
            out["case_problems"].append(f"{step_id}: переход «Добавить в дело» вернул HTTP {last['code']}")
    out["case"] = last
    if last is None or last["code"] != 200:
        return out
    flat = re.sub(r"<wbr>|<wbr/>|\s|\u200b", "", last["html"])
    want = list(dict.fromkeys(fn for _, fn, _ in picks))
    shown = [f for f in want if f in flat]
    if len(shown) < len(want):
        out["case_problems"].append("на странице дела видны функции: " + (", ".join(shown) or "ни одной"))
    jl = next((h for h in link_targets(last["html"]) if h.endswith("/case.json")), None)
    hl = next((h for h in link_targets(last["html"]) if h.endswith("/case.html")), None)
    out["json_link"], out["html_link"] = jl, hl
    if not jl or not hl:
        out["save_problems"].append("на странице дела нет ссылок на выгрузку: " + ", ".join(
            n for n, v in (("/case.json", jl), ("/case.html", hl)) if not v))
        return out
    gj, gh = c.get(jl), c.get(hl)
    out["seconds"] += gj["seconds"] + gh["seconds"]
    try:
        out["json"] = json.loads(gj["html"])
    except ValueError:
        out["save_problems"].append("/case.json не разбирается как JSON")
        return out
    out["html"] = gh["html"]
    b = out["json"]
    if b.get("status") != "ok":
        out["save_problems"].append(f"дело в JSON: status {b.get('status')}: {b.get('refusal_reason')}")
    steps = b.get("steps") or []
    if [st.get("fn") for st in steps] != [fn for _, fn, _ in picks]:
        out["save_problems"].append("шаги дела " + ", ".join(str(st.get("fn")) for st in steps) + " не совпадают с порядком цепочки")
    else:
        ok, ev, probs = verify_bundle(b, [(i, fn, r["html"]) for i, fn, r in picks])
        out["save_problems"].extend(probs)
    if gh["code"] != 200 or len(gh["html"]) < 500:
        out["save_problems"].append(f"/case.html не отдан (HTTP {gh['code']})")
    else:
        ext = EXTERNAL.search(gh["html"])
        if ext:
            out["save_problems"].append("в /case.html есть внешний ресурс или скрипт: " + ext.group(0)[:40])
    return out



def chain(c: Client, probe: dict, rep: Report, transitions: list, fn_call=None) -> None:
    P = CHAIN_PAIR
    pages: dict[str, dict] = {}

    def fetch(step_id, title, target, check):
        r = c.get(target)
        pages[step_id] = r
        if r["code"] == 500:
            rep.bad(step_id, target, "HTTP 500", r["text"])
            rep.add(step_id, title, target, "FAIL", r["text"], r["seconds"], "сервер ответил 500")
        elif r["code"] == 404:
            rep.add(step_id, title, target, "MISSING", "404", r["seconds"], "экрана нет")
        elif r["code"] != 200:
            rep.add(step_id, title, target, "FAIL", r["text"] or f"HTTP {r['code']}", r["seconds"], f"HTTP {r['code']}")
        else:
            st, ev, note = check(r)
            rep.add(step_id, title, target, st, ev, r["seconds"], note)
        return r

    # 1. каталог
    t1 = f"{WB}?w.fn=catalog"

    def catalog_ok(r):
        n = len({int(i) for i in re.findall(r"wbcat:series\.items\.(\d+)\.", r["html"])})
        has = "Мука пшеничная первого сорта" in r["text"] and "Хлеб пшеничный из муки 1-го сорта" in r["text"]
        return ("PASS" if n == 42 and has else "FAIL"), f"рядов: {n}; ряды пары на странице: {'да' if has else 'нет'}", None
    r1 = fetch("chain_catalog", "1. Каталог: выбор реальных данных", t1, catalog_ok)

    # 2. обзор всех пар (F3): вход в скрининг и расследование идёт отсюда
    t2 = f"{WB}?w.fn=overview"
    transitions.append(transition("chain_catalog", "chain_overview", r1["html"], "overview", []))
    transitions[-1].update(linked=any("w.fn=overview" in h for h in link_targets(r1["html"])))
    if transitions[-1]["linked"]:
        transitions[-1].pop("reason", None)
        transitions[-1]["link"] = next(h for h in link_targets(r1["html"]) if "w.fn=overview" in h)[:SNIPPET]

    def overview_ok(r):
        rows = len({int(i) for i in re.findall(r"wbovr:rows\.(\d+)\.", r["html"])})
        has = find_anchor(r["html"], "Подробно", [f"w.in={P['in']}", f"w.out={P['out']}"]) and \
            find_anchor(r["html"], "Исследовать эту пару", [f"w.pair={P['pair']}"])
        return ("PASS" if rows == 17 and has else "FAIL"), f"строк {rows}; ссылки для пары {P['pair']}: {'есть' if has else 'нет'}", None
    r2 = fetch("chain_overview", "2. F3 обзор всех пар каталога", t2, overview_ok)

    # 3. скрининг пары: переход по ссылке «Подробно» из обзора
    link_screen = find_anchor(r2["html"], "Подробно", [f"w.in={P['in']}", f"w.out={P['out']}"])
    t3 = link_screen or f"{WB}?w.fn=screen&w.in={P['in']}&w.out={P['out']}"
    transitions.append({"from": "chain_overview", "to": "chain_screen", "linked": bool(link_screen),
                        **({"link": link_screen[:SNIPPET]} if link_screen else
                           {"reason": "переход не связан: в обзоре нет ссылки «Подробно» для выбранной пары"})})
    wnd = re.search(r"w\.from=(\d{4}-\d{2}).*?w\.to=(\d{4}-\d{2})", t3)
    fn_screen = fn_call("screen", {"from": wnd.group(1) if wnd else None, "to": wnd.group(2) if wnd else None}) if fn_call else {}

    def screen_ok(r):
        t = r["text"]
        if "Скрининг пары модуль в разработке" in t:
            return "MISSING", "F3 в меню: модуль в разработке", None
        m = find(t, r"status\s+(signal|no_signal|refused)\b")
        if not m:
            return "FAIL", snippet(t, 0), "статус скрининга не найден"
        ev = f"страница {m.group(1)}; функция {fn_screen.get('status')}"
        if fn_screen.get("status") and fn_screen["status"] != m.group(1):
            rep.bad("chain_screen", t3, "расхождение статуса страницы и функции", ev)
            return "FAIL", ev, "страница и функция расходятся"
        return ("PASS" if m.group(1) == "signal" else "FAIL"), ev, None if m.group(1) == "signal" else "ожидается signal"
    r3s = fetch("chain_screen", "3. F3 скрининг пары по ссылке «Подробно» из обзора", t3, screen_ok)

    # 3б. расследование: переход по ссылке «Исследовать эту пару» из обзора
    link_inv = find_anchor(r2["html"], "Исследовать эту пару", [f"w.pair={P['pair']}"])
    t3b = link_inv or f"{WB}?w.fn=inv&w.pair={P['pair']}&w.len=12&w.end={P['end']}"
    transitions.append({"from": "chain_overview", "to": "chain_inv", "linked": bool(link_inv),
                        **({"link": link_inv[:SNIPPET]} if link_inv else
                           {"reason": "переход не связан: в обзоре нет ссылки «Исследовать эту пару» для выбранной пары"})})
    end = (re.search(r"w\.end=(\d{4}-\d{2})", t3b) or [None, P["end"]])[1]
    start = None

    def inv_ok(r):
        t = r["text"]
        m = find(t, r"(ОТКАЗ|ПОДТВЕРЖД\w*|ОПРОВЕРГ\w*|ВЕРДИКТ)\s*[:\s]")
        w = find(t, r"(\d{4}-\d{2}) — (\d{4}-\d{2})")
        if not m:
            return "FAIL", snippet(t, 0), "блока вердикта или отказа нет"
        if not w or w.group(2) != end:
            return "FAIL", snippet(t, m.start(), 0), "конец окна страницы не совпадает с концом окна скрининга"
        sw = wnd.group(2) if wnd else None
        note = None if sw == end else f"конец окна скрининга {sw}, расследования {end}"
        return "PASS", f"окно {w.group(1)} — {w.group(2)}; " + snippet(t, m.start(), 0)[:130], note
    r3 = fetch("chain_inv", "3б. F4 расследование той же пары по ссылке «Исследовать эту пару»", t3b, inv_ok)
    P = {**P, "end": end}

    # 4. введённые числа
    t4 = t3b + "&w.volume=1&w.volume0=1200&w.volume1=1100&w.margin=1&w.margin0=0.2&w.margin1=0.3"
    has_form = bool(re.search(r'data-param="w\.volume0?"|name="w\.volume0"', r3["html"]))
    transitions.append({"from": "chain_inv", "to": "chain_inv_numbers", "linked": has_form,
                        **({"link": "отметка «объём продаж» и поля чисел на этой же странице"} if has_form else
                           {"reason": "переход не связан: на странице расследования нет полей ввода чисел"})})

    def numbers_ok(r):
        t = re.sub(r"(?<=\d)[\s\u00a0\u202f](?=\d)", "", r["text"])
        shown = [("1200", "1200" in t), ("1100", "1100" in t), ("0,2", bool(re.search(r"0[.,]2\b", t))),
                 ("0,3", bool(re.search(r"0[.,]3\b", t))), ("8,33", bool(re.search(r"8[.,]33", t)))]
        ev = f"числа специалиста на странице: {sum(1 for _, v in shown if v)} из {len(shown)}"
        if not all(v for _, v in shown):
            rep.bad("chain_inv_numbers", t4, "числа специалиста не показаны на странице", ev + "; нет: " + ", ".join(k for k, v in shown if not v))
            return "FAIL", "числа специалиста не видны: " + ev, "entered_changes не показан"
        return "PASS", ev, None
    r4 = fetch("chain_inv_numbers", "4. F4 с введёнными volume и margin: числа видны", t4, numbers_ok)

    # 5. утверждение: по ссылке «Проверить утверждение по этой паре» со страницы F4, текст вводится в поле
    cl = probe.get("claim") or {}
    link_claim = find_anchor(r4["html"], "Проверить утверждение по этой паре", ["w.fn=claim"])
    transitions.append({"from": "chain_inv_numbers", "to": "chain_claim", "linked": bool(link_claim),
                        **({"link": link_claim[:SNIPPET]} if link_claim else
                           {"reason": "переход не связан: на странице F4 нет ссылки «Проверить утверждение по этой паре»"})})
    from urllib.parse import urlencode
    base = link_claim or f"{WB}?w.fn=claim"
    page0 = c.get(base)
    text_input = page0["code"] == 200 and "w.c.text" in page0["html"]
    if text_input:
        t5 = base + "&" + urlencode({"w.c.text": cl.get("text", ""), "w.c.tl": "ru"})
        how = "текстом"
    else:
        t5 = base + "&" + urlencode({f"w.c.{k}": str(v) for k, v in (cl.get("fields") or {}).items()})
        how = "полями из разбора (поля ввода текста на форме нет)"

    def claim_ok(r):
        m = find(r["text"], r"статус модуля:\s*(\w+)")
        if not m:
            return "FAIL", snippet(r["text"], 0), "статус проверки утверждения не найден"
        ev = f"{how}; страница {m.group(1)}; функция {cl.get('verdict_status')}"
        if not text_input:
            return "FAIL", ev, "на форме нет поля ввода текста"
        if cl.get("verdict_status") and m.group(1) != cl["verdict_status"]:
            rep.bad("chain_claim", t5, "расхождение статуса страницы и функции", ev)
            return "FAIL", ev, "страница и функция расходятся"
        return "PASS", ev, None
    r5 = fetch("chain_claim", "5. F5 утверждение: " + how, t5, claim_ok)

    # 5б. F6 с журналом из списка (w.d.journal) → в дело
    t6 = f"{WB}?w.fn=det&w.d.ex=supported&w.d.journal=detector_supported"
    # F6 - отдельная ветвь от меню функций, а не шаг расследования цены: это не переход цепочки
    menu_det = bool(re.search(r'data-param="w\.fn"[^>]*data-v="det"|data-v="det"[^>]*data-param="w\.fn"', pages["chain_claim"]["html"]))
    transitions.append({"from": "menu", "to": "chain_det", "linked": menu_det, "branch": True,
                        **({"link": "пункт меню F6"} if menu_det else {"reason": "в меню нет пункта F6"})})

    def det_ok(r):
        m = find(r["text"], r"status\s+(\w+)\s+definite\s+(да|нет)")
        if not m:
            return "FAIL", snippet(r["text"], 0), "статус заявления о детекторе не найден"
        return ("PASS" if m.group(1) == "supported_within_limits" else "FAIL"), f"журнал detector_supported: {m.group(1)}, определённый: {m.group(2)}", None
    fetch("chain_det", "5б. F6 с журналом detector_supported: определённый вердикт", t6, det_ok)

    # 6. дело: «Добавить в дело» на страницах F3, F4 (с числами) и F5 по ссылкам, затем страница дела
    fl = case_flow(c, [("chain_screen", CASE_FNS[0], pages["chain_screen"]), ("chain_inv_numbers", CASE_FNS[1], pages["chain_inv_numbers"]),
                       ("chain_claim", CASE_FNS[2], pages["chain_claim"]),
                       ("chain_det", "blindspot_live.check", pages["chain_det"])])
    for src, dst in (("chain_screen", "chain_case"), ("chain_inv_numbers", "chain_case"), ("chain_claim", "chain_case"),
                     ("chain_det", "chain_case")):
        lk = fl["links"].get(src)
        transitions.append({"from": src, "to": dst, "linked": bool(lk),
                            **({"link": lk[:SNIPPET]} if lk else {"reason": "переход не связан: нет ссылки «Добавить в дело»"})})
    case_problems, save_problems = fl["case_problems"], fl["save_problems"]
    cp = fl["case"]
    if cp is None or cp["code"] != 200:
        rep.add("chain_case", "6. F7 дело: «Добавить в дело» на шагах цепочки", f"{WB}?w.fn=case", "FAIL",
                "; ".join(case_problems + save_problems)[:SNIPPET] or "страница дела не открылась", fl["seconds"])
    else:
        rep.add("chain_case", "6. F7 дело: «Добавить в дело» на шагах цепочки", f"{WB}?w.fn=case", "FAIL" if case_problems else "PASS",
                ("; ".join(case_problems) if case_problems else f"в деле функции: {', '.join(CASE_FNS)}")[:SNIPPET], fl["seconds"])
    if fl["json"] is None:
        rep.add("chain_save", "7. Выгрузка дела: /case.html и /case.json, шаги и content_hash = страницам", "/case.json", "FAIL",
                "; ".join(save_problems + case_problems)[:SNIPPET] or "выгрузка не получена", 0.0)
    else:
        rep.add("chain_save", "7. Выгрузка дела: /case.html и /case.json, шаги и content_hash = страницам", "/case.json; /case.html",
                "FAIL" if save_problems else "PASS",
                ("; ".join(save_problems) if save_problems else
                 f"в JSON {len(fl['json'].get('steps') or [])} шага в порядке цепочки, хеши совпали со страницами; в HTML нет внешних ресурсов")[:SNIPPET], 0.0)
    for prob in save_problems:
        if "не показан на странице шага" in prob or "не совпадают" in prob:
            rep.bad("chain_save", "/case.json", "расхождение дела и страниц шагов", prob)
    for side in ("json_link", "html_link"):
        lk = fl.get(side)
        transitions.append({"from": "chain_case", "to": "chain_save_" + side[:-5], "linked": bool(lk),
                            **({"link": lk} if lk else {"reason": "переход не связан: на странице дела нет ссылки на выгрузку"})})


def clean_inner(a) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import clean_run as cr
    clone, py, env = Path(a.clone), a.venv_python, cr.clean_env(Path(a.home))
    cr.loopback_up()
    rep, transitions = Report(), []
    net = "?"
    sock = socket.socket()
    try:
        sock.settimeout(1)
        sock.connect(("93.184.216.34", 80))
        net = "внешний адрес доступен: изоляция не сработала"
    except OSError:
        net = "внешний адрес недоступен"
    finally:
        sock.close()
    rep.add("no_network", "Сеть отключена (unshare -n)", "93.184.216.34:80", "PASS" if net.endswith("недоступен") else "FAIL", net, 0.0)
    probe = {}
    p = subprocess.run([py, "-c", CHAIN_PROBE], cwd=clone, env=env, capture_output=True, text=True, timeout=600)
    try:
        probe = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        probe = {}
    help_p = subprocess.run([py, "-m", "mc_demo.serve", "--help"], cwd=clone, env=env, capture_output=True, text=True)
    flags = ["--quiet"] + (["--journal", str(Path(a.home) / "runs.jsonl")] if "--journal" in help_p.stdout else
                           (["--no-journal"] if "--no-journal" in help_p.stdout else []))
    port = free_port()
    log = tempfile.TemporaryFile("w+")
    srv = subprocess.Popen([py, "-m", "mc_demo.serve", "--port", str(port), *flags], cwd=clone, env=env, stdout=log, stderr=log)
    t0 = time.time()
    try:
        c = Client(port)
        up = False
        while time.time() - t0 < STARTUP_SECONDS and srv.poll() is None:
            if c.get("/health")["code"] == 200:
                up = True
                break
            time.sleep(0.3)
        rep.add("serve", "Сервер из клона отвечает на /health", "/health", "PASS" if up else "FAIL", f"{round(time.time() - t0, 2)} с", 0.0)
        if up:
            def fn_call(kind, args):
                code = ("import json\nfrom mc_mvp import screening_live as sl\n"
                        f"r = sl.run('flour_first', 'bread_first', {args.get('from')!r}, {args.get('to')!r}) if {args.get('from')!r} else "
                        "sl.run('flour_first', 'bread_first', '2021-01', '2026-10')\nprint(json.dumps({'status': r.get('status')}))")
                q = subprocess.run([py, "-c", code], cwd=clone, env=env, capture_output=True, text=True, timeout=300)
                try:
                    return json.loads(q.stdout.strip().splitlines()[-1])
                except (ValueError, IndexError):
                    return {}
            chain(c, probe, rep, transitions, fn_call)
            semantic_checks(c, rep)
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
        log.seek(0)
        server_log = log.read()
        log.close()
    for line in server_log.splitlines():
        if "сбой при обработке" in line or "Traceback" in line:
            rep.bad("server_log", "-", "сбой в журнале сервера", re.sub(r"/[^\s'\"]+", "<путь>", line))
    Path(a.inner_out).write_text(json.dumps({"steps": rep.steps, "transitions": transitions, "incompatibilities": rep.incompat,
                                             "server_flags": flags, "function_probe": probe}, ensure_ascii=False), encoding="utf-8")
    return 0


def clean_outer(a) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import clean_run as cr
    wheels = Path(a.wheels) if a.wheels else cr.DEFAULT_WHEELS
    repo = str(Path(a.repo).resolve())
    tmp = Path(tempfile.mkdtemp(prefix="mc_e2e_clean_"))
    home = tmp / "home"
    home.mkdir()
    env = cr.clean_env(home)
    steps, doc = [], {"kind": "mvp_e2e_clean", "repo": Path(repo).name}
    t0 = time.time()
    head = "unknown"
    try:
        clone = tmp / "clone"
        p, sec = cr.sh(["git", "clone", "--quiet", repo, str(clone)], env={**env, "GIT_CONFIG_NOSYSTEM": "1"})
        steps.append({"id": "git_clone", "status": "PASS" if p.returncode == 0 else "FAIL", "seconds": sec, "evidence": p.stderr[:SNIPPET]})
        if p.returncode == 0:
            head = subprocess.run(["git", "-C", str(clone), "rev-parse", "--short=8", "HEAD"], capture_output=True, text=True).stdout.strip()
            doc["head"] = head
            doc["branch"] = subprocess.run(["git", "-C", str(clone), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
            venv = tmp / "venv"
            p, sec = cr.sh([sys.executable, "-m", "venv", str(venv)], env=env)
            steps.append({"id": "venv", "status": "PASS" if p.returncode == 0 else "FAIL", "seconds": sec, "evidence": p.stderr[:SNIPPET]})
            py = str(venv / "bin" / "python")
            if p.returncode == 0 and wheels.is_dir():
                p, sec = cr.sh([py, "-m", "pip", "install", "--quiet", "--no-index", "--find-links", str(wheels), *cr.PIP_REQUIREMENTS], env=env)
                steps.append({"id": "pip_offline", "status": "PASS" if p.returncode == 0 else "FAIL", "seconds": sec,
                              "evidence": p.stderr[:SNIPPET]})
                if p.returncode == 0:
                    inner_out = tmp / "inner.json"
                    tail = [sys.executable, str(Path(__file__).resolve()), "--clean-inner", "--clone", str(clone), "--venv-python", py,
                            "--home", str(home), "--inner-out", str(inner_out)]
                    for prefix in (["unshare", "-n"], ["unshare", "-rn"]):
                        p, sec = cr.sh([*prefix, *tail], env=env, timeout=900)
                        if inner_out.exists():
                            doc["isolation"] = " ".join(prefix)
                            break
                    if inner_out.exists():
                        data = json.loads(inner_out.read_text(encoding="utf-8"))
                        steps.extend(data["steps"])
                        doc.update(transitions=data["transitions"], incompatibilities=data["incompatibilities"],
                                   server_flags=data["server_flags"], function_probe=data["function_probe"])
                    else:
                        steps.append({"id": "inner", "status": "FAIL", "seconds": sec, "evidence": (p.stderr or p.stdout)[:SNIPPET]})
            elif p.returncode == 0:
                steps.append({"id": "pip_offline", "status": "FAIL", "seconds": 0, "evidence": "каталог офлайн-колёс не найден: --wheels или $WHEELS"})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    counts = {k: sum(1 for s in steps if s["status"] == k) for k in ("PASS", "FAIL", "MISSING")}
    unlinked = [t for t in doc.get("transitions", []) if not t["linked"]]
    doc.update(steps=steps, counts=counts, total_seconds=round(time.time() - t0, 2), unlinked_transitions=len(unlinked))
    doc.setdefault("transitions", [])
    doc.setdefault("incompatibilities", [])
    out = Path(a.out) if a.out else HERE / "evidence" / "mvp" / "integration"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"e2e_clean_{head}.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for s in steps:
        print(f"{s['status']:8} {s['id']:20} {s.get('seconds', 0):7.2f}s  {s.get('title', '')}")
    for t in doc["transitions"]:
        print(f"ПЕРЕХОД {t['from']} -> {t['to']}: {'связан' if t['linked'] else t['reason']}")
    for i in doc["incompatibilities"]:
        print(f"НЕСОВМЕСТИМОСТЬ {i['step']}: {i['what']}")
    print(f"{doc['repo']}@{head}: {counts}; несвязанных переходов {len(unlinked)}; {path.name}")
    return 0 if not counts["FAIL"] and not counts["MISSING"] and not unlinked and not doc["incompatibilities"] else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo", nargs="?")
    ap.add_argument("--out", default=None)
    ap.add_argument("--clean", action="store_true", help="свежий клон, офлайн-окружение, сеть отключена, связная цепочка шагов")
    ap.add_argument("--wheels", help="каталог офлайн-колёс (иначе $WHEELS или каталог clean_run)")
    ap.add_argument("--clean-inner", action="store_true")
    for n in ("clone", "venv-python", "home", "inner-out"):
        ap.add_argument(f"--{n}")
    args = ap.parse_args(argv)
    if args.clean_inner:
        return clean_inner(args)
    if not args.repo:
        ap.error("нужен каталог репозитория")
    if args.clean:
        return clean_outer(args)
    args.out = args.out or str(HERE / "evidence" / "mvp" / "integration")
    repo = Path(args.repo).resolve()
    if not (repo / "mc_demo" / "serve.py").is_file():
        print("в каталоге нет mc_demo/serve.py", file=sys.stderr)
        return 2
    head, branch = read_head(repo)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    probe = {}
    try:
        r = subprocess.run([sys.executable, "-c", PROBE], cwd=repo, env=env, capture_output=True, text=True, timeout=600)
        probe = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        probe = {}
    rep = Report()
    t_start = time.perf_counter()
    server, server_log, up, c = None, "", False, None
    jfile = Path(tempfile.mkdtemp(prefix="mc_e2e_j_")) / "runs.jsonl"
    attempts = [(["--quiet", "--journal", str(jfile)], "journal"), (["--no-journal", "--quiet"], "no-journal"), (["--quiet"], "plain")]
    for flags, kind in attempts:
        port = free_port()
        log = tempfile.TemporaryFile("w+")
        server = subprocess.Popen([sys.executable, "-m", "mc_demo.serve", "--port", str(port), *flags],
                                  cwd=repo, env=env, stdout=log, stderr=log)
        try:
            c = Client(port)
            c.repo = repo
            deadline = time.time() + STARTUP_SECONDS
            while time.time() < deadline and server.poll() is None:
                if c.get("/health")["code"] == 200:
                    up = True
                    break
                time.sleep(0.5)
            if up:
                run_steps(c, probe, rep)
                semantic_checks(c, rep)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
            log.seek(0)
            server_log = log.read()
            log.close()
        if up:
            if kind != "journal":
                rep.bad("health", "python -m mc_demo.serve --journal", "сервер не принимает --journal: дело F7 недоступно",
                        "unrecognized arguments: --journal")
            break
        if "unrecognized arguments" in server_log and kind != "plain":
            continue
        break
    shutil.rmtree(jfile.parent, ignore_errors=True)
    if not up:
        tail = re.sub(r"\s+", " ", server_log)[-SNIPPET:]
        rep.add("health", "Сервер отвечает", "/health", "FAIL", tail or "сервер не поднялся", 0.0)
        rep.bad("health", "/health", "сервер не поднялся", tail)
    for line in server_log.splitlines():
        if "сбой при обработке" in line or "Traceback" in line:
            rep.bad("server_log", "-", "сбой в журнале сервера", re.sub(r"/[^\s'\"]+", "<путь>", line))
    counts = {s: sum(1 for x in rep.steps if x["status"] == s) for s in ("PASS", "FAIL", "MISSING")}
    doc = {"kind": "mvp_e2e_scenario", "repo": repo.name, "branch": branch, "head": head,
           "server_stopped": server.poll() is not None, "total_seconds": round(time.perf_counter() - t_start, 2),
           "counts": counts, "steps": rep.steps, "incompatibilities": rep.incompat,
           "function_probe": probe}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"e2e_{head}.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for s in rep.steps:
        print(f"{s['status']:8} {s['id']:20} {s['seconds']:6.2f}s  {s['title']}")
    for i in rep.incompat:
        print(f"НЕСОВМЕСТИМОСТЬ {i['step']} {i['address']}: {i['what']}")
    print(f"{repo.name}@{head}: {counts}; {path.name}")
    if not rep.steps or (rep.steps[0]["status"] == "FAIL" and rep.steps[0]["id"] == "health"):
        return 2
    return 1 if counts["FAIL"] or rep.incompat else 0


if __name__ == "__main__":
    raise SystemExit(main())
