"""Проверка рабочего места: числа экранов сходятся с источниками, внешних адресов нет, белый список держится.

    python -m mc_demo.check --out evidence/w6/demo_check.json           # всё, включая все варианты пересчёта
    python -m mc_demo.check --sample 12 --out /tmp/demo_check.json      # каждый двенадцатый вариант

Проверка фрагмента не доверяет тому, что его построило: она сама читает пакет, плоские файлы и JSON-файлы
и для каждого числа на экране находит значение по идентификатору источника.

  число из пакета   obs_x, calc_x, calc_x:параметр          mc_report.trace_check.record_value
  число из файла    csv:<index|prices>:<строка>:<номер столбца>   ячейка файла, прочитанная заново
  число из JSON     json:<w2|w2d|w2r|w3|case-имя>:<путь>    значение по пути в файле, прочитанном заново

Цифра вне размеченного числа, кода, даты, обозначения или номера шага — нарушение. Код обязан быть известной
строкой: идентификатором пакета, источником, именем файла, хешем файла, названием из плоского файла.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import html
import itertools
import json
import re
import sys
import threading
from collections import Counter
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from mc_ai.screen import ScreenError
from mc_contracts.hashing import content_hash
from mc_mvp import evidence_view
from mc_mvp.provenance import sha256_obj
from mc_model.declared import VERSION as MODEL_VERSION
from mc_report.report import View
from mc_report.trace_check import (PLAIN_NUMBER, agrees, date_strings, identifier_strings, record_value, scan_html)

from . import DEMO_VERSION
from . import signals as signal_files
from .cases import MEASUREMENT_IDS, Rejected
from .i18n import LANGS, S
from .pipeline import STATIC_INPUTS, run_variant
from .real import OBSERVATIONS, PAIRS, REAL_ID, WINDOWS
from .serve import HOST, make_server, respond
from .views import FINAL_DECISION_FILE, FINAL_REPORT_FILE, MODEL_FILE, QUALITY_FILE, SCREENS, State, parse

# Единственное разрешённое url(...) — шрифт страницы с этого же сервера: путь /static/fonts/<имя>.woff2 без кавычек,
# без подкаталогов и «..» (сервер отдаёт только файлы из своего списка, см. mc_demo.serve.font_file).
EXTERNAL = re.compile(
    r"(?i)(?:(?<![a-z])(?:https?|ftp|wss?|file|data):|//[a-z0-9\[]|@import|url\s*\((?!/static/fonts/[a-z0-9-]+\.woff2\))"
    r"|<link\b|<iframe\b|<img\b|<object\b|<embed\b"
    r"|<base\b|<audio\b|<video\b|<source\b|<form\b|srcset|xlink:href|<script[^>]*\bsrc\b|(?<![-\w])src\s*=|\bimport\s*\()")
BANNED_TEXT = ("Generated with " + "Claude Code",)   # строка собирается из частей: целиком её в репозитории нет
SCRIPT_RE = re.compile(r"(?s)<script\b[^>]*>.*?</script>")
FIXED_CODES = {"mc_contracts.validate", "mc_verify.check", "mc_data/INDEX.md", REAL_ID, MODEL_VERSION}
NUMBER_CELL = re.compile(r"-?\d+(?:\.\d+)?")


CODE_RE = re.compile(r"(?s)(<code\b[^>]*>).*?(</code>)")


# Quote of a document (mc_ai, EV "check documents" screen): the element carries the sha256 of the document text and
# the place of the fragment; digits inside are allowed only when the shown text is the document text at that place.
QUOTE_RE = re.compile(r'(?s)<(span|q|blockquote|pre)\b([^>]*\bclass="(?:[^"]*\s)?quote(?:\s[^"]*)?"[^>]*)>(.*?)</\1>')
QUOTE_ATTR = re.compile(r'\b(data-doc|data-at|data-len)="([^"]*)"')


def check_quotes(text: str, documents: dict[str, str]) -> tuple[str, list[str]]:
    """Check every quote element against the document text; return the text with quote contents removed and problems.

    `documents` maps the sha256 of a document text to the text, read from disk by the check itself.
    """
    problems: list[str] = []

    def one(m: re.Match[str]) -> str:
        attrs = dict(QUOTE_ATTR.findall(m.group(2)))
        inner = m.group(3)
        shown = html.unescape(inner)
        doc, at, size = attrs.get("data-doc", ""), attrs.get("data-at", ""), attrs.get("data-len", "")
        if "<" in inner:
            problems.append(f"в цитате разметка: {shown[:60]!r}")
        elif not (re.fullmatch(r"[0-9a-f]{64}", doc) and at.isdigit() and size.isdigit()):
            problems.append(f"цитата без атрибутов документа и позиции: {shown[:60]!r}")
        elif doc not in documents:
            problems.append(f"цитата из неизвестного документа {doc[:12]}: {shown[:60]!r}")
        elif documents[doc][int(at):int(at) + int(size)] != shown or len(shown) != int(size):
            problems.append(f"цитата не совпадает с документом {doc[:12]} в позиции {at}+{size}: {shown[:60]!r}")
        return f"<{m.group(1)}{m.group(2)}></{m.group(1)}>"

    return QUOTE_RE.sub(one, text), problems


def document_texts(state: State) -> dict[str, str]:
    """Texts of the documents of the operator's inbox, read and extracted again: {sha256 of the text: text}."""
    out: dict[str, str] = {}
    inbox = getattr(state, "ai_inbox", None)
    if inbox is None:
        return out
    for f in inbox.files():
        try:
            doc = inbox.read(f)
        except ScreenError:
            continue
        out[hashlib.sha256(doc["text"].encode("utf-8")).hexdigest()] = doc["text"]
    return out



