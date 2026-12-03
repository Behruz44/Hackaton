"""Экран «Рабочее место»: функции специалиста F1–F9 в одном месте — формы, результаты, состояние.

Специалист выбирает функцию слева и заполняет её форму. Все поля формы — GET-параметры с приставкой «w.»; каждое
значение проверяется по белому списку (выбор из каталога, месяц из данных, число в объявленном формате). Значение
вне списка — отказ запроса (400), число вне объявленного диапазона — отказ функции с причиной на экране.

  F4  Расследование — mc_mvp.investigate.run на реальном окне: вердикт замороженного ядра, план «что может помочь»
  F1  Каталог данных — mc_mvp.catalog
  F3  Обзор всех пар — mc_mvp.screening_live.run_all на окне: таблица пар каталога, из строки — ссылки (обычные <a>,
      без сценариев страницы) «Исследовать эту пару» (F4, годовое окно с концом окна обзора) и «Подробно» (F3)
  F3  Скрининг, F5 Утверждение, F6 Заявление о детекторе, F8 Справка экономиста — модули команд; пока модуля нет в
      сборке, на экране видна пометка «модуль в разработке» и объявленный интерфейс
  F9  Состояние — самопроверка при старте, версии, модули, журнал запусков

Каждое число на экране — с источником: запись пакета ядра (obs_, calc_) или путь в результате функции
(json:wb…:путь), который проверка mc_demo.check получает сама тем же вызовом и сверяет.
"""
from __future__ import annotations

import html
import importlib
import json
import re
import subprocess
import threading
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode

from mc_mvp import case_file, claims_text, evidence_view
from mc_mvp import investigate as inv
from mc_mvp import workbench as wb
from mc_mvp.provenance import sha256_obj
from mc_report.assemble import AssemblyError, assemble_docs
from mc_report.doc import Masked
from mc_report.trace_check import PLAIN_NUMBER
from mc_report.report import STATUS_KIND

from . import ai_input, ais_input, inv_view
from .cases import Rejected
from .pipeline import _LOCK, Checked, _check
from .render import (Code, Ctx, Date, Lit, Text, Tid, inline, kv, name, number, p, plaque, section, spans, strong,
                     table, ul)
from .views import DemoView, State, code, record_origin

FNS = ("inv", "catalog", "overview", "screen", "claim", "ev", "ai", "ais", "det", "econ", "case", "demo", "status")
FUNCTION = {"inv": "F4", "catalog": "F1", "overview": "F3", "screen": "F3", "claim": "F5", "ev": "EV", "ai": "AI",
            "ais": "AIS", "det": "F6",
            "econ": "F8", "case": "F7", "demo": "DEMO", "status": "F9"}
# функции, шаги которых можно добавить в дело: экран -> имя функции в mc_mvp.case_file
CASE_FNS = {"screen": "screening_live.run", "inv": "investigate.run", "claim": "claims_live.check",
            "ev": "evidence.check_claim", "det": "blindspot_live.check", "econ": "econ.note"}
STEP_RE = re.compile(r"[1-9]\d{0,5}")
DEMO_STEPS = tuple(str(k) for k in range(1, 7))
INV_LEN = "12"                                        # длина окна F4 по ссылке из обзора (годовое окно)
LENGTHS = ("12", "6", "3", "24")                      # длина окна в месяцах; первое значение — по умолчанию
DATA_KEYS = ("cost", "volume", "margin")
NUM_RE = re.compile(r"-?\d{1,13}(?:\.\d{1,9})?")
INT_RE = re.compile(r"\d{1,12}")
FIELD_RE = re.compile(r"[a-z][a-z0-9_]{0,40}")
FORM_PREFIX = {"claim": "w.c.", "det": "w.d."}
FORM_FUNCTION = {"claim": "F5", "det": "F6"}
SEP = " · "
JOURNAL_DIR = Path(__file__).resolve().parents[1] / "demo" / "journals"   # журналы протокола для F6: белый список файлов
JOURNAL_NAME_RE = re.compile(r"[a-z_]{1,60}")
# пояснения к журналам каталога (без цифр: число в тексте страницы должно иметь источник)
JOURNAL_NOTES = {
    "detector_supported": ("журнал протокола из поставки BLINDSPOT: подтверждение заявления (демонстрация, синтетика); числа формы должны совпасть — выберите пример «Подтверждено по журналу»",
                           "BLINDSPOT yetkazib berishidan protokol jurnali: daʼvoning tasdiqlanishi (namuna, sintetik); shakl sonlari mos kelishi kerak — «Jurnal boʻyicha tasdiqlangan» misolini tanlang"),
    "detector_insufficient": ("журнал протокола из поставки BLINDSPOT: проверка без определённого вердикта (демонстрация, синтетика)",
                              "BLINDSPOT yetkazib berishidan protokol jurnali: aniq xulosasiz tekshiruv (namuna, sintetik)"),
    "forged_sample_replaced": ("ПОДДЕЛЬНЫЙ журнал для показа: запись выборки заменена, цепочка хешей пересчитана; модуль его не подтверждает",
                               "NAMOYISH uchun SOXTA jurnal: tanlanma yozuvi almashtirilgan, xesh zanjiri qayta hisoblangan; modul uni tasdiqlamaydi"),
}
TEXT_MAX = 500                                        # знаков в тексте утверждения (w.c.text)
TEXT_LANGS = ("ru", "uz")
# объявленные значения текстовых полей формы F6 (кроме товара и региона — они из каталога F1)
TEXT_CHOICES = {
    "population": ("записи, не отмеченные детектором, за период проверки", "все записи за период проверки"),
    "stated_by": ("разработчик детектора", "подразделение Комитета", "третья сторона"),
}


# ---------- белые списки ----------

@lru_cache(maxsize=1)
def _pairs() -> dict[str, dict]:
    """Пары расследования, у которых есть хотя бы одно полное годовое окно."""
    return {pid: p for pid, p in inv.pair_registry().items() if inv.windows(pid, 12)}


@lru_cache(maxsize=64)
def _windows(pid: str, months: int) -> tuple[str, ...]:
    return tuple(inv.windows(pid, months))


def investigation_pairs() -> dict[str, dict]:
    """Public name of the F4 pair list (used by the screen layout in inv_view)."""
    return _pairs()


def window_months(pid: str, months: int) -> tuple[str, ...]:
    """Public name of the window end months of a pair (used by the screen layout in inv_view)."""
    return _windows(pid, months)


def dictionary_keys() -> frozenset:
    """Public name of the dictionary key set (used by the screen layout in inv_view)."""
    return _keys()


@lru_cache(maxsize=1)
def _months() -> tuple[str, ...]:
    index, _ = inv._default_observations()
    return tuple(sorted({m for _, m in index}))


@lru_cache(maxsize=1)
def _series() -> tuple[dict, ...]:
    r = wb.call("F1", "list_series")
    items = r.get("items") if r.get("status") == "ok" else None
    return tuple(x for x in (items or []) if isinstance(x, dict) and isinstance(x.get("id"), str))


def _series_months(sid: str) -> set[str]:
    s = next((x for x in _series() if x["id"] == sid), None)
    if s is None:
        return set()
    index, _ = inv._default_observations()
    return {m for (prod, m) in index if prod == s.get("product_ru")}


def _fields(fn: str) -> list[dict]:
    """Поля формы модуля команды (fields()), приведённые к одному виду. Нет модуля — пустой список."""
    mod = wb.module(FORM_FUNCTION[fn])
    if mod is None or not callable(getattr(mod, "fields", None)):
        return []
    try:
        raw = mod.fields()
    except Exception:   # чужой модуль не роняет форму
        return []
    items = raw.get("fields") if isinstance(raw, dict) else raw
    out = []
    for f in items if isinstance(items, list) else []:
        if not isinstance(f, dict):
            continue
        fid = f.get("id") or f.get("name")
        if not isinstance(fid, str) or not FIELD_RE.fullmatch(fid):
            continue
        values = []
        for v in f.get("values") or f.get("choices") or []:
            if isinstance(v, dict) and isinstance(v.get("value"), (str, int, float)) and not isinstance(v.get("value"), bool):
                values.append({"value": str(v["value"]), "ru": str(v.get("label_ru") or v.get("label") or v["value"]),
                               "uz": str(v.get("label_uz") or v.get("label_ru") or v.get("label") or v["value"])})
            elif isinstance(v, str):
                values.append({"value": v, "ru": v, "uz": v})
        out.append({"id": fid, "type": str(f.get("type")), "required": bool(f.get("required")),
                    "ru": str(f.get("label_ru") or fid), "uz": str(f.get("label_uz") or f.get("label_ru") or fid),
                    "hint_ru": f.get("hint_ru") if isinstance(f.get("hint_ru"), str) else None,
                    "hint_uz": f.get("hint_uz") if isinstance(f.get("hint_uz"), str) else None,
                    "values": values})
    return out


def _examples(fn: str) -> dict[str, dict]:
    """Примеры заявлений из описания модуля команды: {id: {"form": значения, "ru": название, "uz": название}}."""
    mod = wb.module(FORM_FUNCTION[fn])
    if mod is None:
        return {}
    try:
        raw = mod.fields().get("examples") if fn == "claim" else (mod.examples() if callable(getattr(mod, "examples", None))
                                                                   else None)
    except Exception:
        return {}
    out = {}
    for e in raw if isinstance(raw, list) else []:
        form = (e.get("form") or e.get("claim")) if isinstance(e, dict) else None
        if isinstance(e.get("id") if isinstance(e, dict) else None, str) and FIELD_RE.fullmatch(e["id"]) \
                and isinstance(form, dict):
            out[e["id"]] = {"form": form, "ru": str(e.get("title_ru") or e["id"]),
                            "uz": str(e.get("title_uz") or e.get("title_ru") or e["id"])}
    return out


def _text_choices(fid: str) -> list[str]:
    """Текстовые поля форм команд заполняются только выбором из этого списка: свободного текста нет."""
    if fid == "product":
        return [x["product_ru"] for x in _series() if isinstance(x.get("product_ru"), str)]
    if fid == "region":
        return sorted({x["region"] for x in _series() if isinstance(x.get("region"), str)})
    return list(TEXT_CHOICES.get(fid, ()))


def _date_options(fid: str) -> list[str]:
    """Даты для поля типа date: первые (или последние для *_end) дни месяцев данных."""
    from mc_model.real_case import _bounds
    return [_bounds(m)[1 if fid.endswith("end") else 0] for m in _months()]


def _field_value(f: dict, raw: str):
    kind = f["type"]
    if kind == "choice" or (f["values"] and kind not in ("number", "integer")):
        if raw not in [v["value"] for v in f["values"]]:
            raise Rejected(f"{f['id']}: значение вне списка")
        return raw
    if kind == "month":
        if raw not in _months():
            raise Rejected(f"{f['id']}: месяц вне данных")
        return raw
    if kind == "date":
        if raw not in _date_options(f["id"]):
            raise Rejected(f"{f['id']}: дата вне списка")
        return raw
    if kind == "number":
        if not NUM_RE.fullmatch(raw):
            raise Rejected(f"{f['id']}: не число")
        return float(raw)
    if kind == "integer":
        if not INT_RE.fullmatch(raw):
            raise Rejected(f"{f['id']}: не целое неотрицательное число")
        return int(raw)
    if kind == "boolean":
        if raw not in ("yes", "no"):
            raise Rejected(f"{f['id']}: ожидается yes или no")
        return raw == "yes"
    if kind == "text" and raw in _text_choices(f["id"]):
        return raw
    raise Rejected(f"{f['id']}: поле этого вида в рабочем месте не заполняется")


def _text_param(q: dict, prefix: str) -> dict | None:
    """w.c.text (до 500 знаков) и w.c.tl (язык текста): белый список, затем разбор правилами claims_text."""
    raw, lang = q.pop(prefix + "text", None), q.pop(prefix + "tl", TEXT_LANGS[0])
    if lang not in TEXT_LANGS:
        raise Rejected(f"{prefix}tl: значение вне объявленного списка")
    if raw is None or raw == "":
        return None
    if len(raw) > TEXT_MAX:
        raise Rejected(f"{prefix}text: не длиннее {TEXT_MAX} знаков")
    if any(ord(c) < 32 or ord(c) == 127 or c in "\u2028\u2029" for c in raw):
        raise Rejected(f"{prefix}text: управляющие знаки не допускаются")
    return {"text": raw, "lang": lang, "parsed": claims_text.parse(raw, lang), "overridden": [],
            "from_form": []}


