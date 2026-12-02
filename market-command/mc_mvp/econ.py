"""F8 «Справка экономиста»: устройство рынка, механизм передачи цены, почему вход — заместитель издержек,
какие официальные данные дали бы прямые издержки; новые экономически обоснованные пары.

Данные — в каталоге mc_mvp/econ/ (sources.json, notes.json, pairs.json; схемы в mc_mvp/econ/schema/).
Каталог не является пакетом Python (в нём нет __init__.py), поэтому `mc_mvp.econ` — этот модуль.

    note(pair_id, lang="ru") -> dict   справка по паре: 7 пар mc_model/real_pairs.json (полная) и новые пары
                                       mc_mvp/econ/pairs.json (краткая); ошибка пользователя — отказ с причиной
    pairs() -> list[dict]              новые пары: оба ряда сверены со снимком, обоснование, источники
    rejected() -> list[dict]           рассмотренные и отклонённые пары с причиной

Справка не содержит выводов о нарушениях; сигнал скрининга — повод для исследования, не доказательство.
"""
from __future__ import annotations

import copy
import csv
import json
import re
from functools import lru_cache
from pathlib import Path

from .provenance import ROOT, provenance

SOURCES = "mc_mvp/econ/sources.json"
NOTES = "mc_mvp/econ/notes.json"
PAIRS = "mc_mvp/econ/pairs.json"
REAL_PAIRS = "mc_model/real_pairs.json"
SNAPSHOT = "data/tidy/siat_1329_20261125.csv"

LANGS = ("ru", "uz")
SECTIONS = ("market", "transmission", "why_proxy", "direct_cost_data", "alt_explanations")
UZ_REVIEW = "не вычитано носителем"