def external_addresses(text: str) -> list[str]:
    """Места, где страница могла бы обратиться вовне: адреса, внешние ресурсы, формы.

    Текст внутри элементов code не просматривается: это дословные строки записей (например, адрес источника в
    наблюдении W1), они ничего не загружают и сверяются с записями отдельно, как известные строки."""
    return sorted({m.group(0) for m in EXTERNAL.finditer(CODE_RE.sub(r"\1\2", text))})


def keys(x) -> set[str]:
    """Имена полей JSON-документа на любой глубине: ими подписаны столбцы таблиц, построенных по файлу."""
    if isinstance(x, dict):
        return set(x) | (set().union(*(keys(v) for v in x.values())) if x else set())
    if isinstance(x, list):
        return set().union(*(keys(v) for v in x)) if x else set()
    return set()


def strings(x) -> set[str]:
    """Все строковые значения JSON-документа: дословные тексты и названия, которые экран вправе показать."""
    if isinstance(x, str):
        return {x}
    if isinstance(x, dict):
        return set().union(*(strings(v) for v in x.values())) if x else set()
    if isinstance(x, list):
        return set().union(*(strings(v) for v in x)) if x else set()
    return set()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Sources:
    """Источники вне пакета, прочитанные с диска независимо от сервера."""

    def __init__(self, state: State):
        self.codes: set[str] = set(FIXED_CODES) | set(MEASUREMENT_IDS) | set(state.cases)
        self.dates: set[str] = set()
        self.csv: dict[str, tuple[list[str], list[list[str]]]] = {}
        self.texts: dict[str, str] = document_texts(state)   # quotes: document texts by sha256
        self.json: dict[str, object] = {}
        m = state.monitor
        if m is not None:
            for key, f in m.files.items():
                path = f["path"]
                self.codes |= {f["name"], "sha256:" + sha256_file(path)}
                if key in ("index", "prices"):
                    with path.open(encoding="utf-8-sig", newline="") as fh:
                        rows = list(csv.reader(fh))
                    self.csv[key] = (rows[0], rows)
                    self.codes |= set(rows[0])
                    for row in rows[1:]:
                        for cell in row:
                            if not NUMBER_CELL.fullmatch(cell.strip()):
                                self.codes.add(cell)          # названия корзин, товаров, регионов, единиц
                            if re.match(r"\d{4}-\d{2}", cell):
                                self.dates.add(cell[:7])
                elif key in ("declared", "audit"):
                    doc = json.loads(path.read_text(encoding="utf-8"))
                    self.codes |= strings(doc)
                    if key == "audit":
                        self.json["audit"] = doc
                        self.dates |= {x for x in strings(doc.get("grid", {})) if re.fullmatch(r"\d{4}-\d{2}", x)}
            if m.snapshot:
                self.codes.add(m.snapshot)
        for key, rel in (("w2", QUALITY_FILE), ("w3", MODEL_FILE), ("pairs", PAIRS), ("windows", WINDOWS),
                         ("w2d", FINAL_DECISION_FILE), ("w2r", FINAL_REPORT_FILE)):
            path = state.root / rel
            if not path.is_file():
                continue
            self.codes |= {rel, "sha256:" + sha256_file(path)}
            doc = json.loads(path.read_text(encoding="utf-8"))
            self.json[key] = doc
            if key == "w2":   # название и версия набора показываются дословно
                self.codes |= {x for x in (doc.get("design_version"), doc.get("label")) if isinstance(x, str)}
            if key in ("pairs", "windows"):
                self.codes |= strings(doc)   # пометки, названия пар, статусы исходов сводки
            if key == "w2d":   # закрытая оценка: имена критериев, версия протокола, проверяющий — дословно из решения
                self.codes |= strings(doc)
            if key == "w2r":   # метка ядра, ключи слоёв отчёта (noise=0 …) и дата отчёта в записи ДД.ММ.ГГГГ
                self.codes |= {x for x in (doc.get("core", {}).get("tag"), doc.get("protocol", {}).get("version"))
                               if isinstance(x, str)}
                self.codes |= set(doc.get("report_strict", {}))
                day = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(doc.get("date")))
                if day:
                    self.dates.add(f"{day.group(3)}.{day.group(2)}.{day.group(1)}")
        for rel in STATIC_INPUTS:
            path = state.root / rel
            if path.is_file():
                self.codes |= {rel, "sha256:" + sha256_file(path)}
        for claims in state.claims:   # файлы реальных утверждений W4 и реального case W3: имя и хеш показываются на экране
            for src in claims.sources:
                self.codes |= {src["file"], "sha256:" + src["sha256"]}
        # файлы сигналов: те же места, что у сервера; содержимое и хеш читаются и пересчитываются здесь заново
        for i, (path, rel, _) in enumerate(signal_files.discover(state.root, state.signals_path)):
            if not path.is_file():
                continue
            self.codes |= {rel, "sha256:" + sha256_file(path)}
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            self.json[f"sig{i}"] = doc
            self.codes |= strings(doc) | keys(doc)
            try:
                self.codes.add(content_hash(doc))
            except (TypeError, ValueError, AttributeError):
                pass
        path = state.root / OBSERVATIONS
        if path.is_file():   # месяцы наблюдений W1: из них составлен список окон реальных случаев
            for r in json.loads(path.read_text(encoding="utf-8")).get("records", []):
                if r.get("type") == "observation":
                    self.dates.add(r["observed_period"]["start"][:7])
        for case in state.cases.values():
            path = case.folder / "case.json"
            self.json[f"case-{case.id}"] = json.loads(path.read_text(encoding="utf-8"))
            self.codes |= {case.rel, "sha256:" + sha256_file(path)}

    def value(self, tag: str):
        """Значение по идентификатору источника вне пакета: (значение, ошибка)."""
        kind, _, rest = tag.partition(":")
        if kind == "csv":
            key, line, column = (rest.split(":") + ["", ""])[:3]
            if key not in self.csv or not line.isdigit() or not column.isdigit():
                return None, f"{tag}: нет такого файла, строки или столбца"
            header, rows = self.csv[key]
            n, i = int(line), int(column)
            if not 2 <= n <= len(rows) or not 1 <= i <= len(rows[n - 1]):
                return None, f"{tag}: нет такой строки или столбца"
            raw = rows[n - 1][i - 1].strip().replace(" ", "").replace("\u00a0", "")
            if "," in raw and "." not in raw:
                raw = raw.replace(",", ".")   # десятичная запятая, как её принимает чтение мониторинга
            if not NUMBER_CELL.fullmatch(raw):
                return None, f"{tag}: в ячейке не число: {raw!r}"
            return (int(raw) if re.fullmatch(r"-?\d+", raw) else float(raw)), None
        if kind == "json":
            key, _, path = rest.partition(":")
            x = self.json.get(key)
            if x is None:
                return None, f"{tag}: нет такого файла"
            try:
                for part in path.split("."):
                    x = x[int(part)] if isinstance(x, list) else x[part]
            except (KeyError, IndexError, ValueError, TypeError):
                return None, f"{tag}: нет такого пути"
            if isinstance(x, bool) or not isinstance(x, (int, float)):
                return None, f"{tag}: значение не является числом"
            return x, None
        return None, f"{tag}: неизвестный вид источника"

    def json_path(self, text: str) -> bool:
        for doc in self.json.values():
            x = doc
            try:
                for part in text.split("."):
                    x = x[int(part)] if isinstance(x, list) else x[part]
                return True
            except (KeyError, IndexError, ValueError, TypeError):
                continue
        return False