def _prefill(fields: dict, text: dict) -> dict:
    """Значения формы из разбора текста: только поля формы и только значения из её белого списка."""
    out = {}
    for fid, v in (text["parsed"].get("fields") or {}).items():
        if fid not in fields:
            continue
        raw = v if isinstance(v, str) else (str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
        if raw is None:
            continue
        try:
            out[fid] = _field_value(fields[fid], raw)
        except Rejected:
            continue          # значение разбора вне списка формы (месяц вне данных): поле остаётся пустым
    return out


def claim_from_text(fields: dict, text: dict) -> dict:
    """Поля формы, значения которых разобраны из текста (то, что _prefill подставил бы из него)."""
    return _prefill(fields, text)


def journal_names() -> tuple[str, ...]:
    """Имена журналов протокола из каталога demo/journals: только обычные файлы *.json с именем из строчных латинских
    букв и «_»; ссылки и всё остальное не попадает в белый список. Путь в параметрах запроса не передаётся."""
    try:
        files = sorted(JOURNAL_DIR.iterdir())
    except OSError:
        return ()
    return tuple(f.stem for f in files if f.suffix == ".json" and JOURNAL_NAME_RE.fullmatch(f.stem)
                 and f.is_file() and not f.is_symlink())


@lru_cache(maxsize=8)
def _journal_file(name: str, mtime_ns: int) -> dict:
    return json.loads((JOURNAL_DIR / f"{name}.json").read_text(encoding="utf-8"))


def load_journal(name: str) -> dict:
    """Журнал по имени из белого списка: {frame, log, results}. Имя вне списка — Rejected (400)."""
    if name not in journal_names():
        raise Rejected("w.d.journal: журнала нет в каталоге")
    try:
        doc = _journal_file(name, (JOURNAL_DIR / f"{name}.json").stat().st_mtime_ns)
    except (OSError, ValueError) as exc:
        raise Rejected("w.d.journal: журнал не читается") from exc
    return json.loads(json.dumps(doc))      # копия: кеш не должен меняться вызывающим


def parse_form(query: dict[str, str]) -> dict:
    """Параметры «w.*» из запроса -> форма. Значение вне белого списка — Rejected (код 400)."""
    q = {k: v for k, v in query.items() if k.startswith("w.")}
    fn = q.pop("w.fn", FNS[0])
    if fn not in FNS:
        raise Rejected("w.fn: значение вне объявленного списка")
    pairs = _pairs()
    pair = q.pop("w.pair", next(iter(pairs)))
    if pair not in pairs:
        raise Rejected("w.pair: значение вне объявленного списка")
    length = q.pop("w.len", LENGTHS[0])
    if length not in LENGTHS:
        raise Rejected("w.len: значение вне объявленного списка")
    ends = _windows(pair, int(length))
    end = q.pop("w.end", ends[-1] if ends else "")
    if end not in ends:
        raise Rejected("w.end: значение вне списка полных окон пары")
    have, values, partial = [], {}, []
    for k in DATA_KEYS:
        flag = q.pop(f"w.{k}", "0")
        if flag not in ("0", "1"):
            raise Rejected(f"w.{k}: ожидается 0 или 1")
        got = [q.pop(f"w.{k}{i}", None) for i in (0, 1)]
        if any(x is not None and not NUM_RE.fullmatch(x) for x in got):
            raise Rejected(f"w.{k}0, w.{k}1: ожидается число")
        if any(x is not None for x in got) and flag != "1":
            raise Rejected(f"w.{k}0, w.{k}1: числа без отметки w.{k}=1")
        if flag == "1":
            have.append(k)
            if all(x is not None for x in got):
                values[k] = [float(got[0]), float(got[1])]
            elif any(x is not None for x in got):
                partial.append(k)      # одно число из двух: ядро его не получает, на форме — подсказка
    form = {"fn": fn, "pair": pair, "len": length, "end": end, "have": have, "values": values, "partial": partial}
    series = [s["id"] for s in _series()]
    default_in, default_out = (series[0], series[1]) if len(series) > 1 else ("", "")
    first = next((x for x in inv._config()["pairs"]), None)
    if first is not None and series:   # по умолчанию — первая объявленная пара, если она есть в каталоге
        byname = {s.get("product_ru"): s["id"] for s in _series()}
        default_in, default_out = byname.get(first["input"], default_in), byname.get(first["product"], default_out)
    s_in, s_out = q.pop("w.in", default_in), q.pop("w.out", default_out)
    if series and (s_in not in series or s_out not in series):
        raise Rejected("w.in, w.out: ряда нет в каталоге")
    common = sorted(_series_months(s_in) & _series_months(s_out)) if series else []
    data_months = _months()
    if fn == "overview":   # окно обзора: любые месяцы данных, по умолчанию — все
        s_from, s_to = q.pop("w.from", data_months[0]), q.pop("w.to", data_months[-1])
        if s_from not in data_months or s_to not in data_months or s_from >= s_to:
            raise Rejected("w.from, w.to: месяцы вне данных или начало не раньше конца")
    else:
        # По умолчанию — общие месяцы пары; допустим любой месяц данных: окно обзора переходит в F3 без изменений
        # (у пары с пропусками на краях окна скрининг сам скажет, сколько месяцев пригодно).
        s_from, s_to = q.pop("w.from", common[0] if common else ""), q.pop("w.to", common[-1] if common else "")
        if (s_from or s_to) and (s_from not in data_months or s_to not in data_months or s_from >= s_to):
            raise Rejected("w.from, w.to: месяцы вне данных или начало не раньше конца")
    form.update({"in": s_in, "out": s_out, "from": s_from, "to": s_to, "months": common})
    for f_name, prefix in FORM_PREFIX.items():
        fields = {f["id"]: f for f in _fields(f_name)}
        claim, ex = {}, q.pop(prefix + "ex", None)
        if ex is not None:   # пример модуля команды: значения формы берутся из его описания, не из адреса
            examples = _examples(f_name)
            if ex not in examples:
                raise Rejected(f"{prefix}ex: примера нет в описании модуля")
            claim = dict(examples[ex]["form"])
        form[f_name + "_ex"] = ex
        jname = q.pop(prefix + "journal", None) if f_name == "det" else None
        if jname:      # журнал протокола: только имя из каталога, содержимое читает сервер
            claim["protocol_journal"] = load_journal(jname)
        form[f_name + "_journal"] = jname or None
        text = _text_param(q, prefix) if f_name == "claim" else None
        linked = {}   # значения из ссылки страницы пары (w.c.lk.<поле>): запасные, слабее текста; правка специалиста сильнее текста
        if f_name == "claim":
            for key in [k for k in q if k.startswith(prefix + "lk.")]:
                fid = key[len(prefix + "lk."):]
                if fid not in fields:
                    raise Rejected(f"{key}: поля нет в форме")
                linked[fid] = _field_value(fields[fid], q.pop(key))
        if text is not None and text["parsed"].get("product_named") and "product" not in text["parsed"]["fields"]:
            linked.pop("product", None)   # текст назвал товар, которого нет в каталоге: товар страницы пары не подставляется (T-F5-8)
        claim.update(linked)
        if text is not None:   # текст утверждения: разбор заполняет поля, которые специалист не задал сам
            claim.update(_prefill(fields, text))
            form["claim_text"] = text
        explicit = {}
        for key in [k for k in q if k.startswith(prefix)]:
            fid = key[len(prefix):]
            if fid not in fields:
                raise Rejected(f"{key}: поля нет в форме")
            explicit[fid] = _field_value(fields[fid], q.pop(key))
        claim.update(explicit)
        if text is not None:
            text["claim_values"] = dict(claim)
            text["from_form"] = sorted(k for k in linked if k not in explicit and k not in claim_from_text(fields, text))
            text["overridden"] = sorted(k for k in explicit if k in text["parsed"]["fields"] and
                                        explicit[k] != text["parsed"]["fields"][k])
        form[f_name] = claim
    step = q.pop("w.step", None)   # режим демонстрации: номер шага сценария
    if step is not None and (fn != "demo" or step not in DEMO_STEPS):
        raise Rejected("w.step: номер шага только у демонстрации, от одного до шести")
    form["step"] = int(step) if step is not None else 1
    for k in ("add", "drop"):   # дело: номер шага текущей работы (существование проверяет compute)
        v = q.pop(f"w.{k}", None)
        if v is not None and (fn != "case" or not STEP_RE.fullmatch(v)):
            raise Rejected(f"w.{k}: номер шага дела только на странице дела")
        form[k] = int(v) if v is not None else None
    ev_q = {k: q.pop(k, None) for k in ("w.e.case", "w.e.co", "w.e.claim")}   # EV: case file, company, claim
    form["ev"] = None
    if fn == "ev" or any(v is not None for v in ev_q.values()):
        try:
            form["ev"] = evidence_view.select(ev_q["w.e.case"], ev_q["w.e.co"], ev_q["w.e.claim"])
        except evidence_view.SelectionError as exc:
            raise Rejected(str(exc)) from exc
    form["ai"] = ai_input.parse(q, fn)   # AI document input: file name from the inbox, mode, decisions
    form["ais"] = ais_input.parse(q, fn)   # statement -> claims: text or demo statement, mode, decisions
    if q:
        raise Rejected(f"неизвестные параметры: {sorted(q)}")
    return form


def form_params(form: dict) -> dict:
    """Параметры формы для журнала: только значения белого списка текущей функции."""
    fn = form["fn"]
    if fn == "inv":
        out = {"pair": form["pair"], "len": int(form["len"]), "end": form["end"], "have": ",".join(form["have"])}
        for k, (v0, v1) in form["values"].items():   # введённые числа нужны, чтобы повторить запуск для дела
            out.update({f"{k}_start": v0, f"{k}_end": v1})
        return out
    if fn == "screen":
        return {k: form[k] for k in ("in", "out", "from", "to")}
    if fn == "overview":
        return {k: form[k] for k in ("from", "to")}
    if fn in FORM_PREFIX:
        out = {k: v for k, v in form[fn].items() if isinstance(v, (str, int, float, bool))}
        if form.get(fn + "_journal"):
            out["journal"] = form[fn + "_journal"]
        return out
    if fn == "econ":
        return {"pair": form["pair"]}
    if fn == "ev":   # EV contract B.9: repository-relative case path and claim id
        return evidence_view.request_of(form["ev"])
    return {}


# ---------- вычисление (тот же путь у сервера и у проверки) ----------

def step_hash_doc(fn: str, result) -> dict | None:
    """Хеш шага так, как его кладёт в дело mc_mvp.case_file (та же функция), — для строки «хеш шага» на странице."""
    if fn not in CASE_FNS or not isinstance(result, dict) or result.get("stub") or result.get("status") == "empty":
        return None
    from mc_mvp import case_file
    h, kind = case_file._step_hash(result)
    return {"fn": CASE_FNS[fn], "hash": h, "hash_kind": kind}


def step_hash_line(ctx: Ctx, doc: dict | None) -> str:
    if not doc:
        return ""
    return (f'<p class="stephash" data-step-hash="{html.escape(doc["hash"])}">'
            + inline(ctx, spans(strong(ctx.t("wb_step_hash")), " ", *name(doc["hash"]), " (", *name(doc["hash_kind"]), ")"))
            + "</p>")


def document_texts(state: State) -> dict:
    """Document texts of the operator's inbox by sha256 of the text.

    The reader is ag02's ``mc_demo.check.document_texts`` (mc_ai inbox on ``State.ai_inbox``), the same function the
    number check uses, so the screen and the check see the same texts. Without it (no AI input on this build) there
    are no texts and quotes stay plain data strings.
    """
    check = importlib.import_module("mc_demo.check")   # at call time: check imports this module
    reader = getattr(check, "document_texts", None)
    return reader(state) if reader is not None else {}


def compute(state: State, form: dict) -> dict:
    """Результат функции формы: {"result": словарь, "bundle": пакет ядра или None, "checked": Checked или None,
    "docs": {ключ: документ}} — документы, на пути в которых ссылаются числа экрана."""
    fn = form["fn"]
    reg = {"functions": wb.FUNCTIONS, "modules": wb.modules(), "screen": FUNCTION}
    out = {"result": None, "bundle": None, "checked": None, "docs": {"wbreg": reg}}
    if fn == "inv":
        from mc_model.real_case import _shift
        start = _shift(form["end"], int(form["len"]))
        with _LOCK:
            r = inv.run(form["pair"], start, form["end"], list(form["have"]), values=form["values"] or None)
            if r["status"] == "ok":
                try:
                    bundle = assemble_docs([("ядро mc_core", r["output"])])
                    contracts, verify = _check(bundle)
                    out["bundle"], out["checked"] = bundle, Checked(bundle, contracts, verify)
                except AssemblyError as exc:
                    out["checked"] = Checked(None, error="; ".join(exc.problems), stage="assemble")
        doc = {k: v for k, v in r.items() if k != "output"}
        out["result"], out["docs"]["wbinv"] = r, doc
        out["docs"]["wbexp"] = evidence_view.explanations(form["pair"], start, form["end"])   # EV contract C.9
    elif fn == "catalog":
        series = wb.call("F1", "list_series")
        pairs = wb.call("F1", "pairs_checked") if wb.module("F1") is not None and \
            callable(getattr(wb.module("F1"), "pairs_checked", None)) else wb.call("F1", "pairs")
        out["result"] = {"series": series, "pairs": pairs}
        out["docs"]["wbcat"] = out["result"]
    elif fn == "screen":
        out["docs"]["wbser"] = {"series": list(_series())}   # названия рядов формы — из каталога F1
        out["result"] = wb.call("F3", "run", form["in"], form["out"], form["from"], form["to"]) if form["in"] else \
            wb.stub("F3")
        out["docs"]["wbscr"] = out["result"]
        if not out["result"].get("stub"):   # поправка по всем парам таблицы — из обзора на том же окне
            out["docs"]["wbovr"] = wb.call("F3", "run_all", form["from"], form["to"])
    elif fn == "overview":
        out["result"] = wb.call("F3", "run_all", form["from"], form["to"])
        out["docs"]["wbovr"] = out["result"]
        out["docs"]["wbwins"] = preset_windows_doc()
    elif fn in FORM_PREFIX:
        fields = _fields(fn)
        out["docs"]["wbclm_in"] = {"claim": {k: v for k, v in form[fn].items() if k != "protocol_journal"}}   # введённые числа формы
        out["docs"]["wbfrm"] = {"fields": fields, "dates": sorted({d for f in fields if f["type"] == "date"
                                                                     for d in _date_options(f["id"])}),
                                "examples": _examples(fn),
                                "text_choices": {f["id"]: _text_choices(f["id"]) for f in fields if f["type"] == "text"}}
        if fn == "claim" and form.get("claim_text"):
            out["docs"]["wbtxt"] = _text_doc(form["claim_text"])
        if not fields:
            out["result"] = wb.stub(FORM_FUNCTION[fn])
        elif not form[fn]:
            out["result"] = {"status": "empty"}
        else:
            out["result"] = wb.call(FORM_FUNCTION[fn], "check", dict(form[fn]))
            mod = wb.module(FORM_FUNCTION[fn])
            if fn == "det" and form[fn].get("data_kind") == "real" and callable(getattr(mod, "plan", None)):
                out["docs"]["wbplan"] = wb.call("F6", "plan", dict(form[fn]))   # реальные данные: план проверки
        out["docs"]["wbclm"] = out["result"]
    elif fn == "econ":
        out["result"] = wb.call("F8", "note", form["pair"])
        out["docs"]["wbeco"] = out["result"]
    elif fn == "ai":   # AI document input: the screen document is also the result; journal params come with it
        doc, params = ai_input.compute(state, form["ai"])
        out["result"], out["docs"]["wbai"], out["journal_params"] = doc, doc, params
    elif fn == "ais":   # statement -> claims: the screen document is also the result
        doc, params = ais_input.compute(state, form["ais"])
        out["result"], out["docs"]["wbais"], out["journal_params"] = doc, doc, params
    elif fn == "ev":   # JSON-safe EV result (no Decimal): the same object goes to the journal, case file and checks
        vm = evidence_view.view(form["ev"])
        if vm["status"] == "checked":   # quotes marked by the ag02 rule when the document text is in the inbox
            vm["quotes"] = evidence_view.quotes(vm["result"], document_texts(state))
        out["result"], out["docs"]["wbev"] = vm["result"], vm
    elif fn == "demo":
        from . import demo_mode
        out = demo_mode.compute(state, form)
    elif fn == "case":
        session = case_session(state)
        for k in ("add", "drop"):
            if form.get(k) is not None:
                ids = {x["id"] for x in session.snapshot()[0]} if session is not None else set()
                if form[k] not in ids:
                    raise Rejected(f"w.{k}: такого шага в текущей работе нет")
        c = case_build(state)
        out["result"] = c
        out["docs"]["wbcase"] = _case_doc(c)
    else:
        out["result"] = dict(state.selfcheck, build=build_id(),   # строка в docs: проверка чисел знает её как код
                             journal=state.journal.tail(20) if state.journal else None,
                             journal_entries=state.journal.count() if state.journal else None,
                             journal_file=state.journal.path.name if state.journal else None)
        out["docs"]["wbst"] = out["result"]
    step = step_hash_doc(fn, out["result"])
    if step is not None:
        out["docs"]["wbstep"] = step
    return out


# ---------- строчные элементы ----------

def live_number(ctx: Ctx, key: str, doc, path: str, what: str, decimals: int | None = None):
    """Число из результата функции: источник json:<ключ>:<путь>; блок «откуда» — функция, sha256 результата, путь."""
    x = doc
    try:
        for part in path.split("."):
            x = x[int(part)] if isinstance(x, list) else x[part]
    except (KeyError, IndexError, ValueError, TypeError):
        return None
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    tag = f"json:{key}:{path}"
    digest = "sha256:" + sha256_obj(doc)

    # Хеш этого документа экрана. У расследования документ — результат без поля output (запись ядра показана
    # отдельно), поэтому он подписан иначе и не совпадает с хешем шага в деле (тот — у строки «хеш шага»).
    digest_label = "wb_hash_doc_noout" if key == "wbinv" else "hash"

    def build(c: Ctx) -> str:
        return kv(c, [(c.t("record"), spans(Code(tag), " — ", c.t("wb_o_live"))),
                      (c.t("value"), [number(ext)]),
                      (c.t("wb_o_function"), name(what)),
                      (c.t(digest_label), [Lit(digest)]),
                      (c.t("path"), [Lit(path)])])

    ext = ctx.ext(tag, x, build)
    return number(ext, decimals)


def text_of(s) -> list:
    """Строка результата: текст без цифр — как есть, с цифрами — строкой данных (проверка ищет её в результате).
    Строка с адресом (например, ссылка на источник в справке экономиста) — тоже строкой данных: это дословный текст
    записи, а не ссылка; страница ничего по нему не загружает."""
    if s in (None, ""):
        return spans("—")
    s = str(s)
    return [Lit(s)] if "://" in s or s.startswith("//") else name(s)


def yes_no(ctx: Ctx, flag) -> str:
    return ctx.t("yes") if flag else ctx.t("no")


def badge(text: str, cls: str = "") -> str:
    return f'<span class="badge {cls}">{html.escape(text)}</span>'


def tree(ctx: Ctx, key: str, doc, x, path: str = "", depth: int = 0) -> str:
    """Результат модуля команды как есть: словарь — список «поле — значение», числа — с источником в результате."""
    if isinstance(x, dict):
        rows = []
        for k, v in x.items():
            if not isinstance(k, str) or "." in k or ":" in k:
                continue
            sub = f"{path}.{k}" if path else k
            if isinstance(v, (dict, list)) and v and depth < 4:
                rows.append(f"<dt>{inline(ctx, name(k))}</dt><dd>{tree(ctx, key, doc, v, sub, depth + 1)}</dd>")
            else:
                rows.append(f"<dt>{inline(ctx, name(k))}</dt><dd>{inline(ctx, scalar(ctx, key, doc, v, sub))}</dd>")
        return f'<dl class="kv tree">{"".join(rows)}</dl>'
    if isinstance(x, list):
        items = [tree(ctx, key, doc, v, f"{path}.{i}", depth + 1) if isinstance(v, (dict, list)) and depth < 4
                 else inline(ctx, scalar(ctx, key, doc, v, f"{path}.{i}")) for i, v in enumerate(x[:30])]
        more = f'<li class="note">{html.escape(ctx.t("wb_more"))}</li>' if len(x) > 30 else ""
        return '<ul class="tree">' + "".join(f"<li>{s}</li>" for s in items) + more + "</ul>"
    return inline(ctx, scalar(ctx, key, doc, x, path))


def scalar(ctx: Ctx, key: str, doc, v, path: str) -> list:
    if isinstance(v, bool):
        return spans(yes_no(ctx, v))
    if isinstance(v, (int, float)):
        n = live_number(ctx, key, doc, path, key)
        return [n] if n is not None else spans("—")
    if isinstance(v, (dict, list)):
        return spans("—")
    if isinstance(v, str) and PLAIN_NUMBER.fullmatch(v):
        # Число, записанное строкой (например, зерно бутстрапа seed_int): источником числа его не проверить,
        # кодом показывать нельзя — на экране пометка вместо значения, значение остаётся в записи результата.
        return [Masked(token=v, owner=key, field=path)]
    return text_of(v)


# ---------- форма ----------

def pick(param: str, value: str, label_html: str, on: bool, drop: str = "", cls: str = "") -> str:
    d = f' data-drop="{html.escape(drop)}"' if drop else ""
    return (f'<button type="button" class="pick{" on" if on else ""}{" " + cls if cls else ""}" data-param="{param}" '
            f'data-v="{html.escape(value)}"{d} aria-pressed="{"true" if on else "false"}">{label_html}</button>')


def month_select(ctx: Ctx, param: str, months, current: str, title: str) -> str:
    opts = "".join(f'<option class="dt" data-v="{m}"{" selected" if m == current else ""}>{m}</option>' for m in months)
    return (f'<label class="ctl"><span class="ctl-name">{html.escape(title)}</span>'
            f'<select data-param="{param}">{opts}</select></label>')


def number_input(param: str, title: str) -> str:
    """Поле числа: значение подставляет сценарий страницы из параметров (в разметке цифр нет)."""
    return (f'<label class="ctl num-in"><span class="ctl-name">{html.escape(title)}</span>'
            f'<input type="text" inputmode="decimal" autocomplete="off" spellcheck="false" data-param="{param}" '
            f'aria-label="{html.escape(title)}"></label>')


def fn_menu(ctx: Ctx, form: dict, reg: dict) -> str:
    t = ctx.t
    state = {m["function"]: m["state"] for m in reg["modules"]}
    items = []
    for fn in FNS:
        fid = FUNCTION[fn]
        ready = fid in ("F9", "DEMO", "AI", "AIS") or state.get(fid) == "ready"
        mark = "" if ready else f' <span class="dev">{html.escape(t("wb_in_dev"))}</span>'
        items.append(pick("w.fn", fn, f'<code>{fid}</code> {html.escape(t("wb_fn_" + fn))}{mark}', fn == form["fn"],
                          cls="fn"))
    return f'<div class="picks col fns">{"".join(items)}</div>'


def inv_form(ctx: Ctx, form: dict) -> str:
    t = ctx.t
    out = [f'<h3>{html.escape(t("wb_pair"))}</h3>']
    picks = []
    for pid, pair in _pairs().items():
        label = inline(ctx, spans(name(pair["product"]), " ← ", name(pair["input"])))
        if not pair["declared"]:
            label += f' <span class="dev">{html.escape(t("wb_pair_extra"))}</span>'
        picks.append(pick("w.pair", pid, label, pid == form["pair"],
                          drop="w.end w.cost0 w.cost1 w.volume0 w.volume1 w.margin0 w.margin1"))
    out.append(f'<div class="picks col">{"".join(picks)}</div>')
    out.append(f'<h3>{html.escape(t("wb_window"))}</h3>')
    out.append('<div class="picks">' + "".join(
        pick("w.len", x, html.escape(t("wb_len_" + x)), x == form["len"], drop="w.end") for x in LENGTHS) + "</div>")
    out.append(month_select(ctx, "w.end", list(reversed(_windows(form["pair"], int(form["len"])))), form["end"],
                            t("wb_end")))
    out.append(p(ctx, t("wb_window_note"), cls="note"))
    out.append(f'<h3>{html.escape(t("wb_have"))}</h3>')
    out.append(p(ctx, t("wb_have_note"), cls="note"))
    for k in DATA_KEYS:
        on = k in form["have"]
        out.append('<div class="have' + (" on" if on else "") + '">')
        out.append(pick(f"w.{k}", "0" if on else "1", f'<span class="box" aria-hidden="true"></span>'
                                                      f'{html.escape(t("wb_data_" + k))}', on,
                        drop=f"w.{k}0 w.{k}1" if on else "", cls="tick"))
        if on:
            out.append('<div class="vals">' + number_input(f"w.{k}0", t("wb_val_start")) +
                       number_input(f"w.{k}1", t("wb_val_end")) + "</div>")
            out.append(p(ctx, t("wb_unit_" + k), cls="note"))
            if k in form["partial"]:
                out.append(p(ctx, strong(t("wb_need_both")), cls="note"))
        out.append("</div>")
    out.append(f'<button type="button" class="reset" data-reset="wb">{html.escape(t("wb_reset"))}</button>')
    return "".join(out)


def screen_form(ctx: Ctx, form: dict) -> str:
    t = ctx.t
    series = _series()
    if not series:
        return p(ctx, t("wb_need_catalog"), cls="note")
    out = []
    for param, title in (("w.in", t("wb_in")), ("w.out", t("wb_out"))):
        out.append(f"<h3>{html.escape(title)}</h3>")
        items = [pick(param, s["id"], inline(ctx, name(s["name_ru"] if ctx.lang == "ru" or not s.get("name_uz")
                                                         else s["name_uz"])), s["id"] == form[param[2:]],
                      drop="w.from w.to", cls="sm") for s in series]
        out.append(f'<div class="picks col scroll">{"".join(items)}</div>')
    if form["months"]:
        shown = sorted(set(form["months"]) | {form["from"], form["to"]})   # окно из обзора может выходить за общие
        out.append(month_select(ctx, "w.from", shown, form["from"], t("wb_from")))
        out.append(month_select(ctx, "w.to", list(reversed(shown)), form["to"], t("wb_to")))
    return "".join(out)


def overview_windows() -> list[tuple[str, str]]:
    """Готовые окна обзора (обычные ссылки): весь период, без первого года и без первых двух лет, без последнего года."""
    m = _months()
    out = [(m[0], m[-1])]
    out += [(m[k], m[-1]) for k in (12, 24) if len(m) > k + 1]
    if len(m) > 13:
        out.append((m[0], m[-13]))
    return list(dict.fromkeys(out))


def preset_windows_doc() -> dict:
    """Готовые окна обзора с итогом run_all на каждом (из ответа функции: месяцы окна, счёт статусов) и минимумами
    данных из отказа «мало данных» (refusal.need строки ответа). Расчёт ядра на повторе окна — из кэша."""
    windows, need = [], None
    for a, b in overview_windows():
        r = wb.call("F3", "run_all", a, b)
        if r.get("schema") != OVERVIEW_SCHEMA or r.get("status") != "ok":
            windows.append({"from": a, "to": b, "status": r.get("status")})
            continue
        refused = [x for x in r["rows"] if (x.get("refusal") or {}).get("code") == "insufficient_data"]
        if need is None and refused:
            need = dict(refused[0]["refusal"]["need"])
        windows.append({"from": a, "to": b, "status": "ok", "n_months": r["window"]["n_months"],
                        "counts": dict(r["counts"]), "refused_reasons": sorted({c for x in refused
                                                                                for c in x["refusal"]["reasons"]})})
    return {"windows": windows, "need": need, "function": "screening_live.run_all"}


def overview_form(ctx: Ctx, form: dict, res: dict | None = None) -> str:
    """Окно обзора: готовые окна — обычные ссылки (работают без сценариев страницы); любое окно — выбором месяцев.
    У каждой ссылки — итог обзора на этом окне и правило минимума данных; все числа — из ответа run_all.
    Все значения — из белого списка parse_form (месяцы данных, начало раньше конца)."""
    t, months = ctx.t, list(_months())
    key, doc = "wbwins", ((res or {}).get("docs") or {}).get("wbwins")
    what = "screening_live.run_all"
    items = []
    for i, (a, b) in enumerate(overview_windows()):
        on = (a, b) == (form["from"], form["to"])
        cur = ' aria-current="true"' if on else ""
        note = ""
        w = (doc or {}).get("windows", [])[i] if doc and i < len(doc.get("windows", [])) else None
        if w and w.get("status") == "ok":
            base = f"windows.{i}"
            note = ('<small class="kd">' + inline(ctx, spans(
                *_num(ctx, key, doc, base + ".n_months", what), " ", t("wb_months"), SEP,
                t("wb_st_signal"), ": ", *_num(ctx, key, doc, base + ".counts.signal", what), SEP,
                t("wb_st_no_signal"), ": ", *_num(ctx, key, doc, base + ".counts.no_signal", what), SEP,
                t("wb_ov_win_refused"), ": ", *_num(ctx, key, doc, base + ".counts.refused", what))) + "</small>")
        items.append(f'<li><a class="go" data-go="window"{cur} href="{wb_href(ctx, **{"w.fn": "overview", "w.from": a, "w.to": b})}">'
                     f'{inline(ctx, spans(Date(a), " — ", Date(b)))}</a>{note}</li>')
    rule = ""
    if doc and doc.get("need"):
        rule = p(ctx, strong(t("wb_ov_rule")), " ", t("wb_ov_rule_rows"), " ", *_num(ctx, key, doc, "need.rows", what), " ",
                 t("wb_ov_rule_rows_unit"), SEP, t("wb_ov_rule_up"), " ", *_num(ctx, key, doc, "need.input_up", what), SEP,
                 t("wb_ov_rule_down"), " ", *_num(ctx, key, doc, "need.input_down", what), ". ", t("wb_ov_rule_tail"),
                 cls="note rule")
    return (f'<h3>{html.escape(t("wb_ov_window"))}</h3><ul class="wins">{"".join(items)}</ul>' + rule
            + p(ctx, t("wb_ov_form_note"), cls="note")
            + month_select(ctx, "w.from", months, form["from"], t("wb_from"))
            + month_select(ctx, "w.to", list(reversed(months)), form["to"], t("wb_to")))


def _text_doc(text: dict) -> dict:
    """Документ разбора текста для экрана: текст, поля, фрагменты-источники и куски текста с отметкой поля."""
    parsed, raw = text["parsed"], text["text"]
    found = sorted(((sp["start"], sp["end"], fid) for fid, sp in (parsed.get("spans") or {}).items()
                    if isinstance(sp, dict) and isinstance(sp.get("start"), int) and isinstance(sp.get("end"), int)))
    segments, pos = [], 0
    for start, end, fid in found:
        if start < pos or end <= start or end > len(raw):
            continue                      # пересечение фрагментов не размечается: поле остаётся в таблице
        if start > pos:
            segments.append({"text": raw[pos:start], "field": None})
        segments.append({"text": raw[start:end], "field": fid})
        pos = end
    if pos < len(raw):
        segments.append({"text": raw[pos:], "field": None})
    def with_number(item: dict) -> dict:
        """Фрагмент, который сам является числом, показывается как число с источником, а не как строка."""
        if PLAIN_NUMBER.fullmatch(item["text"]):
            item["number"] = float(item["text"].replace("−", "-").replace(",", "."))
            item["decimals"] = len(re.split(r"[.,]", item["text"])[1]) if re.search(r"[.,]", item["text"]) else 0
        return item
    segments = [with_number(x) for x in segments]
    spans_doc = {fid: with_number(dict(sp)) for fid, sp in (parsed.get("spans") or {}).items() if isinstance(sp, dict)}
    return {"text": raw, "lang": text["lang"], "status": parsed.get("status"), "refusal_reason": parsed.get("refusal_reason"),
            "fields": dict(parsed.get("fields") or {}), "spans": spans_doc,
            "unparsed": list(parsed.get("unparsed") or []), "notes": list(parsed.get("confidence_notes") or []),
            "segments": segments, "ready": bool(parsed.get("ready_for_check")), "overridden": list(text["overridden"]),
            "from_form": [(fid, text["claim_values"][fid]) for fid in text["from_form"] if fid in text.get("claim_values", {})]}


def text_input(ctx: Ctx, form: dict) -> str:
    """Поле текста утверждения: значение подставляет сценарий страницы из параметров; без сценария — параметр в адресе."""
    t, prefix = ctx.t, FORM_PREFIX["claim"]
    cur = (form.get("claim_text") or {}).get("lang", TEXT_LANGS[0])
    title = t("wb_text_title")
    langs = "".join(pick(prefix + "tl", lg, html.escape(lg.upper()), cur == lg, cls="sm") for lg in TEXT_LANGS)
    return (f'<h3>{html.escape(title)}</h3>'
            f'<label class="ctl num-in"><span class="ctl-name">{html.escape(title)}</span>'
            f'<input type="text" autocomplete="off" spellcheck="false" maxlength="{TEXT_MAX}" data-text="1" '
            f'data-param="{prefix}text" aria-label="{html.escape(title)}"></label>'
            f'<p class="ctl-name">{html.escape(t("wb_text_lang"))}</p><div class="picks">{langs}</div>'
            + p(ctx, t("wb_text_note"), cls="note"))


def text_block(ctx: Ctx, form: dict, fields: list[dict]) -> str:
    """Разбор текста: текст с отмеченными фрагментами, поле — значение — фрагмент-источник, неразобранное, замечания."""
    text = form.get("claim_text")
    if not text:
        return ""
    t, doc = ctx.t, _text_doc(text)
    if doc["status"] == "refused":
        return (f'<h3>{html.escape(t("wb_text_refused"))}</h3>'
                + p(ctx, *text_of(doc["refusal_reason"] or t("wb_no_reason")), cls="note"))
    by_id = {f["id"]: f for f in fields}
    def piece(path: str, item: dict) -> list:
        if "number" in item:
            n = live_number(ctx, "wbtxt", doc, path + ".number", t("wb_text_fragment"), item["decimals"])
            if n is not None:
                return [n]
        return name(item["text"])
    marked = "".join(
        (f'<mark class="frag" data-field="{html.escape(seg["field"])}">{inline(ctx, piece(f"segments.{i}", seg))}</mark>'
         if seg["field"] else inline(ctx, piece(f"segments.{i}", seg))) for i, seg in enumerate(doc["segments"]))
    out = [f'<h3>{html.escape(t("wb_text_marked"))}</h3><p class="frag-text">{marked}</p>',
           f'<h3>{html.escape(t("wb_text_taken"))}</h3>']
    rows = []
    for fid, v in doc["fields"].items():
        f = by_id.get(fid)
        label = f[ctx.lang] if f else fid
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            shown = [live_number(ctx, "wbtxt", doc, f"fields.{fid}", label)]
        elif f is not None and f["type"] == "month":
            shown = [Date(v)]
        else:
            lab = next((x[ctx.lang] for x in (f["values"] if f else []) if x["value"] == v), v)
            shown = name(lab)
        frag = doc["spans"].get(fid)
        rows.append([name(label), [x for x in shown if x is not None], piece(f"spans.{fid}", frag) if frag else spans("—")])
    out.append(table(ctx, [t("wb_text_field"), t("wb_text_value"), t("wb_text_fragment")], rows))
    if doc["overridden"]:
        out.append(p(ctx, t("wb_text_override"), ": ", ", ".join(by_id[x][ctx.lang] if x in by_id else x
                                                                  for x in doc["overridden"]), cls="note"))
    if doc["from_form"]:   # поле не из текста: значение формы (из ссылки страницы пары) — видно рядом с вердиктом
        for fid, v in doc["from_form"]:
            f = by_id.get(fid)
            shown = [Date(v)] if f is not None and f["type"] == "month" else name(
                next((x[ctx.lang] for x in (f["values"] if f else []) if x["value"] == v), str(v)))
            out.append(f'<p class="note from-form" data-field="{html.escape(fid)}">'
                       + inline(ctx, spans(strong(f[ctx.lang].lower() if f else fid), " ", strong(t("wb_text_from_form")), ": ", *shown))
                       + "</p>")
    doc["unparsed"] = [x for x in doc["unparsed"] if x not in {fid for fid, _ in doc["from_form"]}]
    if doc["unparsed"]:
        out.append(f'<h3>{html.escape(t("wb_text_unparsed"))}</h3><ul class="unparsed">'
                   + "".join(f'<li data-field="{html.escape(x)}">{html.escape(by_id[x][ctx.lang] if x in by_id else x)}</li>'
                             for x in doc["unparsed"]) + "</ul>")
    elif doc["ready"]:
        out.append(p(ctx, t("wb_text_ready"), cls="note"))
    if doc["notes"]:
        out.append(f'<h3>{html.escape(t("wb_text_notes"))}</h3>'
                   + ul(ctx, [name(n) for n in doc["notes"]], cls="notes"))
    return "".join(out)


def journal_picker(ctx: Ctx, form: dict, fn: str, title: str) -> str:
    """Журнал протокола выбором из каталога: «без журнала» или имя из белого списка; сервер читает файл сам."""
    t, param, now = ctx.t, FORM_PREFIX[fn] + "journal", form.get(fn + "_journal")
    names = journal_names()
    picks = [pick(param, "", html.escape(t("wb_journal_none")), now is None, cls="sm")]
    picks += [pick(param, n, inline(ctx, name(n)), now == n, cls="sm") for n in names]
    notes = "".join(p(ctx, name(n), ": ", (JOURNAL_NOTES.get(n) or (t("wb_no_reason"),) * 2)[0 if ctx.lang == "ru" else 1],
                      cls="note") for n in names)
    return (f'<p class="ctl-name">{html.escape(title)}</p><div class="picks col">{"".join(picks)}</div>'
            + p(ctx, t("wb_journal_note"), cls="note") + notes)


def claim_form(ctx: Ctx, form: dict, fn: str) -> str:
    t = ctx.t
    fields = _fields(fn)
    if not fields:
        return p(ctx, t("wb_form_later"), cls="note")
    prefix, current, out = FORM_PREFIX[fn], form[fn], []
    if fn == "claim":
        out.append(text_input(ctx, form) + text_block(ctx, form, fields))
    examples = _examples(fn)
    if examples:
        drop = " ".join(prefix + f["id"] for f in fields)
        out.append(f'<h3>{html.escape(t("wb_examples"))}</h3><div class="picks col">' + "".join(
            pick(prefix + "ex", eid, inline(ctx, name(e[ctx.lang])), form.get(fn + "_ex") == eid, drop=drop, cls="sm")
            for eid, e in examples.items()) + "</div>")
        out.append(p(ctx, t("wb_examples_note"), cls="note"))
    out.append(f'<h3>{html.escape(t("wb_fields"))}</h3>' + claim_fields(ctx, form, fn, fields))
    out.append(f'<button type="button" class="reset" data-reset="wb">{html.escape(t("wb_reset"))}</button>')
    return "".join(out)


def claim_fields(ctx: Ctx, form: dict, fn: str, fields: list[dict]) -> str:  # noqa: PLR0912 - a branch per type
    """Controls of the form fields (pick lists, month and date selects, numbers, journal, yes/no) with hints."""
    t = ctx.t
    prefix, current, out = FORM_PREFIX[fn], form[fn], []
    for f in fields:
        if f["type"] == "timestamp" and not f["required"]:
            continue
        param = prefix + f["id"]
        title = f[ctx.lang] + (" *" if f["required"] else "")
        hint = f.get("hint_" + ctx.lang)
        if f["type"] == "month":
            out.append(_optional_select(param, list(reversed(_months())), current.get(f["id"]), title, ctx))
        elif f["type"] == "date":
            out.append(_optional_select(param, _date_options(f["id"]), current.get(f["id"]), title, ctx))
        elif f["type"] in ("number", "integer"):
            shown = current.get(f["id"])
            out.append(number_input(param, title))
            if shown is not None:
                n = live_number(ctx, "wbclm_in", {"claim": {k: v for k, v in current.items() if k != "protocol_journal"}},
                                 f"claim.{f['id']}", t("wb_entered"))
                out.append(p(ctx, t("wb_entered"), ": ", n, cls="note") if n is not None else "")
        elif f["type"] == "journal":
            out.append(journal_picker(ctx, form, fn, title))
        elif f["type"] == "boolean":
            out.append(f'<p class="ctl-name">{html.escape(title)}</p><div class="picks">'
                       + pick(param, "yes", html.escape(t("yes")), current.get(f["id"]) is True)
                       + pick(param, "no", html.escape(t("no")), current.get(f["id"]) is False) + "</div>")
        elif f["values"]:
            out.append(f'<p class="ctl-name">{html.escape(title)}</p><div class="picks col scroll">' + "".join(
                pick(param, v["value"], inline(ctx, name(v[ctx.lang])), current.get(f["id"]) == v["value"], cls="sm")
                for v in f["values"]) + "</div>")
        elif f["type"] == "text" and _text_choices(f["id"]):
            choices = _text_choices(f["id"])
            now = current.get(f["id"])
            out.append(f'<p class="ctl-name">{html.escape(title)}</p><div class="picks col scroll">' + "".join(
                pick(param, v, inline(ctx, name(v)), now == v, cls="sm") for v in choices) + "</div>")
            if now is not None and now not in choices:
                out.append(p(ctx, t("wb_from_example"), ": ", *text_of(now), cls="note"))
        else:
            out.append(p(ctx, strong(title), " — ", t("wb_free_text"), cls="note"))
        if hint:
            out.append(p(ctx, name(hint), cls="note"))
    return "".join(out)


ARROW_ICON = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9"/>'
              '<path d="M8 12.5l2.7 2.7L16 10"/></svg>')