@lru_cache(maxsize=None)
def _load(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def snapshot_series(rel: str = SNAPSHOT) -> frozenset[str]:
    """Названия рядов (колонка product) снимка с переменной retail_price_stores."""
    variable = _load(PAIRS)["variable"]
    with (ROOT / rel).open(encoding="utf-8", newline="") as f:
        return frozenset(r["product"] for r in csv.DictReader(f) if r["variable"] == variable)


def _refuse(reason: str, **extra) -> dict:
    return {"status": "refused", "refusal_reason": reason, **extra}


def _known_ids() -> list[str]:
    return list(_load(NOTES)["notes"]) + [p["id"] for p in _load(PAIRS)["pairs"]]


def _source_refs(ids) -> list[dict]:
    reg = _load(SOURCES)["sources"]
    out = []
    for sid in dict.fromkeys(ids):
        s = reg[sid]
        out.append({"id": sid, "title": s["title"], "publisher": s["publisher"], "published": s["published"],
                    "url": s["url"], "opened": s["opened"], "opened_via": s["opened_via"],
                    "supports_ru": s["supports_ru"], "partial": bool(s.get("partial", False))})
    return out


def _claim(c: dict, lang: str, doc: dict) -> dict:
    out = {"text": c[lang], "kind": c["kind"], "kind_label": doc["kind_labels"][c["kind"]][lang],
           "sources": list(c["sources"])}
    if c.get("refs"):
        out["refs"] = list(c["refs"])
    if c.get("availability"):
        out["availability"] = c["availability"]
        out["availability_label"] = doc["availability_labels"][c["availability"]][lang]
    if c.get("dataset"):
        out["dataset"] = copy.deepcopy(c["dataset"])
    return out


def _full_note(pair_id: str, lang: str) -> dict:
    doc = _load(NOTES)
    n = doc["notes"][pair_id]
    sections, cited = [], []
    for sec in SECTIONS:
        spec = n["sections"][sec]
        raw = [c for b in spec["blocks"] for c in doc["blocks"][b]] + spec["claims"]
        claims = [_claim(c, lang, doc) for c in raw]
        cited += [s for c in claims for s in c["sources"]]
        sections.append({"id": sec, "title": doc["section_titles"][sec][lang], "claims": claims})
    return {"kind": "full", "product": n["product"], "input": n["input"],
            "product_name": n["product"] if lang == "ru" else n["product_uz"],
            "input_name": n["input"] if lang == "ru" else n["input_uz"],
            "sections": sections, "sources": _source_refs(cited),
            "disclaimer": doc["disclaimer_ru" if lang == "ru" else "disclaimer_uz"]}


def _short_note(p: dict, lang: str) -> dict:
    doc, pdoc = _load(NOTES), _load(PAIRS)
    sfx = "_ru" if lang == "ru" else "_uz"
    sections = [
        {"id": "mechanism", "title": "Механизм" if lang == "ru" else "Mexanizm",
         "claims": [{"text": p["mechanism" + sfx], "kind": "fact", "kind_label": doc["kind_labels"]["fact"][lang],
                     "sources": list(p["sources"])}]},
        {"id": "caveats", "title": "Оговорки" if lang == "ru" else "Izohlar",
         "claims": [{"text": p["caveats" + sfx], "kind": "reasoning",
                     "kind_label": doc["kind_labels"]["reasoning"][lang],
                     "sources": list(dict.fromkeys(re.findall(r"\((S[0-9]{2})\)", p["caveats" + sfx])))}]},
        {"id": "selection", "title": "Как выбрана пара" if lang == "ru" else "Juftlik qanday tanlangan",
         "claims": [{"text": pdoc["selection_note" + sfx], "kind": "project",
                     "kind_label": doc["kind_labels"]["project"][lang], "sources": [], "refs": [REAL_PAIRS]},
                    {"text": pdoc["family_note" + sfx], "kind": "project",
                     "kind_label": doc["kind_labels"]["project"][lang], "sources": [], "refs": ["mc_screen/SPEC.md"]}]},
    ]
    lag = p["expected_lag" + sfx]
    sections[1]["claims"].append({"text": ("Ожидаемый лаг: " if lang == "ru" else "Kutilayotgan kechikish: ")
                                  + lag[:1].lower() + lag[1:], "kind": "reasoning",
                                  "kind_label": doc["kind_labels"]["reasoning"][lang], "sources": []})
    cited = [s for sec in sections for c in sec["claims"] for s in c["sources"]]
    return {"kind": "short", "product": p["product"], "input": p["input"],
            "product_name": p["product"] if lang == "ru" else p["product_uz"],
            "input_name": p["input"] if lang == "ru" else p["input_uz"],
            "sections": sections, "sources": _source_refs(cited),
            "disclaimer": doc["disclaimer_ru" if lang == "ru" else "disclaimer_uz"]}


def note(pair_id, lang: str = "ru") -> dict:
    """Справка экономиста по паре. Неизвестная пара или язык — отказ с причиной (status = refused)."""
    if not isinstance(pair_id, str) or not pair_id:
        return _refuse("pair_id должен быть непустой строкой", known_pair_ids=_known_ids())
    if lang not in LANGS:
        return _refuse(f"язык {lang!r} не поддерживается; доступны: ru, uz", known_langs=list(LANGS))
    if pair_id in _load(NOTES)["notes"]:
        body = _full_note(pair_id, lang)
    else:
        found = [p for p in _load(PAIRS)["pairs"] if p["id"] == pair_id]
        if not found:
            return _refuse(f"нет справки для пары {pair_id!r}", known_pair_ids=_known_ids())
        body = _short_note(found[0], lang)
    out = {"status": "ok", "pair_id": pair_id, "lang": lang, **body}
    if lang == "uz":
        out["review_note"] = UZ_REVIEW
    out["provenance"] = provenance({"notes": NOTES, "pairs": PAIRS, "sources": SOURCES, "real_pairs": REAL_PAIRS},
                                   {"pair_id": pair_id, "lang": lang})
    return out


def pairs() -> list[dict]:
    """Новые экономически обоснованные пары (не больше 10) с проверкой, что оба ряда есть в снимке."""
    doc = _load(PAIRS)
    present = snapshot_series()
    prov = provenance({"pairs": PAIRS, "sources": SOURCES, "snapshot": SNAPSHOT}, {"variable": doc["variable"]})
    out = []
    for p in doc["pairs"]:
        out.append({"id": p["id"], "product": p["product"], "input": p["input"],
                    "product_uz": p["product_uz"], "input_uz": p["input_uz"], "variable": doc["variable"],
                    "kind": p["kind"], "mechanism_ru": p["mechanism_ru"], "mechanism_uz": p["mechanism_uz"],
                    "caveats_ru": p["caveats_ru"], "caveats_uz": p["caveats_uz"],
                    "expected_lag_ru": p["expected_lag_ru"], "expected_lag_uz": p["expected_lag_uz"],
                    "sources": _source_refs(p["sources"]),
                    "in_snapshot": p["product"] in present and p["input"] in present,
                    "uz_review": UZ_REVIEW, "selection_note_ru": doc["selection_note_ru"],
                    "provenance": copy.deepcopy(prov)})
    return out


def rejected() -> list[dict]:
    """Рассмотренные и отклонённые пары с причиной."""
    return copy.deepcopy(_load(PAIRS)["rejected"])