def check_fragment(text: str, bundles: list[dict], sources: Sources) -> dict:
    """Сверяет фрагмент с пакетами и файлами. Если пакетов несколько, число обязано сойтись хотя бы с одним."""
    text, quote_problems = check_quotes(text, sources.texts)
    scan = scan_html(SCRIPT_RE.sub("", text))
    indexes = [{r["id"]: r for r in b["records"]} for b in bundles]
    ids = set().union(*(identifier_strings(b) for b in bundles)) if bundles else set()
    dates = set().union(*(date_strings(b) for b in bundles)) if bundles else set()
    for b in bundles:   # названия товара и источника — дословные строки записей
        ids.add(b["case"]["market_object"]["product"])
        for r in b["records"]:
            if r["type"] == "observation":
                ids |= {r["entity"]["product"], r["source"]["name"], r["source"]["ref"]}
                ids |= {x for x in (r.get("raw_ref") or {}).values() if isinstance(x, str)}
    problems: list[str] = list(quote_problems)
    for n in scan["traced"]:
        tags = [x for x in n["sources"] if x]
        if not tags or not n["shown"]:
            problems.append(f"число без источника: {n['shown']!r}")
            continue
        for tag in tags:
            if tag.startswith(("csv:", "json:")):
                found = [sources.value(tag)]
            else:
                found = [record_value(index, tag) for index in indexes] or [(None, f"{tag}: пакета нет")]
            good = [v for v, err in found if err is None]
            if not good:
                problems.append(f"{n['shown']} [{tag}]: {found[0][1]}")
            elif not any(agrees(n["shown"], n["approx"], v) for v in good):
                problems.append(f"{n['shown']} [{tag}]: на экране не то значение, что в источнике ({good[0]!r})")
    problems += [f"цифры без источника: {x!r}" for x in scan["untraced"]]
    problems += scan["bad"]
    for c in scan["codes"]:
        known = c in ids or c in sources.codes or sources.json_path(c)
        if not known and c.startswith(("csv:", "json:")):
            known = sources.value(c)[1] is None
        if not known and re.fullmatch(r"(?:obs|calc)_[a-z0-9_]+(?::[a-z0-9_]+)?", c):
            known = any(record_value(index, c)[1] is None for index in indexes)
        if not known or PLAIN_NUMBER.fullmatch(c):
            problems.append(f"код не из известных строк: {c!r}")
    problems += [f"дата не из данных: {d!r}" for d in scan["dates"] if d not in dates and d not in sources.dates]
    return {"numbers": len(scan["traced"]), "codes": len(scan["codes"]), "dates": len(scan["dates"]),
            "problems": problems}