def claim_ask(ctx: Ctx, form: dict) -> str:
    """F5 in the design: the phrase about a price (text, its language, 'Check'), examples, what the system
    understood from the text, and the form fields folded (they can be corrected by hand)."""
    t, fn = ctx.t, "claim"
    fields = _fields(fn)
    if not fields:
        return p(ctx, t("wb_form_later"), cls="note")
    prefix = FORM_PREFIX[fn]
    cur = (form.get("claim_text") or {}).get("lang", TEXT_LANGS[0])
    langs = "".join(pick(prefix + "tl", lg, html.escape(lg.upper()), cur == lg, cls="sm") for lg in TEXT_LANGS)
    title = t("cl_ask_title")
    head = (f'<div class="ask-h"><h2 id="ask-h">{html.escape(title)}</h2><div class="ask-lang">'
            f'<span class="ctl-name">{html.escape(t("wb_text_lang"))}</span><div class="picks seg">{langs}</div>'
            f'</div></div>')
    row = (f'<div class="ask-row"><label class="ctl num-in"><span class="sr">{html.escape(title)}</span>'
           f'<input type="text" autocomplete="off" spellcheck="false" maxlength="{TEXT_MAX}" data-text="1" '
           f'data-param="{prefix}text" placeholder="{html.escape(t("cl_ask_placeholder"))}"></label>'
           f'<button type="button" class="btn primary" data-commit="1">{html.escape(t("cl_ask_go"))}</button></div>')
    examples = _examples(fn)
    ex = ""
    if examples:
        drop = " ".join(prefix + f["id"] for f in fields)
        ex = (f'<div class="ask-ex"><span class="ctl-name">{html.escape(t("cl_ask_examples"))}</span>'
              f'<div class="picks">' + "".join(
                  pick(prefix + "ex", eid, inline(ctx, name(e[ctx.lang])), form.get(fn + "_ex") == eid, drop=drop,
                       cls="sm") for eid, e in examples.items()) + "</div></div>")
    note = p(ctx, t("cl_ask_note"), cls="note ask-note")
    parsed = text_block(ctx, form, fields)
    box = (f'<details class="fields-box"><summary><span class="pm" aria-hidden="true"></span>'
           f'{html.escape(t("cl_fields_box"))}</summary><div class="form">{claim_fields(ctx, form, fn, fields)}</div>'
           f'</details>')
    reset = f'<button type="button" class="reset" data-reset="wb">{html.escape(t("wb_reset"))}</button>'
    return f'<section class="ask panel" aria-labelledby="ask-h">{head}{row}{ex}{note}{parsed}{box}{reset}</section>'


def claim_result(ctx: Ctx, res: dict, head: str = "wb_head_claim") -> str:
    """F5/F6 result in the design: the verdict tile with its flag, what was checked, then the full module record."""
    t, r = ctx.t, res["result"]
    if r.get("status") == "empty":
        return p(ctx, t("wb_fill_form"), cls="big")
    if r.get("status") == "refused":
        return (refusal_hero(ctx, r) + f'<details class="record"><summary><span class="pm" aria-hidden="true"></span>'
                f'{html.escape(t("cl_record"))}</summary>' + tree(ctx, "wbclm", res["docs"]["wbclm"], r) + "</details>")
    vd = r.get("verdict") if isinstance(r.get("verdict"), dict) else {}
    status = vd.get("status") or r.get("status")
    words = vd.get(f"label_{ctx.lang}") or vd.get("label_ru") or r.get(f"wording_{ctx.lang}") or r.get("wording_ru")
    kind = STATUS_KIND.get(status, "refusal") if isinstance(status, str) else "refusal"
    flag = (f'<p class="flag">{ARROW_ICON}{html.escape(t("cl_flag_" + kind))}</p>'
            if ("cl_flag_" + kind) in _keys() else "")
    hero = (f'<div class="hero {kind}">{flag}<div class="status">{inline(ctx, text_of(words or status))}</div>'
            f'<p class="kind">{html.escape(t("kind_" + kind))} <span class="tid">'
            f'{inline(ctx, spans(t("wb_module_status"), " ", *text_of(status)))}</span></p></div>')
    claim = r.get("claim") if isinstance(r.get("claim"), dict) else {}
    checked = (f'<section class="panel "><h2>{html.escape(t("cl_checked"))}</h2>'
               f'{p(ctx, *text_of(claim["text"]), cls="big")}</section>') if claim.get("text") else ""
    record = (f'<details class="record"><summary><span class="pm" aria-hidden="true"></span>'
              f'{html.escape(t("cl_record"))}'
              f'</summary>' + section(ctx, t(head), tree(ctx, "wbclm", res["docs"]["wbclm"], r),
                                      numbered=True) + "</details>")
    return hero + checked + record


def _optional_select(param: str, options, current, title: str, ctx: Ctx) -> str:
    opts = [f'<option data-v=""{" selected" if current is None else ""}>{html.escape(ctx.t("wb_choose"))}</option>']
    opts += [f'<option class="dt" data-v="{m}"{" selected" if m == current else ""}>{m}</option>' for m in options]
    return (f'<label class="ctl"><span class="ctl-name">{html.escape(title)}</span>'
            f'<select data-param="{param}">{"".join(opts)}</select></label>')


def econ_result(ctx: Ctx, res: dict) -> str:
    """Economist note in the design: the pair and the disclaimer, one panel per section with its claims (text and
    where it comes from), the note's sources and the full module record, both folded."""
    t, r = ctx.t, res["result"]
    if r.get("status") != "ok" or not isinstance(r.get("sections"), list):
        return module_result(ctx, res, "wbeco", t("wb_fn_econ"))
    pair = spans(*name(r.get("product_name") or r.get("product") or ""), " ← ",
                 *name(r.get("input_name") or r.get("input") or ""))
    intro = (f'<section class="econ-intro"><p class="kicker">{html.escape(t("econ_kicker"))}</p>'
             f'<p class="econ-pair">{inline(ctx, pair)} <code class="tid">{inline(ctx, code(r["pair_id"]))}</code></p>'
             f'<p class="note"><strong>{inline(ctx, text_of(r.get("disclaimer") or ""))}</strong></p></section>')
    out = [intro]
    for sec in r["sections"]:
        cards = []
        for c in sec.get("claims") or []:
            ids = c.get("sources") or []
            refs: list = []
            for x in ids:
                refs += [*([", "] if refs else []), Lit(x)]
            origin = spans(*text_of(c.get("kind_label") or ""), *([" · "] if ids else []), *refs)
            cards.append(f'<div class="cl">{p(ctx, *text_of(c.get("text") or ""))}{p(ctx, *origin, cls="kd")}</div>')
        out.append(section(ctx, name(sec.get("title") or ""), f'<div class="claims-doc">{"".join(cards)}</div>',
                           cls="econ", numbered=True))
    items = []
    for src in r.get("sources") or []:
        when = str(src.get("published") or "")
        # a bare year is not shown (as in the design): it would be a number without a source; titles carry it
        when_items = [Lit(when)] if when and not when.isdigit() else []
        meta = spans(*name(src.get("publisher") or ""), *([" · ", *when_items] if when_items else []))
        items.append(f'<li><span class="sid">{inline(ctx, [Lit(src["id"])])}</span><span><b>'
                     f'{inline(ctx, text_of(src.get("title") or ""))}</b><br>'
                     f'<span class="kd">{inline(ctx, meta)}</span>'
                     f'</span></li>')
    if items:
        out.append(f'<details class="record"><summary><span class="pm" aria-hidden="true"></span>'
                   f'{html.escape(t("econ_sources"))}</summary><ol class="srcs">{"".join(items)}</ol></details>')
    out.append(f'<details class="record"><summary><span class="pm" aria-hidden="true"></span>'
               f'{html.escape(t("cl_record"))}</summary>{tree(ctx, "wbeco", res["docs"]["wbeco"], r)}</details>')
    return "".join(out)


def econ_form(ctx: Ctx, form: dict) -> str:
    picks = [pick("w.pair", pid, inline(ctx, spans(name(pair["product"]), " ← ", name(pair["input"]))),
                  pid == form["pair"], drop="w.end") for pid, pair in _pairs().items()]
    return f'<h3>{html.escape(ctx.t("wb_pair"))}</h3><div class="picks col">{"".join(picks)}</div>'


# ---------- результаты ----------

def refusal_hero(ctx: Ctx, r: dict, kind: str = "refusal") -> str:
    t = ctx.t
    stub = r.get("refusal_kind") == "in_development"
    title = t("wb_stub_title") if stub else t("wb_refused")
    reason = text_of(r.get("refusal_reason") or t("wb_no_reason"))
    return (f'<div class="hero {kind} small"><div class="status">{html.escape(title)}</div>'
            f'<p class="kind">{inline(ctx, reason)}</p></div>')


def inv_result(state: State, ctx: Ctx, form: dict, res: dict) -> str:
    """Result of 'Why the price changed' in the design: context, answer card, prices, possible causes, company
    explanations (EV), then calculations, plan, record and limits folded under 'How the system reached the answer'."""
    t = ctx.t
    r, key, doc = res["result"], "wbinv", res["docs"]["wbinv"]
    pair = r.get("pair") or _pairs()[form["pair"]]
    w = r.get("window") or {}
    parts = [inv_view.head_panel(state, ctx, form, res, claim_link(ctx, pair, w))]
    explained = explanations_block(ctx, res["docs"].get("wbexp"))
    if r["status"] != "ok":
        parts.insert(0, refusal_hero(ctx, r))
        if r.get("entered_changes"):
            parts.append(entered_block(ctx, r, key, doc))
        if r.get("observed_changes"):
            parts.append(observed_block(ctx, r, key, doc))
        return "".join(parts) + explained
    parts.append(inv_view.answer_card(ctx, r, pair, res["checked"]))
    parts.append(inv_view.prices_panel(state, ctx, r))
    parts.append(inv_view.causes_panel(ctx, r, key, doc))
    parts.append(explained)
    record = inv_view.record_details(ctx, r["verdict"])
    expert = (inv_view.done_panel(ctx, r) + inv_view.plan_panel(ctx, r, key, doc)
              + f'<details class="record"><summary><span class="pm" aria-hidden="true"></span>'
              f'{html.escape(t("real_record_title"))}</summary>{record}</details>'
              + section(ctx, t("wb_limits"), ul(ctx, [name(x) for x in r["limits"]]), cls="reallimits"))
    parts.append(f'<details class="expert more-inv"><summary><span class="pm" aria-hidden="true"></span>'
                 f'{html.escape(t("inv_expert"))}</summary>{expert}</details>')
    return "".join(parts)


def _explanation_card(ctx: Ctx, case: dict, k: int) -> str:
    """One company of the F4 block as a card: name, explanation type and company status, its statements, claims
    with EV statuses and the link to 'Check documents' with this case and company chosen."""
    t, comp = ctx.t, case["companies"][k]
    said = "".join(f'<p class="note">{inline(ctx, spans(Code(s["statement_id"]), " ", Date(s["date"])))}</p>'
                   f'<p>{inline(ctx, text_of(s["text_ru"]))}</p>' for s in comp["statements"])
    claims = "".join(f'<li>{inline(ctx, spans(Code(c["claim_id"]), " — ", *_ev_text(ctx, c, "status_label")))}</li>'
                     for c in comp["claims"])
    kind = inline(ctx, [Code(comp["explanation_type"])]) if comp["explanation_type"] else ""
    href = wb_href(ctx, **{"w.fn": "ev", "w.e.case": case["name"], "w.e.co": comp["company_id"]})
    go = (f'<p><a class="go" data-go="ev" href="{href}">{html.escape(t("wb_exp_to_ev"))} '
          f'{inline(ctx, [Code(comp["company_id"])])}</a></p>')
    head = (f'<div class="px-head"><div><small>{html.escape(t("wb_ev_company"))} {kind}</small>'
            f'<b>{inline(ctx, spans(Code(comp["company_id"]), " ", *name(comp["name_ru"])))}</b></div></div>')
    status = (f'<p><small class="kd">{html.escape(t("wb_ev_company_status"))}</small><br>'
              f'<strong>{inline(ctx, _ev_text(ctx, comp, "status_label"))}</strong></p>')
    return (f'<div class="px-fig">{head}{status}{said}<p class="sub">{html.escape(t("wb_exp_statuses"))}</p>'
            f'<ul class="claims">{claims}</ul>{go}</div>')


def explanations_block(ctx: Ctx, doc: dict | None) -> str:
    """F4 block "company explanations" (EV contract C.9): shown only when a whitelisted EV case has this page's
    pair and window in its market_context; per company: statements, EV statuses, link to the EV screen."""
    if not doc or not doc["cases"]:
        return ""
    t, out = ctx.t, []
    for ci, case in enumerate(doc["cases"]):
        head = spans(t("wb_ev_case"), " ", *name(case["name"]), ": ",
                     _num(ctx, "wbexp", doc, f"cases.{ci}.claims_count", t("wb_exp_claims")), " ", t("wb_exp_claims"))
        cards = "".join(_explanation_card(ctx, case, k) for k in range(len(case["companies"])))
        syn = plaque(ctx, "synthetic", *text_of(case["synthetic_note_ru"])) if case["synthetic"] else ""
        out.append(syn + p(ctx, *head) + f'<div class="px-grid">{cards}</div>')
    return section(ctx, t("wb_exp_title"), p(ctx, t("wb_exp_note"), cls="note") + "".join(out)
                   + p(ctx, *text_of(doc["company_rule_ru"]), cls="note"))


def claim_link(ctx: Ctx, pair: dict, w: dict) -> str:
    """F4 -> F5: форма утверждения с товаром пары; период A — конец окна F4, период B — начало (решение директора).
    Ссылка ставится, только если все три значения есть в белом списке формы F5."""
    if not w or not pair:
        return ""
    fields = {f["id"]: f for f in _fields("claim")}
    product, a, b = pair.get("product"), w.get("end"), w.get("start")
    ok = ("product" in fields and product in [v["value"] for v in fields["product"]["values"]]
          and "period_a" in fields and "period_b" in fields and a in _months() and b in _months())
    if not ok:
        return ""
    href = wb_href(ctx, **{"w.fn": "claim", "w.c.lk.product": product, "w.c.lk.period_a": a, "w.c.lk.period_b": b})
    return (f'<p><a class="go" data-go="claim" href="{href}">{html.escape(ctx.t("wb_inv_to_claim"))}</a> '
            f'<small class="kd">{html.escape(ctx.t("wb_inv_to_claim_note"))}</small></p>')


def observed_block(ctx: Ctx, r: dict, key: str, doc: dict) -> str:
    """Отказ ядра: наблюдённые снимком цена товара и цена входа за окно (observed_changes investigate.run)."""
    t, what, rows = ctx.t, "investigate.run", []
    for i, e in enumerate(r["observed_changes"]):
        base, ch = f"observed_changes.{i}", e.get("change") or {}
        rows.append([
            spans(strong(t("wb_data_" + e["data"])), " ", *code(e["measurement"])),
            spans(*_num(ctx, key, doc, base + ".start_value", what), " ", *name(e.get("unit") or ""), " ",
                  *code(e["start_observation"])),
            spans(*_num(ctx, key, doc, base + ".end_value", what), " ", *name(e.get("unit") or ""), " ",
                  *code(e["end_observation"])),
            spans(*_num(ctx, key, doc, base + ".change.value", what, 2), " ", *name(ch.get("unit") or ""), " ",
                  *code(ch.get("function") or "")) if ch else text_of(e.get("change_error")),
            spans(*sum(([*code(x), " "] for x in e.get("outcome") or []), [])) if e.get("outcome") else spans("—"),
            _num(ctx, key, doc, base + ".dead_zone", what),
        ])
    body = (p(ctx, t("wb_obs_lead"), cls="note")
            + table(ctx, [t("wb_ent_data"), t("wb_ent_start"), t("wb_ent_end"), t("wb_ent_change"), t("wb_ent_outcome"),
                          t("wb_ent_zone")], rows, numeric=(1, 2, 3, 5), cls="data"))
    return section(ctx, t("wb_obs_title"), body, cls="entered observed")


def entered_block(ctx: Ctx, r: dict, key: str, doc: dict) -> str:
    """Отказ ядра при введённых числах: числа специалиста, изменение и исход (entered_changes investigate.run)."""
    t, what, rows = ctx.t, "investigate.run", []
    for i, e in enumerate(r["entered_changes"]):
        base = f"entered_changes.{i}"
        ch = e.get("change") or {}
        rows.append([
            spans(strong(t("wb_data_" + e["data"]) if ("wb_data_" + e["data"]) in _keys() else e["data"]), " ",
                  *code(e["measurement"])),
            spans(*_num(ctx, key, doc, base + ".start_value", what), " ", *name(e.get("unit") or "")),
            spans(*_num(ctx, key, doc, base + ".end_value", what), " ", *name(e.get("unit") or "")),
            spans(*_num(ctx, key, doc, base + ".change.value", what, 2), " ", *name(ch.get("unit") or ""), " ",
                  *code(ch.get("function") or "")) if ch else text_of(e.get("change_error")),
            spans(*sum(([*code(x), " "] for x in e.get("outcome") or []), [])) if e.get("outcome") else spans("—"),
            _num(ctx, key, doc, base + ".dead_zone", what),
        ])
    body = (p(ctx, t("wb_ent_lead"), cls="note")
            + table(ctx, [t("wb_ent_data"), t("wb_ent_start"), t("wb_ent_end"), t("wb_ent_change"), t("wb_ent_outcome"),
                          t("wb_ent_zone")], rows, numeric=(1, 2, 3, 5), cls="data")
            + (p(ctx, name(r["entered_note"]), cls="note") if r.get("entered_note") else ""))
    return section(ctx, t("wb_ent_title"), body, cls="entered")


@lru_cache(maxsize=1)
def _keys() -> frozenset:
    from .i18n import S
    return frozenset(S)


def plan_block(ctx: Ctx, r: dict, key: str, doc: dict) -> str:
    t, plan = ctx.t, r["plan"]
    out = []
    if plan.get("real_data_note"):
        out.append(f'<p class="origin-note plaque syn"><span class="badge syn">{html.escape(t("wb_real_limit"))}</span> '
                   f'{inline(ctx, name(plan["real_data_note"]))}</p>')
    if plan.get("budget") is not None:
        out.append(kv(ctx, [
            (t("wb_budget"), spans(live_number(ctx, key, doc, "plan.budget", "investigate.run"), " ",
                                   name(plan["unit"]))),
            (t("wb_spent"), [live_number(ctx, key, doc, "plan.spent", "investigate.run")]),
            (t("wb_remaining"), [live_number(ctx, key, doc, "plan.remaining", "investigate.run")]),
        ], "inlinekv"))
    if not plan["sets"]:
        out.append(p(ctx, name(plan.get("reason") or t("next_unattainable")), cls="big"))
    cards = []
    for i, s in enumerate(plan["sets"]):
        cls = "set mine" if s["all_marked_available"] else "set"
        cost = live_number(ctx, key, doc, f"plan.sets.{i}.cost_to_obtain", "investigate.run")
        within = s["within_remaining_budget"]
        head = (f'<p class="set-head"><strong>{inline(ctx, spans(*sum(([t("wb_data_" + (x["data"] or "other")), SEP]
                                                                       for x in s["items"]), [])[:-1]))}</strong> '
                + (badge(t("wb_set_mine"), "mine") if s["all_marked_available"] else "")
                + (badge(t("wb_set_budget_ok"), "ok") if within else badge(t("wb_set_budget_no"), "no"))
                + "</p>")
        items = []
        for j, x in enumerate(s["items"]):
            c = live_number(ctx, key, doc, f"plan.sets.{i}.items.{j}.declared_cost", "investigate.run")
            state = t("wb_item_have") if x["marked_available"] else t("wb_obst_" + x["obstacle"]) \
                if ("wb_obst_" + x["obstacle"]) in _keys() else x["obstacle"]
            items.append(spans(strong(t("wb_data_" + (x["data"] or "other"))), " ", Code(x["measurement"]), SEP, state,
                               SEP, t("wb_cost"), " ", c))
        conds = [spans(*sum(([Code(m), " = ", Code(o), " и " if ctx.lang == "ru" else " va "]
                             for m, o in c["when"].items()), [])[:-1], " → ", Code(c["answer"]))
                 for c in s["conditions"]]
        cards.append(f'<div class="{cls}">{head}' + p(ctx, t("wb_cost_total"), ": ", cost, cls="cost") + ul(ctx, items)
                     + f'<p class="sub">{html.escape(t("wb_conditions"))}</p>' + ul(ctx, conds, "conds") + "</div>")
    if cards:
        out.append(f'<div class="sets">{"".join(cards)}</div>')
    out.append(p(ctx, name(plan["note"]), cls="note"))
    return section(ctx, t("wb_plan_title"), "".join(out), numbered=True, cls="plan")


def catalog_result(ctx: Ctx, res: dict) -> str:
    t, r = ctx.t, res["result"]
    key, doc = "wbcat", res["docs"]["wbcat"]
    if r["series"].get("status") != "ok":
        return refusal_hero(ctx, r["series"])
    to_overview = (f'<p><a class="go" data-go="overview" href="{wb_href(ctx, **{"w.fn": "overview"})}">'
                   f'{html.escape(t("wb_cat_to_overview"))}</a></p>')
    rows = []
    for i, s in enumerate(r["series"]["items"]):
        title = s["name_uz"] if ctx.lang == "uz" and s.get("name_uz") else s["name_ru"]
        rows.append([spans(name(title), " ", code(s["id"])), name(s["unit"]),
                     spans(Date(s["periods"][0]), " — ", Date(s["periods"][1])),
                     [live_number(ctx, key, doc, f"series.items.{i}.n_obs", "catalog.list_series")],
                     [live_number(ctx, key, doc, f"series.items.{i}.missing", "catalog.list_series")]])
    first = r["series"]["items"][0] if r["series"]["items"] else {}
    head = kv(ctx, [(t("wb_source"), name(first.get("source", ""))),
                    (t("wb_snapshot"), spans(code(first.get("snapshot_file", "")), " ",
                                             [Lit("sha256:" + first["snapshot_sha256"])] if first else None))],
              "inlinekv") if first else ""
    out = [to_overview, section(ctx, t("wb_cat_series"), head + table(ctx, [t("wb_series"), t("wb_unit"), t("wb_periods"),
                                                              t("wb_nobs"), t("wb_missing")], rows,
                                                         numeric=(3, 4), cls="data"))]
    pr = r["pairs"]
    items = pr.get("pairs") if isinstance(pr.get("pairs"), list) else pr.get("items") or []
    prow = [[code(x.get("id", "")), spans(name(x.get(f"output_name_{ctx.lang}") or x.get("output_name_ru", "")), " ← ",
                                          name(x.get(f"input_name_{ctx.lang}") or x.get("input_name_ru", ""))),
             code(x.get("origin") or ""), text_of(x.get("rationale"))] for x in items if isinstance(x, dict)]
    out.append(section(ctx, t("wb_cat_pairs"), table(ctx, [t("wb_pair_id"), t("wb_pair"), t("wb_origin"),
                                                           t("wb_rationale")], prow, cls="data")))
    refused = pr.get("refused") or []
    if refused:
        out.append(section(ctx, t("wb_cat_refused"), ul(ctx, [spans(code(x.get("id") or "—"), " — ",
                                                                   text_of(x.get("refusal_reason"))) for x in refused])))
    return "".join(out)