def workbench_result(state: State, query: dict[str, str]) -> dict:
    """Результат функции «Рабочего места» для запроса: проверка вызывает ту же функцию mc_mvp сама."""
    from .workbench import compute, parse_form
    return compute(state, parse_form({k: v for k, v in query.items() if k.startswith("w.")}))


DATE_LIKE = re.compile(r"\d{4}-\d{2}(?:-\d{2})?")


def sources_for(state: State, screen: str, query: dict[str, str], sources: Sources) -> Sources:
    """Источники экрана: общие плюс результаты функций «Рабочего места» (json:wb…:путь), полученные заново.
    Строки и имена полей результата — известные коды; строки вида ГГГГ-ММ(-ДД) из результата — известные даты."""
    if screen != "workbench":
        return sources
    docs = workbench_result(state, query)["docs"]
    out = copy.copy(sources)
    out.json = {**sources.json, **docs}
    found = set().union(*(strings(d) | keys(d) for d in docs.values()))
    out.codes = sources.codes | found | {"sha256:" + sha256_obj(d) for d in docs.values()}
    out.dates = sources.dates | {x for x in found if DATE_LIKE.fullmatch(x)}
    return out


def bundles_for(state: State, screen: str, query: dict[str, str]) -> list[dict]:
    """Пакеты, на которых построен экран: проверка получает их сама, тем же путём, что и сервер."""
    _, case, selection, _ = parse(state, query)
    out = []
    if screen == "workbench":
        bundle = workbench_result(state, query)["bundle"]
        out += [bundle] if bundle is not None else []
    if screen in ("monitor", "origin", "home") and state.monitor is not None:
        out.append(state.monitor.handoff)
    if screen in ("investigation", "journal"):
        out.append(run_variant(case, selection).bundle)
    if screen in ("proof", "blindspot", "journal"):
        out.append(state.static.bundle)
    if screen == "proof":
        out += [c.bundle for c in state.claims]
    if screen == "limits":
        out.append(run_variant(case, case.selection({})).bundle)
    return [b for b in out if b is not None]


def all_selections(case) -> list[dict[str, str]]:
    controls = case.controls()
    keys = list(controls)
    return [dict(zip(keys, combo)) for combo in itertools.product(*(controls[k] for k in keys))]


def single_changes(case) -> list[dict[str, str]]:
    """Базовый случай и каждое значение каждого выбора по одному."""
    out = [{}]
    for key, options in case.controls().items():
        out += [{key: o} for o in options[1:]]
    return out


def _outcome(bundle: dict) -> str:
    v = View(bundle)
    return f"{v.live[0]['status'] if v.live else 'нет вердикта'} / {v.stop}"


def check_variants(state: State, step: int = 1) -> dict:
    """Каждый вариант пересчёта даёт пакет, проходящий оба проверяющих; step > 1 — только каждый step-й.
    Синтетические случаи — все сочетания значений; реальные — все полные окна всех объявленных пар."""
    out = {}
    cases = [(c.id, c, all_selections(c)) for c in state.cases.values()]
    if state.real is not None:
        cases.append((REAL_ID, state.real, [{"pair": p, "t1": t1} for p, w in state.real.windows.items() for t1 in w]))
    for case_id, case, every in cases:
        chosen = every[::step]
        failures, statuses = [], Counter()
        for sel in chosen:
            r = run_variant(case, case.selection(sel))
            if not r.ok:
                failures.append({"selection": sel, "stage": r.stage, "error": r.error,
                                 "contracts": r.contracts[:3], "verify": r.verify[:3]})
                continue
            statuses[_outcome(r.bundle)] += 1
        out[case_id] = {"variants_total": len(every), "variants_checked": len(chosen), "step": step,
                        "passed_both_checkers": len(chosen) - len(failures), "failures": failures,
                        "outcomes": dict(sorted(statuses.items()))}
    return out