def module_result(ctx: Ctx, res: dict, key: str, title: str) -> str:
    """Результат модуля команды: крупная плитка итога (статус и формулировка модуля), затем запись как есть."""
    t, r = ctx.t, res["result"]
    if r.get("status") == "empty":
        return section(ctx, title, p(ctx, t("wb_fill_form"), cls="big"))
    plan = ""
    if "wbplan" in res["docs"]:
        plan = section(ctx, t("wb_det_plan"), tree(ctx, "wbplan", res["docs"]["wbplan"], res["docs"]["wbplan"]),
                       numbered=True)
    if r.get("status") == "refused":
        if r.get("stub"):
            spec = next((f for f in wb.FUNCTIONS.values() if f"mc_mvp.{f['module']}" in str(r.get("refusal_reason"))),
                        None)
            return refusal_hero(ctx, r) + (section(ctx, t("wb_interface"), p(ctx, name(spec["interface"])))
                                           if spec else "")
        return (refusal_hero(ctx, r) + plan + f'<details class="record"><summary>{html.escape(t("wb_raw"))}</summary>'
                + tree(ctx, key, res["docs"][key], r) + "</details>")
    vd = r.get("verdict") if isinstance(r.get("verdict"), dict) else {}
    status = vd.get("status") or r.get("status")
    words = (vd.get(f"label_{ctx.lang}") or vd.get("label_ru") or r.get(f"wording_{ctx.lang}") or r.get("wording_ru")
             or r.get(f"label_{ctx.lang}"))
    kind = STATUS_KIND.get(status, "refusal") if isinstance(status, str) else "refusal"
    hero = (f'<div class="hero {kind} small"><div class="status">{inline(ctx, text_of(words or status))}</div>'
            f'<p class="kind">{inline(ctx, spans(t("wb_module_status"), " ", *text_of(status)))}</p></div>')
    return hero + plan + section(ctx, title, tree(ctx, key, res["docs"][key], r), numbered=True)


# ---------- EV screen (check documents): logic in mc_mvp.evidence_view, markup only here ----------

EV_HERO = {"supported": "result", "partially_supported": "result", "contradicted": "alarm",
           "insufficient_data": "refusal"}


def _ev_text(ctx: Ctx, obj: dict, key: str) -> list:
    """Return EV text in the page language: <key>_uz for Uzbek when present, otherwise <key>_ru."""
    v = obj.get(f"{key}_uz") if ctx.lang == "uz" else None
    return text_of(v or obj.get(f"{key}_ru"))


def _codes(items) -> list:
    out: list = []
    for i, c in enumerate(items):
        out += [*([", "] if i else []), Code(c)]
    return out or spans("—")


def _ev_num(ctx: Ctx, vm: dict, path: str, what_key: str) -> list:
    return _num(ctx, "wbev", vm, path, ctx.t(what_key))


def _ev_hero(ctx: Ctx, status: str, label: list, lead: list) -> str:
    return (f'<div class="hero {EV_HERO[status]} small"><div class="status">{inline(ctx, label)}</div>'
            f'<p class="kind">{inline(ctx, lead)}</p></div>')


def ev_form(ctx: Ctx, form: dict, res: dict) -> str:
    t, vm, sel = ctx.t, res["docs"]["wbev"], form["ev"]
    cases = []
    for c in vm["case_files"]:
        mark = " " + badge(t("wb_ev_uploaded"), "syn") if c["kind"] == "uploaded" else ""
        cases.append(pick("w.e.case", c["name"], inline(ctx, name(c["name"])) + mark, c["name"] == sel.case.name,
                          drop="w.e.co w.e.claim", cls="sm"))
    out = [f'<p class="ctl-name">{html.escape(t("wb_ev_case"))}</p><div class="picks col">{"".join(cases)}</div>',
           p(ctx, t("wb_ev_upload_note"), cls="note")]
    if vm["companies"]:
        comps = [pick("w.e.co", c["company_id"], inline(ctx, spans(Code(c["company_id"]), " ", *name(c["name_ru"]))),
                      c["company_id"] == vm["company"], drop="w.e.claim", cls="sm") for c in vm["companies"]]
        claims = [pick("w.e.claim", c["claim_id"], inline(ctx, [Code(c["claim_id"])]), c["claim_id"] == vm["claim"],
                       cls="sm") for c in vm["claims"]]
        out += [(f'<p class="ctl-name">{html.escape(t("wb_ev_company"))}</p>'
                 f'<div class="picks col">{"".join(comps)}</div>'),
                f'<p class="ctl-name">{html.escape(t("wb_ev_claim"))}</p><div class="picks">{"".join(claims)}</div>']
    return "".join(out)


def _ev_expected(ctx: Ctx, vm: dict, base: str, exp: dict) -> list:
    if isinstance(exp["value"], list):
        return spans(Code(exp["operator"]), " ", _ev_num(ctx, vm, f"{base}.expected.value.0", "wb_ev_expected"),
                     " … ", _ev_num(ctx, vm, f"{base}.expected.value.1", "wb_ev_expected"))
    return spans(Code(exp["operator"]), " ", _ev_num(ctx, vm, f"{base}.expected.value", "wb_ev_expected"))


def _ev_checks(ctx: Ctx, vm: dict) -> str:
    """One card per check: rule and document, reason code, computed value against the expected bound, formula and
    the reason in words (the design's bordered cards instead of a seven-column table)."""
    t, cards = ctx.t, []
    for i, ch in enumerate(vm["result"]["checks"]):
        base, computed = f"result.checks.{i}", ch["computed"]
        doc = spans(" · ", Code(ch["doc"]["doc_id"])) if ch["doc"] else []
        head = (f'<div class="px-head"><div><small>{inline(ctx, spans(t("wb_ev_rule"), " ", Code(ch["rule"]), *doc))}'
                f'</small><b>{inline(ctx, [Code(ch["reason_code"])])}</b></div></div>')
        got = _ev_num(ctx, vm, f"{base}.computed.value", "wb_ev_value") if computed else spans("—")
        facts = kv(ctx, [(t("wb_ev_value"), got), (t("wb_ev_expected"), _ev_expected(ctx, vm, base, ch["expected"])),
                         (t("wb_ev_formula"), text_of(computed["formula"]) if computed else None)], "inlinekv")
        cards.append(f'<div class="px-fig">{head}{facts}{p(ctx, *_ev_text(ctx, ch, "reason"))}</div>')
    return "".join(cards) if cards else p(ctx, t("wb_ev_no_inputs"), cls="note")


def _ev_documents(ctx: Ctx, vm: dict) -> str:
    """Documents of the claim: id and kind, issuer, integrity with defects, use (with the reason it was not used and
    whether it was issued after the statement)."""
    t = ctx.t
    rows = []
    for d in vm["result"]["documents"]:
        use = spans(yes_no(ctx, d["used"]), *([" · ", Code(d["not_used_reason"])] if d["not_used_reason"] else []),
                    *([" · ", t("wb_ev_after")] if d["issued_after_statement"] else []))
        rows.append([spans(Code(d["doc_id"]), " ", Code(d["kind"])),
                     spans(Code(d["issuer"]["type"]), " ", *name(d["issuer"]["name"])),
                     spans(Code(d["integrity"]), *([" ", *_codes(d["defects"])] if d["defects"] else [])), use])
    if not rows:
        return p(ctx, t("wb_ev_no_docs"), cls="note")
    return table(ctx, [t("wb_ev_doc"), t("wb_ev_issuer"), t("wb_ev_integrity"), t("wb_ev_used")], rows, cls="data")


def ev_quote(q: dict) -> str:
    """A verbatim fragment of a document by the ag02 rule: sha256 of the document text, start and length.
    mc_demo.check compares it with the document text at that place (board for_ag01/AI_quote_markup_from_ag02.md)."""
    return (f'<span class="quote" data-doc="{html.escape(q["doc"])}" data-at="{int(q["at"])}" '
            f'data-len="{int(q["len"])}">{html.escape(q["text"])}</span>')


EV_VALUE_COLUMN = 2   # origin table: document, field, value, ...


def _ev_span(ctx: Ctx, vm: dict, x: dict, k: int | None) -> str:
    """Quote cell: marked fragments (ag02 rule) with document hash and place, or the quote as a data string."""
    if k is None:
        return inline(ctx, text_of(x["source_span"]) if x.get("source_span") else spans("—"))
    out = []
    for m, q in enumerate(vm["quotes"][k]["parts"]):
        base = f"quotes.{k}.parts.{m}"
        place = spans(ctx.t("wb_ev_quote_doc"), " ", Code(q["doc"]), " ", ctx.t("wb_ev_quote_at"), " ",
                      *_ev_num(ctx, vm, f"{base}.at", "wb_ev_quote_at"), ", ", ctx.t("wb_ev_quote_len"), " ",
                      *_ev_num(ctx, vm, f"{base}.len", "wb_ev_quote_len"))
        out.append(ev_quote(q) + f'<small class="kd">{inline(ctx, place)}</small>')
    return "<br>".join(out)


def _ev_origin_row(ctx: Ctx, vm: dict, path: str, x: dict, k: int | None) -> list[str]:
    if "field" in x:
        where, key = [Code(x["field"])], "value"
    else:
        where, key = spans(Date(x["month"]), *([" ", *name(x["supplier"])] if x.get("supplier") else [])), "qty"
    cells = [[Code(x["doc_id"])], where, _ev_num(ctx, vm, f"{path}.{key}", "wb_ev_value"),
             [Code(x["source"])] if x.get("source") else spans(ctx.t("wb_ev_no_origin"))]
    return [*(inline(ctx, c) for c in cells), _ev_span(ctx, vm, x, k),
            inline(ctx, text_of(x["doc_ref"]) if x.get("doc_ref") else spans("—"))]


def _ev_origin(ctx: Ctx, vm: dict) -> str:
    """Show the origin of every number of every check: document, field or series month, value, source fields.

    Quote cells are HTML (marked fragments), so this table is assembled here with the same classes as render.table.
    """
    t = ctx.t
    marked = {(q["check"], q["input"]): k for k, q in enumerate(vm.get("quotes") or [])}
    rows = [_ev_origin_row(ctx, vm, f"result.checks.{i}.inputs.{j}", x, marked.get((i, j)))
            for i, ch in enumerate(vm["result"]["checks"]) for j, x in enumerate(ch["inputs"])]
    if not rows:
        return p(ctx, t("wb_ev_no_inputs"), cls="note")
    header = [t("wb_ev_doc"), t("wb_ev_field"), t("value"), t("wb_ev_source"), t("wb_ev_span"), t("wb_ev_ref")]
    num = (' class="r"', "")   # value column right-aligned, as render.table numeric=(EV_VALUE_COLUMN,)
    head = "".join(f"<th{num[i != EV_VALUE_COLUMN]}>{html.escape(x)}</th>" for i, x in enumerate(header))
    body = "".join("<tr>" + "".join(f"<td{num[i != EV_VALUE_COLUMN]}>{c}</td>" for i, c in enumerate(r)) + "</tr>"
                   for r in rows)
    return f'<div class="tw"><table class="data"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _ev_claim(ctx: Ctx, vm: dict) -> str:
    t, r = ctx.t, vm["result"]
    m = r["metric"]
    head = _ev_hero(ctx, r["status"], _ev_text(ctx, r, "status_label"),
                    spans(t("wb_ev_claim"), " ", Code(r["claim_id"])))
    facts = kv(ctx, [(t("wb_ev_type"), [Code(r["type"])]), (t("wb_ev_statement"), [Code(r["statement_id"])]),
                     (t("wb_ev_metric"), spans(Code(m["operator"]), " ",
                                               *_ev_num(ctx, vm, "result.metric.value", "wb_ev_metric"))),
                     (t("wb_ev_tolerance"), _ev_num(ctx, vm, "result.metric.tolerance", "wb_ev_tolerance")),
                     (t("wb_ev_period"), spans(Date(m["period"]["from"]), " — ", Date(m["period"]["to"]))),
                     (t("wb_ev_status_reasons"), _codes(r["status_reasons"]))], "inlinekv")
    return head + facts


def ev_result(ctx: Ctx, res: dict) -> str:
    t, vm, r = ctx.t, res["docs"]["wbev"], res["result"]
    raw = (f'<details class="record"><summary><span class="pm" aria-hidden="true"></span>{html.escape(t("wb_raw"))}'
           f'</summary>' + tree(ctx, "wbev", vm, r, "result") + "</details>")
    if vm["status"] != "checked":
        return refusal_hero(ctx, r) + raw
    case, cs = vm["case"], vm["company_status"]
    out = [plaque(ctx, "synthetic", *text_of(case["synthetic_note_ru"]))] if case["synthetic"] else []
    out.append(_ev_hero(ctx, cs["status"], _ev_text(ctx, cs, "status_label"),
                        spans(t("wb_ev_company_status"), " ", Code(cs["company_id"]), " ", *name(cs["name_ru"]))))
    claim_rows = [[[Code(c["claim_id"])], [Code(c["type"])], _ev_text(ctx, c, "status_label"),
                   _codes(c["reason_codes"])] for c in vm["claims"]]
    header = [t("wb_ev_claim"), t("wb_ev_type"), t("wb_ev_status"), t("wb_ev_reasons")]
    out += [section(ctx, t("wb_ev_claims"), table(ctx, header, claim_rows, cls="data")),
            section(ctx, t("wb_ev_claim"), _ev_claim(ctx, vm)),
            section(ctx, t("wb_ev_checks"), f'<div class="px-grid ev-checks">{_ev_checks(ctx, vm)}</div>'),
            section(ctx, t("wb_ev_docs"), _ev_documents(ctx, vm)),
            section(ctx, t("wb_ev_origin"), _ev_origin(ctx, vm))]
    if r["missing"]:
        items = [spans(Code(x["reason_code"]), " ", *text_of(x["what_ru"]), " — ", *text_of(x["why_ru"]))
                 for x in r["missing"]]
        out.append(section(ctx, t("wb_ev_missing"), ul(ctx, items)))
    notes = [_ev_text(ctx, n, "text") for n in r["notes"]]
    out.append(section(ctx, t("wb_ev_scope"), (ul(ctx, notes) if notes else "")
                       + p(ctx, *_ev_text(ctx, r, "scope_note"), cls="note")))
    return "".join(out) + raw


# ---------- AI: document input of the EV check (mc_ai, M3): markup only ----------
#
# Parameters, the screen document and the journal params come from mc_demo.ai_input; this part renders them.


def ai_quote(sha: str, text: str, span: list, tag: str = "span") -> str:
    """A verbatim fragment of the document: mc_demo.check compares it with the document text at that place."""
    start, length = span
    return (f'<{tag} class="quote" data-doc="{html.escape(sha)}" data-at="{int(start)}" data-len="{int(length)}">'
            f"{html.escape(text[start:start + length])}</{tag}>")


def _ai_table(header: list, rows: list, cls: str = "data") -> str:
    """Table of pre-rendered cells (quote elements are HTML, not inline items)."""
    head = "".join(f"<th>{x}</th>" for x in header)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="tw"><table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _ai_value(ctx: Ctx, doc: dict, base: str, x: dict) -> str:
    v = x.get("value")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        items = _num(ctx, "wbai", doc, base + ".value", ctx.t("wb_ai_value"))
    else:
        items = text_of(v)
    if x.get("unit"):
        items = spans(*items, " ", *name(x["unit"]))
    return inline(ctx, items)


def _ai_rej_href(rej: list, i: int) -> str:
    return ",".join(str(k) for k in sorted(set(rej) ^ {i}))


def ai_form(ctx: Ctx, form: dict, res: dict) -> str:
    t, f, doc = ctx.t, form["ai"], res["docs"]["wbai"]
    drop_doc = "w.a.rej w.a.ok w.a.co w.a.kind w.am.text"
    files = [pick("w.a.doc", x["name"], inline(ctx, name(x["name"])) +
                  ("" if x["known"] else " " + badge(t("wb_ai_new"), "syn")), x["name"] == f["doc"], drop=drop_doc,
                  cls="sm") for x in doc["inbox"]]
    out = [f'<p class="ctl-name">{html.escape(t("wb_ai_inbox"))}</p>',
           f'<div class="picks col">{"".join(files)}</div>' if files else p(ctx, t("wb_ai_empty_inbox"), cls="note"),
           p(ctx, t("wb_ai_inbox_note"), cls="note")]
    modes = [pick("w.a.mode", m, html.escape(t("wb_ai_mode_" + m)), m == f["mode"], drop="w.a.rej w.a.ok w.am.text",
                  cls="sm") for m in doc["modes"]]
    out += [f'<p class="ctl-name">{html.escape(t("wb_ai_mode"))}</p><div class="picks col">{"".join(modes)}</div>']
    if not doc["live_allowed"]:
        out.append(p(ctx, t("wb_ai_live_off"), cls="note"))
    if doc["file"] and not doc["file"]["known"]:
        cos = [pick("w.a.co", c["company_id"], inline(ctx, spans(Code(c["company_id"]), " ", *name(c["name_ru"]))),
                    c["company_id"] == f["co"], drop="w.a.rej w.a.ok", cls="sm") for c in doc["companies"]]
        kinds = [pick("w.a.kind", k, inline(ctx, [Code(k)]), k == f["kind"], drop="w.a.rej w.a.ok", cls="sm")
                 for k in doc["kinds"]]
        out += [f'<p class="ctl-name">{html.escape(t("wb_ai_company"))}</p><div class="picks col">{"".join(cos)}</div>',
                f'<p class="ctl-name">{html.escape(t("wb_ai_kind"))}</p><div class="picks col">{"".join(kinds)}</div>',
                p(ctx, t("wb_ai_meta_note"), cls="note")]
    if f["mode"] == "manual":
        title = t("wb_ai_manual_title")
        out.append(f'<label class="ctl num-in"><span class="ctl-name">{html.escape(title)}</span>'
                   f'<input type="text" autocomplete="off" spellcheck="false" maxlength="{ai_input.MANUAL_MAX}" '
                   f'data-text="1" data-param="w.am.text" aria-label="{html.escape(title)}"></label>'
                   + p(ctx, t("wb_ai_manual_note"), cls="note"))
    return "".join(out)


def _ai_proposal(ctx: Ctx, doc: dict, f: dict) -> str:
    t, prop, fl = ctx.t, doc["proposal"], doc["file"]
    sha, text = fl["doc_sha256"], fl["text"]
    out = []
    if prop["fallback"]:
        out.append(f'<p class="origin-note warn">{html.escape(t("wb_ai_fallback"))}: '
                   f'{inline(ctx, [Code(prop["fallback"]["code"])])}</p>')
    out.extend(f'<p class="origin-note warn">{inline(ctx, text_of(w["message_ru"]))}</p>'
               for w in prop["text_warnings"])
    rows = []
    for i, x in enumerate(prop["accepted"]):
        off = i in f["rej"]
        quote = ai_quote(sha, text, x["span"]) if x["span"] else inline(ctx, spans("—"))
        label = t("wb_ai_restore") if off else t("wb_ai_reject")
        decision = (pick("w.a.rej", _ai_rej_href(f["rej"], i), html.escape(label), off, drop="w.a.ok", cls="sm")
                    + (" " + badge(t("wb_ai_rejected_by_you"), "syn") if off else ""))
        note = inline(ctx, text_of(x["note"])) if x.get("note") else ""
        rows.append([inline(ctx, [Code(x["path"])]), _ai_value(ctx, doc, f"proposal.accepted.{i}", x),
                     quote + (f" <small class=\"kd\">{note}</small>" if note else ""), decision])
    header = [html.escape(t(k)) for k in ("wb_ai_path", "wb_ai_value", "wb_ai_quote", "wb_ai_decision")]
    out.append(section(ctx, t("wb_ai_accepted"), _ai_table(header, rows) if rows else p(ctx, t("wb_ai_no_fields")),
                       numbered=True))
    if prop["rejected"]:
        rrows = []
        for i, x in enumerate(prop["rejected"]):
            if x["span"]:
                quote = ai_quote(sha, text, x["span"])
            else:
                quote = inline(ctx, text_of(x["quote"])) if x.get("quote") else inline(ctx, spans("—"))
            rrows.append([inline(ctx, [Code(str(x["path"]))]) if x.get("path") else inline(ctx, spans("—")),
                          _ai_value(ctx, doc, f"proposal.rejected.{i}", x), quote,
                          inline(ctx, spans(Code(x["reason_code"]), " ", *text_of(x["reason_ru"])))])
        header = [html.escape(t(k)) for k in ("wb_ai_path", "wb_ai_value", "wb_ai_quote", "wb_ai_reason")]
        out.append(section(ctx, t("wb_ai_rejected"), _ai_table(header, rrows), numbered=True))
    confirm = pick("w.a.ok", "1", html.escape(t("wb_ai_confirm")), f["ok"], cls="go")
    out.append(f'<p>{confirm}</p>' + p(ctx, t("wb_ai_confirm_note"), cls="note"))
    return "".join(out)


def _ai_ev(ctx: Ctx, doc: dict) -> str:
    t, c = ctx.t, doc["confirmed"]
    facts = kv(ctx, [(t("wb_ai_confirmed"), _num(ctx, "wbai", doc, "confirmed.confirmed", t("wb_ai_confirmed"))),
                     (t("wb_ai_rejected_by_you"), _codes(c["rejected_by_specialist"]))])
    if doc["ev"] is None:
        errs = [spans(Code(e["code"]), " ", *text_of(e["path"])) for e in c["schema_errors"]]
        return section(ctx, t("wb_ai_result"), facts + p(ctx, t("wb_ai_not_ready")) + (ul(ctx, errs) if errs else ""),
                       numbered=True)
    ev = doc["ev"]
    if ev["case_refused"]:
        refusal = ev["case_refused"]
        return section(ctx, t("wb_ai_result"), facts + p(ctx, t("wb_ai_refused"), " ",
                                                         *_codes([refusal.get("refusal_code") or "refused"])),
                       numbered=True)
    rows = [[[Code(x["claim_id"])], [Code(x["status"])], _codes(x["status_reasons"]), _codes(x["missing"])]
            for x in ev["claims"]]
    header = [t("wb_ai_claim"), t("wb_ai_status"), t("wb_ai_reasons"), t("wb_ai_missing")]
    warn = [text_of(w["message_ru"]) for w in c["warnings"]]
    return section(ctx, t("wb_ai_result"), facts + table(ctx, header, rows, cls="data")
                   + (ul(ctx, warn) if warn else "") + p(ctx, t("wb_ai_ev_note"), cls="note"), numbered=True)


def ai_result(ctx: Ctx, form: dict, res: dict) -> str:
    t, f, doc = ctx.t, form["ai"], res["docs"]["wbai"]
    if doc["file"] is None:
        return p(ctx, t("wb_ai_pick_doc"), cls="note")
    fl = doc["file"]
    facts = kv(ctx, [(t("wb_ai_file"), name(fl["name"])), (t("wb_ai_format"), [Code(fl["format"])]),
                     (t("wb_ai_chars"), _num(ctx, "wbai", doc, "file.chars", t("wb_ai_chars"))),
                     (t("wb_ai_doc_hash"), [Lit(fl["doc_sha256"])])])
    if doc["proposal"]:
        prop = doc["proposal"]
        facts += kv(ctx, [(t("wb_ai_source"), [Code(prop["source"])]),
                          (t("wb_ai_model"), name(prop["model"]) if prop["model"] else spans("—")),
                          (t("wb_ai_answer"), [Lit(prop["answer_sha256"])])])
    text_block = (f'<details class="record"><summary>{html.escape(t("wb_ai_text"))}</summary>'
                  + ai_quote(fl["doc_sha256"], fl["text"], [0, len(fl["text"])], tag="pre") + "</details>")
    out = [section(ctx, t("wb_ai_document"), facts + text_block, numbered=True)]
    if doc["error"]:
        err = inline(ctx, spans(Code(doc["error"]["code"]), " ", *text_of(doc["error"]["message_ru"])))
        out.append(f'<div class="hero refusal small"><div class="status">{html.escape(t("wb_ai_error"))}</div>'
                   f'<p class="kind">{err}</p></div>')
    elif doc["status"] == "need_meta":
        out.append(p(ctx, t("wb_ai_meta_note"), cls="note"))
    elif doc["status"] == "need_manual":
        out.append(p(ctx, t("wb_ai_manual_note"), cls="note"))
    if doc["mode"] == "manual":
        notes = ([t("wb_ai_no_record_manual")] if doc["fallback"] else []) + [t("wb_ai_not_applied")]
        out.append(f'<div class="hero small"><div class="status">{html.escape(t("wb_ai_not_applied_title"))}</div>'
                   + "".join(p(ctx, x, cls="kind") for x in notes) + "</div>")
    if doc["proposal"]:
        out.append(_ai_proposal(ctx, doc, f))
    if doc["confirmed"]:
        out.append(_ai_ev(ctx, doc))
    return "".join(out)


# ---------- AIS: company statement -> claims (mc_ai.statement): markup only ----------
#
# Parameters, the screen document and the journal params come from mc_demo.ais_input; this part renders them.


def ais_form(ctx: Ctx, form: dict, res: dict) -> str:
    t, f, doc = ctx.t, form["ais"], res["docs"]["wbais"]
    drop_all = "w.s.text w.s.rej w.s.ok w.s.co w.s.lang"
    demos = [pick("w.s.demo", d["id"], inline(ctx, [Code(d["id"])]), d["id"] == f["demo"], drop=drop_all, cls="sm")
             for d in doc["demos"]]
    title = t("wb_ais_text")
    out = [f'<p class="ctl-name">{html.escape(t("wb_ais_demo"))}</p><div class="picks col">{"".join(demos)}</div>',
           (f'<label class="ctl num-in"><span class="ctl-name">{html.escape(title)}</span>'
            f'<input type="text" autocomplete="off" spellcheck="true" maxlength="{ais_input.st.MAX_CHARS}" '
            f'data-text="1" data-param="w.s.text" aria-label="{html.escape(title)}"></label>'),
           p(ctx, t("wb_ais_text_note"), cls="note")]
    langs = [pick("w.s.lang", x, html.escape(t("wb_ais_lang_" + x)), x == f["lang"], drop="w.s.rej w.s.ok", cls="sm")
             for x in doc["langs"]]
    modes = [pick("w.s.mode", m, html.escape(t("wb_ais_mode_" + m)), m == f["mode"], drop="w.s.rej w.s.ok", cls="sm")
             for m in doc["modes"]]
    cos = [pick("w.s.co", c["company_id"], inline(ctx, spans(Code(c["company_id"]), " ", *name(c["name_ru"]))),
                c["company_id"] == doc["company"], drop="w.s.ok", cls="sm") for c in doc["companies"]]
    out += [f'<p class="ctl-name">{html.escape(t("wb_ais_lang"))}</p><div class="picks col">{"".join(langs)}</div>',
            f'<p class="ctl-name">{html.escape(t("wb_ai_mode"))}</p><div class="picks col">{"".join(modes)}</div>']
    if not doc["live_allowed"]:
        out.append(p(ctx, t("wb_ai_live_off"), cls="note"))
    out += [f'<p class="ctl-name">{html.escape(t("wb_ai_company"))}</p><div class="picks col">{"".join(cos)}</div>',
            p(ctx, t("wb_ais_company_note"), cls="note")]
    return "".join(out)


def _ais_quote(q: str | None, number: list) -> list:
    """A quote of the statement: the verbatim string of the result (a data string, not a code).

    A quote that is only a number (the rule parser quotes the digits alone) is the value itself: shown with its source.
    """
    if not q:
        return spans("—")
    return number if PLAIN_NUMBER.fullmatch(q.strip()) else [Lit(q)]


def _ais_value(ctx: Ctx, doc: dict, base: str, x: dict) -> str:
    v = x.get("value")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        items = _num(ctx, "wbais", doc, base + ".value", ctx.t("wb_ai_value"))
    else:
        items = text_of(v)
    if x.get("unit"):
        items = spans(*items, " ", *name(x["unit"]))
    return inline(ctx, items)


def _ais_claim(ctx: Ctx, doc: dict, f: dict, i: int, c: dict) -> str:
    t, base = ctx.t, f"proposal.claims.{i}"
    rows = [[inline(ctx, [Code(x["path"])]), _ais_value(ctx, doc, f"{base}.accepted.{j}", x),
             inline(ctx, _ais_quote(x.get("quote"), _num(ctx, "wbais", doc, f"{base}.accepted.{j}.value",
                                                         t("wb_ai_quote"))))] for j, x in enumerate(c["accepted"])]
    header = [html.escape(t(k)) for k in ("wb_ai_path", "wb_ai_value", "wb_ai_quote")]
    body = _ai_table(header, rows) if rows else p(ctx, t("wb_ai_no_fields"))
    if c["rejected"]:
        rrows = [[inline(ctx, [Code(str(x["path"]))]) if x.get("path") else inline(ctx, spans("—")),
                  _ais_value(ctx, doc, f"{base}.rejected.{j}", x),
                  inline(ctx, _ais_quote(x.get("quote"), spans("—"))),
                  inline(ctx, spans(Code(x["reason_code"]), " ", *text_of(x["reason_ru"])))]
                 for j, x in enumerate(c["rejected"])]
        header = [html.escape(t(k)) for k in ("wb_ai_path", "wb_ai_value", "wb_ai_quote", "wb_ai_reason")]
        body += p(ctx, t("wb_ai_rejected")) + _ai_table(header, rrows)
    m = c["market"]
    form_rows = []
    for k, v in m["form"].items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            val = _num(ctx, "wbais", doc, f"{base}.market.form.{k}", t("wb_ai_value"))
        else:
            val = [Code(v)] if k in ("direction", "unit", "qualifier") else text_of(v)
        form_rows.append((k, val))
    market = kv(ctx, [*form_rows, (t("wb_ais_missing"), _codes(m["missing"])), (t("wb_ais_notes"), _codes(m["notes"]))])
    link = wb_href(ctx, **{"w.fn": "claim", **{f"w.c.lk.{k}": str(v) for k, v in c["market_link"].items()}})
    market += (f'<p><a class="go" data-go="claim" href="{link}">{html.escape(t("wb_ais_to_f5"))}</a></p>')
    off = c["index"] in f["rej"]
    decision = (pick("w.s.rej", _ai_rej_href(f["rej"], c["index"]), html.escape(t("wb_ai_restore" if off else
                                                                                  "wb_ai_reject")), off,
                     drop="w.s.ok", cls="sm") + (" " + badge(t("wb_ai_rejected_by_you"), "syn") if off else ""))
    head = kv(ctx, [(t("wb_ais_type"), [Code(c["type"])] if c["type"] else spans("—"))])
    body += p(ctx, t("wb_ais_market_form")) + market + f"<p>{decision}</p>"
    return section(ctx, t("wb_ais_claim"), head + body, numbered=True)


def _ais_checked(ctx: Ctx, doc: dict) -> str:
    t, ch = ctx.t, doc["checked"]
    rows = []
    for k, r in enumerate(ch["results"]):
        mk, ev = r["market"], r["ev"]
        rec = (_num(ctx, "wbais", doc, f"checked.results.{k}.market.recomputed", t("wb_ais_recomputed"))
               if mk.get("recomputed") is not None else spans("—"))
        kind = doc["proposal"]["claims"][r["index"]]["type"]
        rows.append([[Code(kind)] if kind else spans("—"),
                     [Code(mk["verdict"] or mk["status"])], rec, _codes(mk.get("missing") or []),
                     [Code(ev["status"])], [Code(ev.get("plan_claim_id") or ev.get("reason") or "—")],
                     _codes(ev.get("missing") or [])])
    header = [t("wb_ais_type"), t("wb_ais_market"), t("wb_ais_recomputed"), t("wb_ais_missing"), t("wb_ais_ev"),
              t("wb_ais_plan"), t("wb_ai_missing")]
    facts = kv(ctx, [(t("wb_ai_company"), [Code(ch["company"])] if ch["company"] else spans("—")),
                     (t("wb_ai_rejected_by_you"), _codes([doc["proposal"]["claims"][i]["type"] or "rules"
                                                          for i in ch["rejected_by_specialist"]]))])
    return section(ctx, t("wb_ais_result"), facts + table(ctx, header, rows, cls="data")
                   + p(ctx, t("wb_ais_result_note"), cls="note"), numbered=True)


def ais_result(ctx: Ctx, form: dict, res: dict) -> str:
    t, f, doc = ctx.t, form["ais"], res["docs"]["wbais"]
    if doc["text"] is None:
        return p(ctx, t("wb_ais_pick"), cls="note")
    facts = [(t("wb_ais_lang"), [Code(doc["lang"])])]
    prop = doc["proposal"]
    if prop:
        facts += [(t("wb_ai_source"), [Code(prop["source"])]),
                  (t("wb_ai_model"), name(prop["model"]) if prop["model"] else spans("—")),
                  (t("wb_ais_text_hash"), [Lit(prop["text_sha256"])]),
                  (t("wb_ai_answer"), [Lit(prop["answer_sha256"])] if prop["answer_sha256"] else spans("—"))]
    text_block = (f'<details class="record"><summary>{html.escape(t("wb_ais_text"))}</summary>'
                  f'{p(ctx, "", *text_of(doc["text"]))}</details>')
    out = [section(ctx, t("wb_ais_statement"), kv(ctx, facts) + text_block, numbered=True)]
    if doc["error"]:
        err = inline(ctx, spans(Code(doc["error"]["code"]), " ", *text_of(doc["error"]["message_ru"])))
        out.append(f'<div class="hero refusal small"><div class="status">{html.escape(t("wb_ai_error"))}</div>'
                   f'<p class="kind">{err}</p></div>')
        return "".join(out)
    if prop["fallback"]:
        out.append(f'<p class="origin-note warn">{html.escape(t("wb_ais_fallback"))}: '
                   f'{inline(ctx, [Code(prop["fallback"]["code"])])}</p>')
    out.extend(f'<p class="origin-note warn">{inline(ctx, text_of(w["message_ru"]))}</p>'
               for w in prop["text_warnings"])
    out += [_ais_claim(ctx, doc, f, i, c) for i, c in enumerate(prop["claims"])]
    if not prop["claims"]:
        out.append(p(ctx, t("wb_ais_no_claims"), cls="note"))
    confirm = pick("w.s.ok", "1", html.escape(t("wb_ais_confirm")), f["ok"], cls="go")
    out.append(f"<p>{confirm}</p>" + p(ctx, t("wb_ais_confirm_note"), cls="note"))
    if doc["checked"]:
        out.append(_ais_checked(ctx, doc))
    return "".join(out)


# ---------- обзор F3 и сводка результата F3 (T-UI-1) ----------

OVERVIEW_SCHEMA = "mc_mvp.screening_overview/0.1"
SCREEN_SCHEMA = "mc_mvp.screening_live/0.1"


def wb_href(ctx: Ctx, **params: str) -> str:
    """Адрес страницы рабочего места: обычная ссылка, работает без сценариев страницы."""
    return html.escape("/?" + urlencode({"screen": "workbench", "lang": ctx.lang, **params}))


def _num(ctx: Ctx, key: str, doc, path: str, what: str, decimals: int | None = None) -> list:
    n = live_number(ctx, key, doc, path, what, decimals)
    return [n] if n is not None else spans("—")


def _status_text(ctx: Ctx, status) -> list:
    return spans(ctx.t("wb_st_" + status)) if status in ("signal", "no_signal", "refused") else text_of(status)


def _hero(ctx: Ctx, status: str, lead) -> str:
    kind = "refusal" if status == "refused" else "result"
    return (f'<div class="hero {kind} small"><div class="status">{inline(ctx, _status_text(ctx, status))}</div>'
            f'<p class="kind">{inline(ctx, lead)}</p></div>')


def _row_links(ctx: Ctx, row: dict, window: dict) -> str:
    """«Исследовать эту пару» — F4 той же пары, годовое окно с концом окна обзора; «Подробно» — F3 на окне обзора."""
    t, pid, end = ctx.t, row["pair_id"], window["end"]
    out = []
    if pid in _pairs() and end in _windows(pid, int(INV_LEN)):
        href = wb_href(ctx, **{"w.fn": "inv", "w.pair": pid, "w.len": INV_LEN, "w.end": end})
        out.append(f'<a class="go" data-go="inv" data-pair="{html.escape(pid)}" href="{href}">'
                   f'{html.escape(t("wb_ov_investigate"))}</a>'
                   f'<small class="kd">{inline(ctx, spans(t("wb_ov_investigate_note"), " ", Date(end)))}</small>')
    else:
        out.append(f'<small class="kd">{html.escape(t("wb_ov_no_window"))}</small>')
    if row.get("input_id") and row.get("output_id"):
        href = wb_href(ctx, **{"w.fn": "screen", "w.in": row["input_id"], "w.out": row["output_id"],
                               "w.from": window["start"], "w.to": end})
        out.append(f'<a class="go" data-go="screen" data-pair="{html.escape(pid)}" href="{href}">'
                   f'{html.escape(t("wb_ov_details"))}</a>')
    return "<br>".join(out)


def _quality(ctx: Ctx, key: str, doc: dict) -> str:
    """Справка о качестве: только измеренные доли из файлов W2 (calibration результата), с источником каждого числа."""
    t, cal = ctx.t, doc.get("calibration")
    if not isinstance(cal, dict):
        return ""
    base = "calibration.false_signals.per_family_any"
    items = [spans(t("wb_ov_false"), ": ", *_num(ctx, key, doc, base + ".numerator", "calibration"), " ", t("wb_ov_of"),
                   " ", *_num(ctx, key, doc, base + ".denominator", "calibration"), SEP, t("wb_ov_bound"), " ",
                   *_num(ctx, key, doc, base + ".upper_95", "calibration", 3))]
    for j, e in enumerate(cal["power"]["by_effect"]):
        path = f"calibration.power.by_effect.{j}"
        items.append(spans(t("wb_ov_power"), " ", code(e["world"]), SEP, t("wb_ov_asym"), " ",
                           *_num(ctx, key, doc, path + ".asymmetry_mean", "calibration", 2), ": ",
                           *_num(ctx, key, doc, path + ".numerator", "calibration"), " ", t("wb_ov_of"), " ",
                           *_num(ctx, key, doc, path + ".denominator", "calibration"), SEP, t("wb_ov_bound"), " ",
                           *_num(ctx, key, doc, path + ".upper_95", "calibration", 3)))
    src = cal.get("source") or {}
    return section(ctx, t("wb_ov_quality"), p(ctx, t("wb_ov_quality_note"), " ", code(src.get("path", "")), cls="note")
                   + ul(ctx, items), numbered=True)