REJECTED = (
    "/view/investigation?budget=999", "/view/investigation?budget=", "/view/investigation?file=/etc/passwd",
    "/view/investigation?av.msr_retail_price=unavailable", "/view/investigation?av.msr_unknown=available_public",
    "/view/investigation?obs=base&obs=cost_down", "/view/investigation?case=..%2F..%2Fetc",
    "/view/investigation?lang=en", "/view/monitor?product=%2Fetc%2Fpasswd", "/view/investigation?input=%7B%22a%22%3A1%7D",
    "/view/investigation?cmd=rm%20-rf", "/?screen=admin", "/?theme=%3Cscript%3E", "/view/journal?noise=loud",
    "/health?x=y", "/view/investigation?case=conduct&pair=bread_flour1", "/view/investigation?t1=1999-01",
    "/view/investigation?pair=milk_feed&t1=2021-01", "/view/investigation?pair=..%2F..%2Fetc", "/origin?set=w1&id=nope",
    "/origin?set=other&id=x", "/origin?set=w1&id=..%2F..%2Fetc%2Fpasswd", "/origin?set=w1", "/origin?id=x&path=%2Fetc",
    # «Рабочее место»: функция, пара, окно, отметки и числа — только из белого списка и в объявленном формате
    "/view/workbench?w.fn=admin", "/view/workbench?w.pair=..%2F..%2Fetc", "/view/workbench?w.end=1999-01",
    "/view/workbench?w.len=7", "/view/workbench?w.cost=2", "/view/workbench?w.volume0=1200",
    "/view/workbench?w.volume=1&w.volume0=1e5", "/view/workbench?w.volume=1&w.volume0=%3Cscript%3E",
    "/view/workbench?w.margin=1&w.margin0=0,2", "/view/workbench?w.unknown=1", "/view/workbench?w.c.nope=1",
    "/view/workbench?w.d.x=%2Fetc%2Fpasswd", "/view/workbench?w.in=nope", "/view/workbench?w.from=1999-01",
    "/view/workbench?w.pair=milk_feed&w.end=2021-01", "/view/workbench?w.fn=inv&w.fn=status",
    "/view/investigation?w.fn=admin", "/?screen=workbench&w.volume0=5",
    # EV screen: case file, company and claim come from the whitelist only
    "/view/workbench?w.fn=ev&w.e.case=nope", "/view/workbench?w.fn=ev&w.e.case=..%2F..%2Fetc",
    "/view/workbench?w.fn=ev&w.e.co=Z", "/view/workbench?w.fn=ev&w.e.claim=Z-C9",
    "/view/workbench?w.fn=ev&w.e.co=A&w.e.claim=B-C1", "/view/workbench?w.fn=ev&w.e.co=%3Cscript%3E",
    # AI document input: a file name only from the inbox listing, live mode only with the operator flag
    "/view/workbench?w.fn=ai&w.a.doc=..%2F..%2Fetc%2Fpasswd", "/view/workbench?w.fn=ai&w.a.doc=index.json",
    "/view/workbench?w.fn=ai&w.a.doc=A-S1.txt", "/view/workbench?w.fn=ai&w.a.doc=nope.txt",
    "/view/workbench?w.fn=ai&w.a.doc=C%3A%2FWindows%2Fwin.ini", "/view/workbench?w.fn=ai&w.a.mode=live",
    "/view/workbench?w.fn=ai&w.a.mode=auto", "/view/workbench?w.fn=ai&w.a.doc=A-D2.txt&w.a.rej=99",
    "/view/workbench?w.fn=ai&w.a.rej=x", "/view/workbench?w.fn=ai&w.a.ok=yes", "/view/workbench?w.fn=ai&w.a.kind=poem",
    "/view/workbench?w.fn=ai&w.am.text=date%3D1", "/view/workbench?w.fn=ev&w.a.doc=A-D2.txt",
    "/view/workbench?w.fn=ai&w.a.path=%2Fetc",
    # statement -> claims: demo statement from the list, text within the limit, live only with the operator flag
    "/view/workbench?w.fn=ais&w.s.demo=Z-S9", "/view/workbench?w.fn=ais&w.s.demo=..%2FA-S1",
    "/view/workbench?w.fn=ais&w.s.lang=en", "/view/workbench?w.fn=ais&w.s.mode=live",
    "/view/workbench?w.fn=ais&w.s.demo=A-S1&w.s.rej=9", "/view/workbench?w.fn=ais&w.s.ok=yes",
    "/view/workbench?w.fn=ais&w.s.co=Z", "/view/workbench?w.fn=ais&w.s.text=a%01b",
    "/view/workbench?w.fn=ai&w.s.demo=A-S1", "/view/workbench?w.fn=ais&w.s.path=%2Fetc",
)
NOT_FOUND = ("/view/unknown", "/../etc/passwd", "/view/../../etc/passwd", "/demo/cases/conduct/case.json",
             "/view/investigation/extra", "/favicon.ico")


def check_whitelist(state: State) -> dict:
    wrong = [t for t in REJECTED if respond(state, t)[0] != 400]
    wrong += [t for t in NOT_FOUND if respond(state, t)[0] != 404]
    return {"rejected_with_400": len(REJECTED), "not_found_with_404": len(NOT_FOUND), "unexpected": wrong}