def _facts(ctx: Ctx, key: str, doc: dict, r: dict) -> str:
    """Подпись над таблицей (решение владельца): какая семья зарегистрирована до просмотра данных. Тексты — из ответа
    screening_live (пометка семьи, источник, раскрытие), числа — с источником в ответе."""
    t, what = ctx.t, "screening_live.run_all"
    fams = {f["id"]: (i, f) for i, f in enumerate(r["families"])}
    items = []
    if "w9_declared" in fams:
        i, f = fams["w9_declared"]
        items.append(spans(strong(t("wb_ov_fact_w9")), " ", *code(f["id"]), " (", *_num(ctx, key, doc, f"families.{i}.size",
                                                                                      what), " ", t("wb_ov_family_size"),
                           "): ", *code(f["source"]), " — ", *name(f["selection"])))
    if "econ_declared" in fams:
        i, f = fams["econ_declared"]
        told = [x for x in r["rows"] if x.get("disclosure")]
        items.append(spans(strong(t("wb_ov_fact_econ")), " ", *code(f["id"]), " (",
                           *_num(ctx, key, doc, f"families.{i}.size", what), " ", t("wb_ov_family_size"), "): ",
                           *code(f["source"]), " — ", *name(f["selection"]), SEP, t("wb_ov_fact_econ_text"),
                           *sum(([" ", *code(x["pair_id"]), " — ", *name(x["disclosure"])] for x in told), [])))
    items.append(spans(strong(t("wb_ov_fact_all")), " (", *_num(ctx, key, doc, "table_wide.size", what), " ",
                       t("wb_ov_table_pairs"), "): ", t("wb_ov_fact_all_text")))
    return (f'<div class="facts"><h3>{html.escape(t("wb_ov_facts"))}</h3>' + ul(ctx, items)
            + p(ctx, strong(t("wb_ov_fact_rule"))) + "</div>")


def overview_result(ctx: Ctx, form: dict, res: dict) -> str:
    t, r = ctx.t, res["result"]
    key, doc = "wbovr", res["docs"]["wbovr"]
    if r.get("schema") != OVERVIEW_SCHEMA:            # модуля нет или он упал: заглушка или отказ с причиной
        return refusal_hero(ctx, r)
    if r["status"] != "ok":
        why = r.get("refusal_reason") or {}
        return (f'<div class="hero refusal small"><div class="status">{html.escape(t("wb_ov_refused"))}</div>'
                f'<p class="kind">{inline(ctx, spans(*text_of(why.get("text")), SEP, *text_of(why.get("detail"))))}</p></div>')
    what = "screening_live.run_all"
    w = r["window"]
    counts = spans(t("wb_st_signal"), ": ", *_num(ctx, key, doc, "counts.signal", what), SEP, t("wb_st_no_signal"), ": ",
                   *_num(ctx, key, doc, "counts.no_signal", what), SEP, t("wb_st_refused"), ": ",
                   *_num(ctx, key, doc, "counts.refused", what))
    hero = (f'<div class="hero result small"><div class="status">{html.escape(t("wb_ov_counts"))}</div>'
            f'<p class="kind">{inline(ctx, counts)}</p></div>')
    fams = [spans(code(f["id"]), " — ", *_num(ctx, key, doc, f"families.{i}.size", what), " ", t("wb_ov_family_size"),
                  SEP, *name(f["selection"])) for i, f in enumerate(r["families"])]
    head = kv(ctx, [
        (t("wb_ov_window"), spans(Date(w["start"]), " — ", Date(w["end"]), SEP,
                                  *_num(ctx, key, doc, "window.n_months", what), " ", t("wb_months"))),
        (t("wb_ov_families"), spans(*sum(([*x, "; "] for x in fams), [])[:-1])),
        (t("wb_ov_table_wide"), spans(*_num(ctx, key, doc, "table_wide.size", what), " ", t("wb_ov_table_pairs"), SEP,
                                      *_num(ctx, key, doc, "table_wide.signals_at_alpha", what), " ",
                                      t("wb_ov_table_signals"), SEP, *name(r["table_wide"]["what"]))),
    ], "inlinekv")
    lead = (f'<section class="panel wbhead"><p class="big">{inline(ctx, name(r["notice"]))}</p>{head}</section>')
    header = [t("wb_ov_col_pair"), t("wb_ov_col_origin"), t("wb_ov_col_status"), t("wb_ov_col_p"),
              t("wb_ov_col_p_family"), t("wb_ov_col_p_table"), t("wb_ov_col_reason"), t("wb_ov_col_go")]
    numeric = (3, 4, 5)
    body, group = [], None
    for i, row in enumerate(r["rows"]):
        fam = row.get("family") or ""
        g = "w9" if fam == "w9_declared" else "econ" if fam == "econ_declared" else "other"
        if g != group:
            group = g
            body.append(f'<tr class="grp"><th colspan="{len(header)}">{html.escape(t("wb_ov_group_" + g))}</th></tr>')
        origin = spans(*name(row.get("selection") or ""), Tid(" ", *code(row.get("origin") or "")))
        if row.get("disclosure"):
            origin = spans(*origin, " ", strong(t("wb_ov_disclosure")), ": ", *name(row["disclosure"]))
        reasons = (row.get("refusal") or {}).get("reasons") or []
        cells = [spans(*name(row.get("output_name") or ""), " ← ", *name(row.get("input_name") or ""),
                       Tid(" ", *code(row["pair_id"]))),
                 origin, _status_text(ctx, row["status"]),
                 _num(ctx, key, doc, f"rows.{i}.p_value", what),
                 spans(*_num(ctx, key, doc, f"rows.{i}.p_holm", what), " ", *code(row.get("family") or "")),
                 _num(ctx, key, doc, f"rows.{i}.p_holm_table", what),
                 spans(*sum(([*code(x), " "] for x in reasons), [])) if reasons else spans("—")]
        tds = "".join(f'<td{" class=\"r\"" if j in numeric else ""}>{inline(ctx, c)}</td>' for j, c in enumerate(cells))
        body.append(f'<tr data-pair="{html.escape(row["pair_id"])}" data-status="{html.escape(row["status"])}">{tds}'
                    f'<td>{_row_links(ctx, row, w)}</td></tr>')
    ths = "".join(f'<th{" class=\"r\"" if j in numeric else ""}>{html.escape(x)}</th>' for j, x in enumerate(header))
    rows_html = (f'<div class="tw"><table class="data ovr"><thead><tr>{ths}</tr></thead>'
                 f'<tbody>{"".join(body)}</tbody></table></div>')
    parts = [hero, lead, section(ctx, t("wb_ov_rows"), _facts(ctx, key, doc, r) + rows_html, numbered=True),
             _quality(ctx, key, doc),
             section(ctx, t("wb_limits"), ul(ctx, [name(x) for x in r["limits"]]), cls="reallimits"),
             f'<details class="record"><summary>{html.escape(t("wb_raw"))}</summary>{tree(ctx, key, doc, r)}</details>']
    return "".join(parts)


def screen_result(ctx: Ctx, form: dict, res: dict) -> str:
    """F3: сводный блок сверху (статус, p, обе поправки, окно, notice, limits), запись модуля как есть — ниже."""
    t, r = ctx.t, res["result"]
    if r.get("schema") != SCREEN_SCHEMA:
        return module_result(ctx, res, "wbscr", t("wb_fn_screen"))
    key, doc, what = "wbscr", res["docs"]["wbscr"], "screening_live.run"
    ovr = res["docs"].get("wbovr") if isinstance(res["docs"].get("wbovr"), dict) else {}
    pid = (r.get("pair") or {}).get("pair_id")
    idx = next((i for i, row in enumerate(ovr.get("rows") or []) if pid and row.get("pair_id") == pid), None)
    w = r.get("window") or {}
    start, end = w.get("start") or r["request"]["start"], w.get("end") or r["request"]["end"]
    pair = r.get("pair") or {}
    table_p = (spans(*_num(ctx, "wbovr", ovr, f"rows.{idx}.p_holm_table", "screening_live.run_all"), " ",
                     t("wb_scr_table"), SEP, *_num(ctx, "wbovr", ovr, "table_wide.size", "screening_live.run_all"), " ",
                     t("wb_ov_table_pairs")) if idx is not None else spans("—"))
    why = r.get("refusal_reason") or {}
    rows = [
        (t("wb_pair"), spans(*name(pair.get("output_name") or ""), " ← ", *name(pair.get("input_name") or ""),
                             Tid(" ", *code(pid))) if pid else None),
        (t("wb_window"), spans(Date(start), " — ", Date(end), *([SEP, *_num(ctx, key, doc, "window.n_months", what), " ",
                                                                   t("wb_months")] if w else []))),
        (t("wb_ov_col_p"), _num(ctx, key, doc, "p_value", what)),
        (t("wb_ov_col_p_family"), spans(*_num(ctx, key, doc, "p_adjusted", what), " ", t("wb_scr_family"), SEP,
                                        *_num(ctx, key, doc, "holm.family_size", what), " ", t("wb_ov_family_size"))
         if r.get("holm") else spans("—")),
        (t("wb_ov_col_p_table"), table_p),
        (t("wb_scr_registered"), spans(*code(ovr["rows"][idx].get("family") or ""), " — ",
                                       *name(ovr["rows"][idx].get("selection") or ""), SEP, t("wb_ov_fact_all"), ": ",
                                       t("wb_ov_fact_all_text")) if idx is not None else None),
        (t("wb_scr_reason"), spans(*text_of(why.get("text")), *([SEP, *name(why["detail"])] if why.get("detail") else []))
         if r["status"] == "refused" else None),
    ]
    over = wb_href(ctx, **{"w.fn": "overview", "w.from": start, "w.to": end}) if start < end else None
    link = (f'<p><a class="go" data-go="overview" href="{over}">{html.escape(t("wb_scr_to_overview"))}</a></p>'
            if over else "")
    core_limits = (r.get("core") or {}).get("limits") or []
    summary = (_hero(ctx, r["status"], name(r["notice"]))
               + section(ctx, t("wb_scr_summary"), kv(ctx, rows, "inlinekv") + link
                         + f'<h3>{html.escape(t("wb_limits"))}</h3>' + ul(ctx, [name(x) for x in r["limits"]])
                         + (f'<h3>{html.escape(t("wb_scr_limits_core"))}</h3>' + ul(ctx, [name(x) for x in core_limits])
                            if core_limits else ""), numbered=True, cls="wbsum"))
    raw = section(ctx, t("wb_raw"), tree(ctx, key, doc, r), numbered=True)
    return summary + raw


BUILD_ROOT = wb.ROOT   # корень market-command; тесты подменяют его на временный каталог
_BUILD_ID = re.compile(r"[0-9a-f]{10}")


def build_id(root: Path | None = None) -> str | None:
    """Какая сборка запущена. По порядку: «<10 знаков HEAD git> (git)», если .git лежит в корне; иначе «<head> (BUILD.json)»
    из файла в корне распакованного пакета защиты; иначе HEAD git, если .git лежит уровнем выше (репозиторий, где проект —
    подкаталог market-command; BUILD.json в репозитории нет); иначе None («неизвестна»). BUILD.json важнее .git уровнем
    выше: пакет, распакованный внутри чужого репозитория, не должен показывать чужой HEAD. Любая ошибка даёт None.
    Пометка источника в скобках нужна ещё и потому, что голое число из 10 цифр проверка чисел не принимает за код."""
    root = Path(root) if root is not None else BUILD_ROOT

    def git_head() -> str | None:
        try:
            out = subprocess.run(["git", "-C", str(root), "rev-parse", "--short=10", "HEAD"], capture_output=True,
                                 text=True, timeout=5, check=True).stdout.strip()
            return f"{out} (git)" if _BUILD_ID.fullmatch(out) else None
        except (OSError, subprocess.SubprocessError):
            return None

    if (root / ".git").exists():
        head = git_head()
        if head:
            return head
    try:
        head = json.loads((root / "BUILD.json").read_text(encoding="utf-8")).get("head")
        if isinstance(head, str) and _BUILD_ID.fullmatch(head):
            return f"{head} (BUILD.json)"
    except (OSError, ValueError, AttributeError, RecursionError, MemoryError):
        pass
    if (root.parent / ".git").exists():
        return git_head()
    return None


def status_result(ctx: Ctx, res: dict) -> str:
    t, r = ctx.t, res["result"]
    key, doc = "wbst", res["docs"]["wbst"]
    fz = r["freeze"]
    kind = "result" if r["result"] == "PASS" else "alarm"
    hero = (f'<div class="hero {kind} small"><div class="status">{html.escape(t("wb_self_" + r["result"].lower()))}'
            f'</div><p class="kind">{html.escape(t("wb_self_lead"))}</p></div>')
    freeze = kv(ctx, [(t("wb_freeze"), spans(code(fz["manifest"]), SEP, name(fz["reason"]))),
                      (t("wb_files"), [live_number(ctx, key, doc, "freeze.files", "workbench.selfcheck")]),
                      (t("wb_root"), [Lit(fz["root"])] if fz.get("root") else None)])
    rows = [[code(d["file"]), spans(yes_no(ctx, d["present"])), [Lit(d["sha256"])] if d["sha256"] else spans("—"),
             spans(t("wb_match") if d["result"] == "PASS" else t("wb_mismatch"))] for d in r["data"]]
    data = table(ctx, [t("file"), t("wb_present"), t("hash"), t("wb_check")], rows, cls="data")
    build = r.get("build")
    ver = kv(ctx, [(Text(k), [Lit(str(v))] if v is not None else spans("—")) for k, v in r["versions"].items()]
             + [(Text(t("wb_build")), [Lit(build)] if build else spans(t("wb_build_unknown")))],
             "inlinekv")
    mrows = [[code(m["function"]), code(m["module"]), name(m["owner"]),
              spans(t("wb_ready") if m["state"] == "ready" else t("wb_in_dev")),
              name(m["interface"])] for m in r["modules"]]
    mods = table(ctx, [t("wb_fn"), t("wb_module"), t("wb_owner"), t("status"), t("wb_interface")], mrows, cls="data")
    ready = spans(live_number(ctx, key, doc, "modules_ready", "workbench.selfcheck"), " / ",
                  live_number(ctx, key, doc, "modules_total", "workbench.selfcheck"))
    if r.get("journal") is None:
        journal = p(ctx, t("wb_journal_off"), cls="note")
    else:
        def param(i: int, k: str, v) -> list:
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return [live_number(ctx, key, doc, f"journal.{i}.params.{k}", "workbench.Journal")]
            return scalar(ctx, key, doc, v, f"journal.{i}.params.{k}")

        jrows = [[[Lit(e["at"])] if e.get("at") else spans("—"), code(e.get("function") or "—"),
                  spans(*sum(([name(k)[0], " = ", *param(i, k, v), "; "]
                              for k, v in (e.get("params") or {}).items()), [])[:-1]) if e.get("params") else spans("—"),
                  text_of(e.get("status")), text_of(e.get("refusal_kind")),
                  [Lit(e["result_sha256"])] if e.get("result_sha256") else spans("—")]
                 for i, e in reversed(list(enumerate(r["journal"])))]
        journal = (kv(ctx, [(t("file"), [Lit(r["journal_file"])]),
                            (t("wb_entries"), [live_number(ctx, key, doc, "journal_entries", "workbench.Journal")])],
                      "inlinekv")
                   + p(ctx, t("wb_journal_note"), cls="note")
                   + table(ctx, [t("wb_at"), t("wb_fn"), t("wb_params"), t("status"), t("wb_refusal"), t("hash")],
                           jrows, cls="data"))
    return (hero + section(ctx, t("wb_self_title"), freeze + data, numbered=True)
            + section(ctx, t("wb_versions"), ver, numbered=True)
            + section(ctx, t("wb_modules"), p(ctx, t("wb_modules_ready"), ": ", ready) + mods, numbered=True)
            + section(ctx, t("wb_journal"), journal, numbered=True))


# ---------- дело F7: шаги текущей работы из журнала сервера (T-UI-2) ----------

CASE_MEMORY = 200          # сколько последних результатов шагов держится в памяти процесса; старшие — повтором
CASE_STEPS_MAX = 2000      # сколько шагов текущей работы показывается (отмеченные не вытесняются)
_CASE_LOCK = threading.Lock()


class CaseSession:
    """Шаги текущей работы этого сервера и отметки «в деле».

    Шаг записывается, только когда журнал включён: строка журнала (время, функция, адрес формы, sha256 результата)
    пишется тем же вызовом, результат — в память процесса. При сборке дела каждый отмеченный шаг сверяется со своей
    строкой журнала: строка должна быть в журнале после запуска сервера, sha256 результата — совпадать. Отметки тоже
    пишутся в журнал (функция F7), поэтому дело восстанавливается по журналу."""

    def __init__(self):
        self.lock = threading.Lock()
        self.steps: OrderedDict[int, dict] = OrderedDict()
        self.next_id = 1
        self.marked: list[int] = []

    def record(self, fn: str, form: dict, query: dict, result: dict, entry: dict) -> int:
        with self.lock:
            sid = self.next_id
            self.next_id += 1
            self.steps[sid] = {"id": sid, "fn": fn, "case_fn": CASE_FNS[fn], "function": entry["function"],
                               "request": form_params(form), "query": dict(entry["query"]), "at": entry["at"],
                               "result_sha256": entry["result_sha256"], "status": entry.get("status"), "result": result}
            kept = [k for k, v in self.steps.items() if v["result"] is not None]
            for k in kept[:-CASE_MEMORY]:      # номер и строка журнала остаются, результат — повтором по журналу
                self.steps[k]["result"] = None
            while len(self.steps) > CASE_STEPS_MAX:
                old = next((k for k in self.steps if k not in self.marked), None)
                if old is None:
                    break
                del self.steps[old]
            return sid

    def mark(self, sid: int, on: bool) -> None:
        with self.lock:
            if on and sid not in self.marked:
                self.marked.append(sid)
            if not on and sid in self.marked:
                self.marked.remove(sid)

    def snapshot(self) -> tuple[list[dict], list[int]]:
        with self.lock:
            return [dict(x) for x in self.steps.values()], list(self.marked)


def case_session(state: State) -> CaseSession | None:
    if state.journal is None:
        return None
    if getattr(state, "case_session", None) is None:
        with _CASE_LOCK:
            if getattr(state, "case_session", None) is None:
                state.case_session = CaseSession()
    return state.case_session