def screen_queries(state: State) -> list[tuple[str, dict[str, str]]]:
    """Состояния экранов для сверки чисел: все экраны на двух языках, каждое одиночное изменение синтетического
    случая, первое и последнее окно каждой реальной пары, несколько товаров и блоки «откуда» записей индекса."""
    out = [(screen, {"lang": lang}) for screen in SCREENS for lang in LANGS]
    for case in state.cases.values():
        for sel in single_changes(case):
            out += [("investigation", {"case": case.id, **sel}), ("journal", {"case": case.id, "lang": LANGS[-1], **sel})]
    if state.real is not None:
        for pair, months in state.real.windows.items():
            out += [("investigation", {"pair": pair, "t1": t1}) for t1 in (months[0], months[len(months) // 2])]
            out.append(("investigation", {"pair": pair}))
    out += workbench_queries(state)
    m = state.monitor
    if m is not None:
        out += [("monitor", {"product": x}) for x in m.products[:4]]
        last = max(r["period"] for r in m.index)
        calcs = [r["calc"] for r in m.index if r["period"] == last and r["calc"] and r["calc"] in m.records]
        inputs = [x for c in calcs[:1] for x in m.records[c]["inputs"][:3]]
        out += [("origin", {"set": "w1", "id": x, "lang": lang}) for x in calcs + inputs for lang in LANGS]
    return out


def workbench_queries(state: State) -> list[tuple[str, dict[str, str]]]:
    """Состояния «Рабочего места»: каждая функция на двух языках; расследование — каждая пара (последнее годовое
    окно), каждая длина окна, все сочетания отметок данных, ввод чисел (в том числе с отказом ядра и числом вне
    диапазона)."""
    from .workbench import FNS, LENGTHS, _pairs
    out = [("workbench", {"w.fn": fn, "lang": lang}) for fn in FNS for lang in LANGS]
    out += [("workbench", {"w.pair": pid}) for pid in _pairs()]
    out += [("workbench", {"w.len": x, "lang": "uz"}) for x in LENGTHS]
    for n in range(1, 4):
        for combo in itertools.combinations(("cost", "volume", "margin"), n):
            out.append(("workbench", {f"w.{k}": "1" for k in combo}))
    out += [("workbench", {"w.volume": "1", "w.volume0": "1200", "w.volume1": "1100"}),
            ("workbench", {"w.cost": "1", "w.cost0": "100", "w.cost1": "150", "lang": "uz"}),
            ("workbench", {"w.volume": "1", "w.margin": "1", "w.volume0": "1200", "w.volume1": "1100",
                           "w.margin0": "0.2", "w.margin1": "0.3"}),
            ("workbench", {"w.margin": "1", "w.margin0": "0.2", "w.margin1": "1.5"})]
    out += ev_queries()
    out += ai_queries()
    out += ais_queries()
    return out


def ev_queries() -> list[tuple[str, dict[str, str]]]:
    """EV screen states: every claim of every company of every whitelisted case, in both languages."""
    out = []
    for case in evidence_view.case_files():
        for comp in evidence_view.companies(evidence_view.load(case)):
            out += [("workbench", {"w.fn": "ev", "w.e.case": case.name, "w.e.co": comp["company_id"],
                                   "w.e.claim": claim, "lang": lang}) for claim in comp["claims"] for lang in LANGS]
    return out


def ai_queries() -> list[tuple[str, dict[str, str]]]:
    """AI document input states without the model: every inbox document proposed from the recorded answer and
    confirmed for EV, one specialist rejection and the manual mode, in both languages."""
    out = [("workbench", {"w.fn": "ai", "lang": lang}) for lang in LANGS]
    for name in ("A-D1.txt", "A-D2.txt", "A-D3.txt", "B-D2.txt", "B-D3.txt", "C-D2.txt"):
        for lang in LANGS:
            out += [("workbench", {"w.fn": "ai", "w.a.doc": name, "lang": lang}),
                    ("workbench", {"w.fn": "ai", "w.a.doc": name, "w.a.ok": "1", "lang": lang})]
    out += [("workbench", {"w.fn": "ai", "w.a.doc": "A-D3.txt", "w.a.rej": "0,2", "w.a.ok": "1"}),
            ("workbench", {"w.fn": "ai", "w.a.doc": "A-D2.txt", "w.a.mode": "manual"}),
            ("workbench", {"w.fn": "ai", "w.a.doc": "A-D2.txt", "w.a.mode": "manual",
                           "w.am.text": ("date = 2026-11-06 | Дата составления реестра: 06.11.2026; "
                                         "issuer.type = counterparty")})]
    return out


def ais_queries() -> list[tuple[str, dict[str, str]]]:
    """Statement -> claims without the model: demo statements proposed from the recorded answer and checked,
    one rejection, the rules mode and pasted texts without a record (rule parser), in both languages."""
    out = [("workbench", {"w.fn": "ais", "lang": lang}) for lang in LANGS]
    for sid in ("A-S1", "B-S1", "C-S1"):
        for lang in LANGS:
            out += [("workbench", {"w.fn": "ais", "w.s.demo": sid, "lang": lang}),
                    ("workbench", {"w.fn": "ais", "w.s.demo": sid, "w.s.ok": "1", "lang": lang})]
    out += [("workbench", {"w.fn": "ais", "w.s.demo": "A-S1", "w.s.rej": "2", "w.s.ok": "1"}),
            ("workbench", {"w.fn": "ais", "w.s.demo": "A-S1", "w.s.mode": "rules", "w.s.ok": "1"}),
            ("workbench", {"w.fn": "ais", "w.s.text": "Хлеб подорожал на 5% с сентября 2026 по октябрь 2026",
                           "w.s.co": "C", "w.s.ok": "1"}),
            ("workbench", {"w.fn": "ais", "w.s.text": "Non narxi 2026-yil sentyabrdan oktyabrgacha 3% oshdi",
                           "w.s.lang": "uz", "w.s.ok": "1", "lang": "uz"})]
    return out


def check_screens(state: State, sources: Sources) -> dict:
    results, problems, external = [], [], []
    for screen, query in screen_queries(state):
        path = "/origin" if screen == "origin" else "/view/" + screen
        target = path + "?" + "&".join(f"{k}={v}" for k, v in query.items())
        code, _, body, _ = respond(state, target)
        bundles = bundles_for(state, screen, {} if screen == "origin" else query)
        r = check_fragment(body, bundles, sources_for(state, screen, query, sources))
        results.append({"screen": screen, "query": query, "http": code, "numbers": r["numbers"], "codes": r["codes"],
                        "dates": r["dates"], "problems": len(r["problems"])})
        problems += [f"{target}: {x}" for x in r["problems"]] + ([f"{target}: код ответа {code}"] if code != 200 else [])
        external += [f"{target}: {x}" for x in external_addresses(body)]
    return {"states_checked": len(results), "numbers_checked": sum(x["numbers"] for x in results),
            "problems": problems, "external_addresses": external, "states": results}


def check_page(state: State, sources: Sources) -> dict:
    """Оболочка страницы: без внешних адресов, без цифр вне разметки, без запрещённой строки."""
    out = {"pages": 0, "external_addresses": [], "problems": [], "banned_text": []}
    for lang in LANGS:
        for screen in SCREENS:
            code, _, body, policy = respond(state, f"/?screen={screen}&lang={lang}")
            out["pages"] += 1
            out["external_addresses"] += external_addresses(body)
            out["banned_text"] += [x for x in BANNED_TEXT if x in body]
            r = check_fragment(body, bundles_for(state, screen, {"lang": lang}),
                               sources_for(state, screen, {"lang": lang}, sources))
            out["problems"] += [f"{screen}/{lang}: {x}" for x in r["problems"]]
            if code != 200 or not policy or "default-src 'none'" not in policy:
                out["problems"].append(f"{screen}/{lang}: код {code} или нет политики содержимого")
    return out


def check_i18n() -> dict:
    bad = [k for k, v in S.items() if len(v) != len(LANGS) or not all(isinstance(x, str) and x for x in v)
           or any(ch.isdigit() for x in v for ch in x)]
    return {"keys": len(S), "languages": list(LANGS), "incomplete_or_with_digits": bad,
            "uzbek_needs_native_proofreading": True}


def check_http(state: State) -> dict:
    """Сервер поднимается на 127.0.0.1 и отвечает; запрос вне белого списка и чужой Host отклоняются."""
    server = make_server(state, 0, quiet=True)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    seen = {}
    opener = build_opener(ProxyHandler({}))   # напрямую к 127.0.0.1: переменные окружения с прокси не используются
    try:
        def get(path, host=None, method="GET"):
            req = Request(f"http://{HOST}:{port}{path}", method=method, headers={"Host": host} if host else {})
            try:
                with opener.open(req, timeout=20) as resp:
                    return resp.status, resp.read().decode("utf-8"), dict(resp.headers)
            except HTTPError as exc:
                return exc.code, exc.read().decode("utf-8"), dict(exc.headers)

        seen["page"] = get("/")[0]
        seen["health"] = get("/health")[0]
        code, body, headers = get("/view/investigation")
        seen["view"] = code
        seen["view_has_check_line"] = S["verified"][0] in body
        seen["policy_header"] = headers.get("Content-Security-Policy", "")[:60]
        seen["outside_whitelist"] = get("/view/investigation?t1=1999-01")[0]
        seen["foreign_host"] = get("/", host="example.invalid")[0]
        seen["post"] = get("/view/investigation", method="POST")[0]
        seen["bound_address"] = server.server_address[0]
    finally:
        server.shutdown()
        server.server_close()
    expected = {"page": 200, "health": 200, "view": 200, "view_has_check_line": True, "outside_whitelist": 400,
                "foreign_host": 400, "post": 405, "bound_address": HOST}
    return {"observed": seen, "unexpected": [k for k, v in expected.items() if seen.get(k) != v]}


HOW = {
    "static_bundle": "передачи W3, W4, W5 из handoffs/ собраны сборщиком mc_report.assemble; пакет проверен "
                     "mc_contracts.validate и mc_verify.check",
    "variants": "синтетический случай — каждое сочетание значений из его списков; реальные случаи — каждое полное окно "
                "каждой объявленной пары (вход строит mc_model.real_case.build_case). Ядро mc_core.engine.run_case "
                "запускается заново, сборщик добавляет журнал, пакет проверяют оба проверяющих; записано число "
                "вариантов и исходы, отказы перечислены поимённо",
    "whitelist": "запросы с неизвестным параметром, значением вне списка, повтором параметра, путём, командой и JSON "
                 "обязаны получить код 400; адреса вне двух маршрутов — 404",
    "screens": "каждый экран на двух языках, каждое одиночное изменение синтетического случая, три окна каждой "
               "реальной пары, несколько товаров и блоки «откуда» записей индекса: фрагмент разбирается заново, для "
               "каждого числа по идентификатору источника находится значение в пакете, в передаче W1, в плоском файле "
               "или в JSON-файле (все читаются с диска независимо от сервера) и сравнивается с показанным; цифра вне "
               "размеченного числа, неизвестный код и неизвестная дата — нарушение",
    "page": "полная страница для каждого экрана и языка: поиск внешних адресов и внешних ресурсов по всему тексту, "
            "включая стили и сценарий (разрешён только url(/static/fonts/<имя>.woff2) — шрифт с этого же сервера); "
            "та же сверка чисел; наличие политики содержимого default-src 'none'",
    "i18n": "у каждого ключа словаря есть непустая строка на каждом языке, цифр в строках нет",
    "http": "сервер поднят на 127.0.0.1 на свободном порту; запрошены страница, экран, проверка живости; запрос вне "
            "белого списка, чужой заголовок Host и метод POST обязаны быть отклонены",
    "offline": "отдельный запуск: unshare -n python -m mc_demo.offline — сетевое пространство только с интерфейсом lo; "
               "браузер без графической оболочки открывает страницу, меняет выбор, нажимает на число; числа сверяются "
               "в готовом дереве страницы; снимки в обеих темах на ширине 1280 и 1920, первые экраны — ещё на 1024 "
               "и 390",
}
NOT_VERIFIED = [
    "узбекский перевод не вычитан носителем языка",
    "страница открывалась только в одном браузере без графической оболочки; другие браузеры, настоящий проектор и "
    "читаемость с пяти метров глазами не проверялись",
    "содержательная правильность вердиктов на реальных ценах: проверено, что пакеты проходят оба проверяющих и что "
    "экран показывает записи без искажений; это инженерная проверка, а не подтверждение выводов",
    "тексты пометок реальных случаев и аудита показаны дословно из файлов W0 и W1; их содержание не перепроверялось",
    "блоки «откуда» записей индекса сверены выборочно (расчёты последнего месяца и несколько входов), не все записи",
    "на экранах с двумя пакетами (журнал) число засчитывается, если сошлось хотя бы с одним из пакетов",
    "доступность для программ чтения с экрана не проверялась",
    "поведение при многих одновременных зрителях: запуски ядра выполняются по одному",
]


def run(state: State, step: int = 1, offline: Path | None = None) -> dict:
    sources = Sources(state)
    doc = {
        "demo_version": DEMO_VERSION,
        "command": "python -m mc_demo.check" + (f" --sample {step}" if step > 1 else "")
                   + (f" --offline {offline.as_posix()}" if offline is not None else ""),
        "how": HOW,
        "static_bundle": {"inputs": state.static.sources, "passed_both_checkers": state.static.ok},
        "variants": check_variants(state, step),
        "whitelist": check_whitelist(state),
        "screens": check_screens(state, sources),
        "page": check_page(state, sources),
        "i18n": check_i18n(),
        "http": check_http(state),
    }
    failed = []
    if not state.static.ok:
        failed.append("static_bundle")
    if any(v["failures"] for v in doc["variants"].values()):
        failed.append("variants")
    if doc["whitelist"]["unexpected"]:
        failed.append("whitelist")
    if doc["screens"]["problems"] or doc["screens"]["external_addresses"]:
        failed.append("screens")
    if doc["page"]["problems"] or doc["page"]["external_addresses"] or doc["page"]["banned_text"]:
        failed.append("page")
    if doc["i18n"]["incomplete_or_with_digits"]:
        failed.append("i18n")
    if doc["http"]["unexpected"]:
        failed.append("http")
    if offline is not None and offline.is_file():
        doc["offline"] = json.loads(offline.read_text(encoding="utf-8"))
        if doc["offline"].get("result") != "PASS":
            failed.append("offline")
    else:
        doc["offline"] = {"result": "NOT RUN", "reason": "в этом запуске запись проверки без сети не передана"}
    doc["not_verified"] = NOT_VERIFIED
    doc["failed_checks"] = failed
    doc["result"] = "PASS" if not failed else "FAIL"
    return doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_demo.check")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--sample", type=int, default=1, help="проверять каждый N-й вариант пересчёта (1 — все)")
    ap.add_argument("--offline", type=Path, default=None,
                    help="запись python -m mc_demo.offline: её копия войдёт в итоговую запись")
    args = ap.parse_args(argv)
    try:
        state = State()
    except (OSError, ValueError, Rejected) as exc:
        print(f"FAIL: состояние не загружено: {exc}", file=sys.stderr)
        return 2
    doc = run(state, max(args.sample, 1), args.offline)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    v = doc["variants"]
    print(f"{doc['result']}: вариантов проверено {sum(x['variants_checked'] for x in v.values())}, "
          f"состояний экранов {doc['screens']['states_checked']}, чисел сверено {doc['screens']['numbers_checked']}, "
          f"нарушений {len(doc['screens']['problems']) + len(doc['page']['problems'])}"
          + (f"; не прошли: {', '.join(doc['failed_checks'])}" if doc["failed_checks"] else ""))
    for x in (doc["screens"]["problems"] + doc["page"]["problems"])[:15]:
        print("  " + x[:300])
    return 0 if doc["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