def _journal_lines(state: State) -> list[dict]:
    """Строки журнала этого сервера (после запуска): только они — основание дела."""
    path = state.journal.path
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[getattr(state, "journal_start", 0):]
    out = []
    for line in lines:
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def case_build(state: State) -> dict:
    """Дело по отмеченным шагам: {"status", "steps": список шагов работы, "marked", "refused", "html", "bundle"}."""
    from mc_mvp import case_file
    session = case_session(state)
    if session is None:
        return {"status": "journal_off", "steps": [], "marked": [], "refused": [], "html": "", "bundle": None,
                "marked_count": 0, "steps_count": 0}
    steps, marked = session.snapshot()
    by_id = {x["id"]: x for x in steps}
    journal = {(x.get("at"), x.get("function"), x.get("result_sha256"), json.dumps(x.get("query"), sort_keys=True))
               for x in _journal_lines(state)}
    chosen, refused = [], []
    for sid in marked:
        st = by_id.get(sid)
        key = None if st is None else (st["at"], st["function"], st["result_sha256"], json.dumps(st["query"], sort_keys=True))
        if st is None or key not in journal:
            refused.append({"id": sid, "reason": "шага нет в журнале этого сервера"})
            continue
        result = st["result"]
        if result is None:   # результат вытеснен из памяти: повтор по адресу формы из журнала
            try:
                result = compute(state, parse_form(st["query"]))["result"]
            except Rejected:
                refused.append({"id": sid, "reason": "адрес шага из журнала больше не проходит белый список формы"})
                continue
        if sha256_obj(result) != st["result_sha256"]:
            refused.append({"id": sid, "reason": "результат шага не совпадает с хешем в журнале"})
            continue
        chosen.append({"fn": st["case_fn"], "request": st["request"], "result": result})
    html_text, bundle = case_file.build(chosen) if chosen else ("", None)
    listed = [{k: v for k, v in x.items() if k != "result"} | {"marked": x["id"] in marked} for x in steps]
    return {"status": "ok" if bundle is not None and bundle.get("status") == "ok" else "empty" if not chosen else "refused",
            "steps": listed, "marked": marked, "refused": refused, "html": html_text, "bundle": bundle,
            "marked_count": len(marked), "steps_count": len(listed)}


def _case_doc(c: dict) -> dict:
    """Документ экрана дела (без HTML): по нему проверка сверяет числа и строки страницы."""
    b = c["bundle"] or {}
    return {"status": c["status"], "marked_count": c["marked_count"], "steps_count": c["steps_count"],
            "steps": c["steps"], "refused": c["refused"],
            "bundle": {k: b.get(k) for k in ("status", "refusal_reason", "step_count", "session_sha256", "bundle_sha256",
                                              "disclaimer", "scope_note", "mvp_version", "core_tag")} if b else None,
            "bundle_steps": [{k: x.get(k) for k in ("index", "fn", "title", "status", "hash", "hash_kind", "result_sha256")}
                             for x in (b.get("steps") or [])]}


def case_link(ctx: Ctx, sid: int | None) -> str:
    if sid is None:
        return ""
    href = wb_href(ctx, **{"w.fn": "case", "w.add": str(sid)})
    return (f'<p class="addcase"><a class="go" data-go="case-add" href="{href}">{inv_view.PLUS}'
            f'{html.escape(ctx.t("wb_case_add"))}'
            f'</a> <small class="kd">{html.escape(ctx.t("wb_case_add_note"))}</small></p>')


CASE_CHIP_OK = ("ok", "checked", "supported", "supported_within_limits", "no_signal")
DOC_ICON = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 3h8l4 4v14H6z"/>'
            '<path d="M14 3v4h4"/><path d="M9 12h6M9 16h6"/></svg>')
JSON_ICON = ('<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M9 4H7a2 2 0 0 0-2 2v4'
             'l-2 2 2 2v4a2 2 0 0 0 2 2h2"/><path d="M15 4h2a2 2 0 0 1 2 2v4l2 2-2 2v4a2 2 0 0 1-2 2h-2"/></svg>')


def _case_step_title(ctx: Ctx, code_: str) -> str:
    """Screen name of a case step by its function code (F4 → 'Why the price changed')."""
    fn = next((k for k, v in FUNCTION.items() if v == code_), None)
    keys = _keys()
    for key in (f"wb_head_{fn}", f"menu_{fn}", f"wb_fn_{fn}"):
        if fn is not None and key in keys:
            return ctx.t(key)
    return code_


def _case_chip(ctx: Ctx, status: object) -> str:
    """Outcome of a step as the design's chip, with the status code as a technical id."""
    s = str(status) if status is not None else ""
    word = ctx.t("case_st_" + s) if ("case_st_" + s) in _keys() else s
    cls = "ok" if s in CASE_CHIP_OK else "no"
    return (f'<span class="chip {cls}">{inline(ctx, text_of(word))}</span>'
            f'<code class="tid">{inline(ctx, text_of(s))}</code>')


def case_result(ctx: Ctx, res: dict) -> str:
    """'Case file' in the design: three figures, the steps of the current work with add/remove links, export panel."""
    t, c = ctx.t, res["result"]
    key, doc = "wbcase", res["docs"]["wbcase"]
    if c["status"] == "journal_off":
        return (f'<div class="hero refusal small"><div class="status">{html.escape(t("wb_case_off"))}</div>'
                f'<p class="kind">{html.escape(t("wb_case_off_note"))}</p></div>')
    what = "case_file.build"
    chip = "ok" if c["status"] == "ok" else "no"
    stats = [(t("case_marked"), inline(ctx, _num(ctx, key, doc, "marked_count", what))),
             (t("case_steps"), inline(ctx, _num(ctx, key, doc, "steps_count", what))),
             (t("status"), f'<span class="chip {chip}">{html.escape(t("wb_case_status_" + c["status"]))}</span>')]
    out = ['<div class="mc-stats">' + "".join(f'<div class="stat"><span>{html.escape(k)}</span><b>{x}</b></div>'
                                              for k, x in stats) + "</div>"]
    rows = []
    for i, st in enumerate(c["steps"]):
        on = st["marked"]
        href = wb_href(ctx, **{"w.fn": "case", ("w.drop" if on else "w.add"): str(st["id"])})
        go = (f'<a class="go" data-go="{"case-drop" if on else "case-add"}" href="{href}">'
              f'{"" if on else inv_view.PLUS}{html.escape(t("wb_case_drop" if on else "wb_case_add"))}</a>')
        what_done = (f'<strong>{html.escape(_case_step_title(ctx, st["function"]))}</strong> '
                     f'<code class="tid">{inline(ctx, code(st["function"]))}</code> '
                     f'<code class="tid">{inline(ctx, code(st["case_fn"]))}</code>')
        cells = [f'<td class="r">{inline(ctx, _num(ctx, key, doc, f"steps.{i}.id", what))}</td>',
                 f"<td>{what_done}</td>", f"<td>{inline(ctx, name(st['at']))}</td>",
                 f"<td>{_case_chip(ctx, st.get('status'))}</td>",
                 f'<td class="hash">{inline(ctx, name(st["result_sha256"]))}</td>', f"<td>{go}</td>"]
        cls = ' class="in in-case"' if on else ""   # the row «in the case» stands out (UX C-1)
        rows.append(f'<tr data-step="{st["id"]}"{cls}>{"".join(cells)}</tr>')
    num = (' class="r"', "")   # the step number column is right-aligned
    head = "".join(f"<th{num[i != 0]}>{html.escape(x)}</th>" for i, x in enumerate(
        (t("wb_case_col_n"), t("case_col_what"), t("case_col_at"), t("case_col_outcome"), t("hash"), t("case_col_go"))))
    table_html = (f'<div class="tw"><table class="data case"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}'
                  f'</tbody></table></div>' if rows else p(ctx, t("wb_case_none"), cls="note"))
    work = section(ctx, t("wb_case_work"), p(ctx, t("wb_case_work_note"), cls="note") + table_html, numbered=True)
    work += "".join(p(ctx, strong(t("wb_case_refused")), " ", *name(str(x["id"])), " — ", *name(x["reason"]),
                      cls="note") for x in c["refused"])
    export = ""
    b = doc["bundle"]
    if b:
        steps = [spans(*_num(ctx, key, doc, f"bundle_steps.{j}.index", what), ". ", *name(x["title"]), " ",
                       *code(x["fn"]), SEP, t("hash"), " ", *name(x["hash"]), " (", *name(x["hash_kind"]), ")")
                 for j, x in enumerate(doc["bundle_steps"])]
        links = (f'<div class="export"><a class="go" data-go="case-html" href="/case.html" target="_blank" '
                 f'rel="noopener">{DOC_ICON}<span>{html.escape(t("wb_case_html"))}<small>'
                 f'{html.escape(t("case_html_note"))}</small></span></a>'
                 f'<a class="go" data-go="case-json" href="/case.json">{JSON_ICON}<span>'
                 f'{html.escape(t("wb_case_json"))}'
                 f'<small>{html.escape(t("case_json_note"))}</small></span></a></div>')
        facts = kv(ctx, [(t("wb_case_bundle_sha"), name(b["bundle_sha256"]) if b.get("bundle_sha256") else None),
                         (t("wb_case_steps_in"), _num(ctx, key, doc, "bundle.step_count", what)
                          if b.get("step_count") is not None else None),
                         (t("wb_scr_reason"), name(b["refusal_reason"]) if b.get("refusal_reason") else None)])
        export = (f'<section class="panel export-panel"><h2>{html.escape(t("case_export"))}</h2>{links}{facts}'
                  + ul(ctx, steps) + p(ctx, name(b.get("disclaimer") or ""), cls="note") + "</section>")
    out.append(f'<div class="case-grid"><div>{work}</div>{export}</div>')
    return "".join(out)


def journal_case_build(state: State, c: dict, event: str, query: dict) -> None:
    """Сборка дела — вызов mc_mvp.case_file.build: в журнал, как любой выполненный вызов функции (W2 F9-1, условие 4)."""
    if state.journal is None or c.get("bundle") is None:
        return
    b = c["bundle"]
    state.journal.append("F7", {"event": event, "steps": len(c["marked"])},
                         {"status": b.get("status"), "bundle_sha256": b.get("bundle_sha256")}, query=query)


def journal_start(state: State) -> dict | None:
    """Запись о запуске сервера в журнал запусков (тот же формат строки): версии и итог самопроверки при старте."""
    if state.journal is None:
        return None
    sc = state.selfcheck
    params = {"event": "server_start", "selfcheck": sc["result"], "failed": ", ".join(sc.get("failed") or []),
              "freeze": sc["freeze"]["reason"], "data_pass": sum(d["result"] == "PASS" for d in sc["data"]),
              "data_total": len(sc["data"]), "modules_ready": sc["modules_ready"], "modules_total": sc["modules_total"]}
    params.update({f"version_{k}": v for k, v in sc["versions"].items() if isinstance(v, (str, int, float, bool))})
    return state.journal.append("F9", params, {"status": sc["result"], "selfcheck": sc}, query={})


def case_export(state: State, kind: str) -> tuple[int, str, str]:
    """Выгрузка дела только из журнала этого сервера: (код, тип, тело). Параметров нет."""
    c = case_build(state)
    journal_case_build(state, c, f"export_{kind}", {})
    if kind == "json":
        doc = c["bundle"] or {"schema": case_file.SCHEMA, "function": "F7", "status": "refused",
                              "refusal_reason": "в деле нет шагов" if c["status"] != "journal_off" else
                              "журнал запусков выключен: дело собирается только из журнала сервера"}
        return 200, "application/json", json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=1) + "\n"
    if c["html"]:
        return 200, "text/html", c["html"]
    reason = "журнал запусков выключен" if c["status"] == "journal_off" else "в деле нет шагов"
    return 200, "text/html", (f'<!DOCTYPE html><html lang="ru"><meta charset="utf-8"><title>Дело</title>'
                              f'<p>{html.escape(reason)}</p></html>')


# ---------- экран ----------

def workbench_view(state: State, lang: str, query: dict[str, str]) -> str:
    form = parse_form(query)
    fn = form["fn"]
    session = case_session(state)
    if fn == "case" and session is not None:   # отметка «в деле»: проверка номера, запись в журнал, затем дело
        for k, on in (("add", True), ("drop", False)):
            if form.get(k) is not None:
                if form[k] not in {x["id"] for x in session.snapshot()[0]}:
                    raise Rejected(f"w.{k}: такого шага в текущей работе нет")
                session.mark(form[k], on)
                state.journal.append("F7", {k: form[k]}, {"status": "ok"}, query={"w.fn": "case", f"w.{k}": str(form[k])})
    if fn == "demo" and form["step"] == 6 and session is not None:   # дело из шагов этого прогона демонстрации
        known = {x["id"] for x in session.snapshot()[0]}
        current = [x for x in (getattr(state, "demo_sids", {}) or {}).values() if x in known]
        # дело демонстрации — ровно шаги этого прогона: снимаются и отметки прошлого прогона, и отметки, поставленные
        # вручную до демонстрации (M-1: заголовок «Дело собрано из шагов этой демонстрации» должен быть правдой);
        # каждое снятие пишется в журнал как F7 drop
        for old in sorted(set(session.snapshot()[1]) - set(current)):
            if old in session.snapshot()[1]:
                session.mark(old, False)
                state.journal.append("F7", {"drop": old}, {"status": "ok"}, query={"w.fn": "case", "w.drop": str(old)})
        for sid_ in current:
            if sid_ not in session.snapshot()[1]:
                session.mark(sid_, True)
                state.journal.append("F7", {"add": sid_}, {"status": "ok"}, query={"w.fn": "case", "w.add": str(sid_)})
        state.demo_marked = set(current)
    res = compute(state, form)
    sid = None
    if fn == "demo":
        if state.journal is not None:   # каждый вызов шага — в журнал, шаги F3/F4/F5 — в текущую работу
            demo_sids = getattr(state, "demo_sids", None)
            if demo_sids is None:
                demo_sids = state.demo_sids = {}
            # сама функция DEMO (код кнопки): шаг и те параметры окна/ввода, что есть в адресе (условие 4 протокола)
            dq = {k: v for k, v in query.items() if k.startswith("w.")}
            dparams = {"step": form["step"]}
            for qk, fk in (("w.pair", "pair"), ("w.len", "len"), ("w.end", "end"), ("w.in", "in"), ("w.out", "out"),
                           ("w.from", "from"), ("w.to", "to")):
                if qk in dq:
                    dparams[fk] = form[fk]
            if form["have"]:   # отметки и числа ввода, если они в адресе
                dparams["have"] = ",".join(form["have"])
            for k, (v0, v1) in form["values"].items():
                dparams.update({f"{k}_start": v0, f"{k}_end": v1})
            state.journal.append(FUNCTION["demo"], dparams, {"status": "ok", "step": form["step"]}, query=dq)
            for key, sub_fn, sub_q, result in res.get("calls", []):
                sub_form = parse_form(sub_q)
                entry = state.journal.append(FUNCTION[sub_fn], form_params(sub_form), result or {}, query=sub_q)
                if sub_fn in CASE_FNS and session is not None and isinstance(result, dict) and not result.get("stub"):
                    demo_sids[key] = session.record(sub_fn, sub_form, sub_q, result, entry)
            if form["step"] == 6:
                journal_case_build(state, compute(state, parse_form({"w.fn": "case"}))["result"], "build",
                                   {k: v for k, v in query.items() if k.startswith("w.")})
        from . import demo_mode
        ctx = Ctx(lang, None)
        return demo_mode.view(state, ctx, form, res) + ctx.origins(record_origin)
    if state.journal is not None and fn not in ("status", "case"):   # F1 тоже журналируется (W2 F9-1, условие 4)
        wq = {k: v for k, v in query.items() if k.startswith("w.")}
        params = res["journal_params"] if fn in ("ai", "ais") else form_params(form)
        entry = state.journal.append(FUNCTION[fn], params, res["result"] or {}, query=wq)
        if fn in CASE_FNS and session is not None and isinstance(res["result"], dict) and not res["result"].get("stub") \
                and res["result"].get("status") != "empty":
            sid = session.record(fn, form, wq, res["result"], entry)
    view = None
    if res["bundle"] is not None:
        pair = _pairs()[form["pair"]]
        view = DemoView(res["bundle"], names=(pair["product"], pair["input"]))
    ctx = Ctx(lang, view)
    t = ctx.t
    after = ""   # F5 only: the result below the phrase
    if fn == "inv":
        controls, main = inv_view.inv_form(state, ctx, form), inv_result(state, ctx, form, res)
    elif fn == "catalog":
        controls, main = p(ctx, t("wb_cat_note"), cls="note"), catalog_result(ctx, res)
    elif fn == "screen":
        controls, main = screen_form(ctx, form), screen_result(ctx, form, res)
    elif fn == "overview":
        controls, main = overview_form(ctx, form, res), overview_result(ctx, form, res)
    elif fn == "claim":   # design: the form is part of the page, not a side panel
        controls, main, after = "", claim_ask(ctx, form), claim_result(ctx, res)
    elif fn == "det":   # design: result tile and folded record as in F5; the sample plan stays visible
        plan = (section(ctx, t("wb_det_plan"), tree(ctx, "wbplan", res["docs"]["wbplan"], res["docs"]["wbplan"]))
                if "wbplan" in res["docs"] else "")
        controls, main = claim_form(ctx, form, fn), claim_result(ctx, res, "wb_head_det") + plan
    elif fn in FORM_PREFIX:
        controls, main = claim_form(ctx, form, fn), module_result(ctx, res, "wbclm", t("wb_fn_" + fn))
    elif fn == "econ":
        controls, main = econ_form(ctx, form), econ_result(ctx, res)
    elif fn == "ev":
        controls, main = ev_form(ctx, form, res), ev_result(ctx, res)
    elif fn == "ai":
        controls, main = ai_form(ctx, form, res), ai_result(ctx, form, res)
    elif fn == "ais":
        controls, main = ais_form(ctx, form, res), ais_result(ctx, form, res)
    elif fn == "case":
        controls, main = "", case_result(ctx, res)   # design: the header lead is enough
    else:
        controls, main = p(ctx, t("wb_status_note"), cls="note"), status_result(ctx, res)
    banner = ""
    if state.selfcheck["result"] != "PASS" and fn != "status":
        banner = (f'<p class="origin-note plaque alarmline"><span class="badge alarm">{html.escape(t("wb_self_fail"))}'
                  f'</span> {html.escape(t("wb_self_fail_note"))}</p>')
    if fn == "case" and isinstance(res["result"], dict):
        journal_case_build(state, res["result"], "build", {k: v for k, v in query.items() if k.startswith("w.")})
    hashed = step_hash_line(ctx, res["docs"].get("wbstep"))
    steps = main + hashed + after if fn == "claim" else hashed + main   # F5: the phrase comes first
    return frame(ctx, fn, controls, banner + steps, case_link(ctx, sid)) + ctx.origins(record_origin)


FULL = ("claim", "case", "catalog", "status")   # design: no parameter panel; a note goes to the header


def frame(ctx: Ctx, fn: str, controls: str, steps: str, add: str) -> str:
    """Workbench page frame of the design: header (function code, title, lead, 'Add to the case'), parameter panel
    and the result steps. The side menu of the shell replaces the old function list."""
    t, keys = ctx.t, _keys()
    title = t("wb_head_" + fn) if ("wb_head_" + fn) in keys else t("wb_fn_" + fn)
    lead = t("wb_lead2_" + fn) if ("wb_lead2_" + fn) in keys else t("wb_lead_" + fn)
    full = fn in FULL
    wide = f'<div class="wide">{controls}</div>' if full and controls else ""
    actions = f'<div class="actions">{add}</div>' if add else ""
    head = (f'<header class="wb-lead"><p class="eyebrow"><code>{FUNCTION[fn]}</code> {html.escape(t("wb_title"))}</p>'
            f'<h2>{html.escape(title)}</h2><div class="lead-r"><p class="note">{html.escape(lead)}</p></div>'
            f'{wide}{actions}</header>')
    q3 = " q3" if fn == "inv" else ""
    side = "" if full else (f'<aside class="controls panel wb"><h2>{html.escape(t("wb_panel"))}</h2>'
                            f'<div class="form{q3}">{controls}</div></aside>')
    return f'<div class="inv wbv{" full" if full else ""}">{head}{side}<div class="steps">{steps}</div></div>'
