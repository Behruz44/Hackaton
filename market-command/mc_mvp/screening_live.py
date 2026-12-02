"""F3 «Скрининг по выбору»: специалист выбирает пару «вход → товар» и окно — живой расчёт замороженным mc_screen.

    run(input_id, output_id, start, end) -> dict
    run(input_id, output_id, start, end, tidy_path="<файл>.csv")  # только испытания (W2), сервер не передаёт
    python -m mc_mvp.screening_live --regression evidence/mvp/screening/regression.json   # регрессия и замер времени
    python -m mc_mvp.screening_live --power-table evidence/mvp/screening/power_by_length.json  # подсказка о мощности
    python -m mc_mvp.screening_live --overview evidence/mvp/screening/run_all.json     # обзор 17 пар и время

Процедура — pts_adl_asymmetry 0.1.1 (mc_screen/SPEC.md) с объявленной конфигурацией mc_screen/declared.json: ADL с
лагами 0..K, CPT⁺/CPT⁻/асимметрия, круговой блочный бутстрап, поправка Холма, минимумы данных. Здесь ничего из
этого не пересчитывается: модуль только собирает вход mc_screen.input/0.1 и вызывает mc_screen.screen.

Результат — сигнал для исследования. Он не доказывает нарушение, сговор или злоупотребление и не является
юридическим выводом. W9 — исследовательский скрининг: уровень ложных сигналов, мощность и ограничения показываются
отдельно (поле calibration и поле limits).

Откуда ряды. Каталога рядов (mc_mvp/catalog.py, команда DATA) может ещё не быть; тогда ряды читаются из плоского
файла снимка data/tidy/siat_1329_20261125.csv замороженными функциями mc_data: read_tidy -> build_observation ->
export_pairs.export — та же цепочка, которой записан вход W9 (handoffs/w1/screen_input_1329.json). Идентификатор
ряда без каталога — название товара в снимке ровно как в CSV. С каталогом (mc_mvp.catalog, T-DATA-1) идентификатор
ряда — его поле id (например flour_first), название берётся из поля name_ru, допустимые пары — catalog.pairs()
(поля id, input_id, output_id); значения в обоих случаях читаются из того же снимка.
Сырой файл снимка в репозиторий не кладётся (mc_data/build_siat.py), поэтому вместо сверки сырого файла
sha256 плоского файла сверяется с манифестом записанной сборки evidence/w1/build_siat_1329.json.

Семья для поправки Холма (определение F3, по SPEC раздел 9 «семейство — все пары одного входного документа,
m = len(pairs), включая пары с недостатком данных»). На каждый запуск строится один входной документ на выбранное
окно [start, end] из объявленной семьи пары, все пары — на этом же окне:
  (1) 7 пар mc_model/real_pairs.json в объявленном порядке (объявлены 25.11.2026 до прогона W9, тот же состав, что у
      записанного прогона W9), m = 7;
  (2) пары экономиста mc_mvp/econ/pairs.json (origin в catalog.pairs()) — отдельная семья, объявленная командой ECON
      29.11.2026 до скрининга этих пар, в порядке каталога (сейчас m = 10; T-SCREEN-3);
  (3) пара другого происхождения (файл испытаний tidy_path, новый источник каталога) добавляется к семье (1)
      восьмой: m = 8.
Обзор run_all(start, end) прогоняет обе семьи и показывает справочно поправку Холма по всем парам таблицы. Пары,
которым на этом окне не хватает данных, остаются в семье и занимают в ней место. p-значение выбранной пары от состава семьи не зависит
(у каждой пары свой генератор по pair_id, SPEC 8.2); от семьи зависит только p_adjusted и статус. Чего поправка не
учитывает: повторные запуски с другими окнами и парами в той же сессии (SPEC 13.1) — это сказано в limits.

Ошибка пользователя (неизвестный ряд, пара не из списка допустимых, неверный месяц, окно вне снимка) и нехватка
данных — статус refused с причиной, не исключение.
"""
from __future__ import annotations

import argparse
import copy
import importlib
import importlib.util
import json
import os
import platform
import re
import statistics
import time
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

from mc_contracts.hashing import canonical, sha256_hex
from mc_data.common import DataError
from mc_data.convert import availability, build_observation
from mc_data.export_pairs import export, load_pairs
from mc_data.snapshot import load_manifest
from mc_data.tidy import read_tidy, require_unique_keys
from mc_screen import PROCEDURE_NAME, PROCEDURE_VERSION, screen
from mc_screen.prep import InputError
from mc_screen.screen import ConfigError

from .provenance import ROOT, provenance, sha256_file

SCHEMA = "mc_mvp.screening_live/0.1"
FUNCTION = "F3"

TIDY = "data/tidy/siat_1329_20261125.csv"
SNAPSHOT_MANIFEST = "data/raw/siat_1329_20261125/manifest.json"
BUILD_MANIFEST = "evidence/w1/build_siat_1329.json"
DECLARED_PAIRS = "mc_model/real_pairs.json"
ECON_PAIRS = "mc_mvp/econ/pairs.json"
CONFIG = "mc_screen/declared.json"
W2_OPEN = "evidence/w2/screening_open.json"
BENCHMARK = "docs/benchmark.md"
BENCHMARK_SECTION = "Скрининг переноса издержек: открытая часть бенчмарка независимого оценщика"
W2_DESIGN = "mc_devsim/screening/DESIGN.md"
RECORDED_W9 = "handoffs/w9/signals_1329.json"
RECORDED_WINDOW = ("2021-01", "2026-10")
# Основание доступности — как в записанной сборке (mc_data.build_siat, шаг «конвертер»); на вход скрининга не влияет.
AVAILABILITY_RULE = "retrieved_at"
# Длины миров открытой части бенчмарка W2 (mc_devsim/screening/DESIGN.md, раздел «Миры»): условие измерения.
BENCHMARK_MONTHS = (58, 70)
BENCHMARK_MONTHS_LONG_NULL = (155, 165)

MONTH_RE = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")      # только fullmatch: без «\n» в конце и нецифр ASCII

FAMILY_DEFINITION = (
    "Семья для поправки Холма — все пары одного входного документа (SPEC, раздел 9). F3 строит документ на выбранное "
    "окно из объявленной семьи пары: (1) 7 пар mc_model/real_pairs.json в объявленном порядке (объявлены до прогона "
    "W9, тот же состав, что у записанного прогона W9); (2) пары экономиста mc_mvp/econ/pairs.json — отдельная семья, "
    "объявленная до их скрининга, в порядке каталога; (3) пара другого происхождения (файл испытаний tidy_path, новый "
    "источник каталога) добавляется к семье (1) восьмой. Пары с недостатком данных на этом окне занимают место в "
    "семье. p-значение пары от состава семьи не зависит (SPEC 8.2), от семьи зависят p с поправкой и статус. Обзор "
    "run_all показывает обе семьи и справочно — поправку Холма по всем парам таблицы.")

MVP_LIMITS = (
    "Окно и пару выбирает специалист. Каждый запуск с другим окном или другой парой — ещё одна проверка: поправка "
    "Холма учитывает только семью одного запуска, а не все запуски сессии (SPEC 13.1), поэтому при переборе окон и "
    "пар вероятность хотя бы одного ложного сигнала растёт.",
    "Ряды набора 1329 просмотрены до объявления процедуры: результат на любом окне — применение метода, а не его "
    "проверка.",
    "Доли ложных сигналов и мощность (поле calibration) измерены независимым оценщиком на синтетических открытых "
    "мирах — семьях из 7 пар длиной 58–70 месяцев (один тип симметричных миров — 155–165); на реальных рядах и при "
    "другой длине окна они не измерены.",
    "Цена входа — показатель-заместитель издержек: по ней нет категорического вывода о поведении продавцов. Сигнал — "
    "повод для исследования, не доказательство нарушения.",
)

NOTICE = {
    "signal": "Сигнал для исследования, не доказательство нарушения. Это исследовательский скрининг: доля ложных "
              "сигналов, мощность и ограничения показаны отдельно (calibration, limits).",
    "no_signal": "Сигнала нет. Это не доказательство симметричного переноса: на измеренных мирах мощность теста при "
                 "малой и средней асимметрии низкая (calibration.power).",
    "refused": "Расчёт не выполнен или тест не проводился: причина — refusal_reason.",
}

REASON_TEXT = {
    "bad_argument": "аргумент не текст",
    "bad_month": "месяц записан не в виде ГГГГ-ММ",
    "bad_tidy_path": "tidy_path — не существующий обычный файл .csv",
    "window_reversed": "начало окна позже конца",
    "window_outside_snapshot": "окно выходит за месяцы снимка",
    "unknown_series": "такого ряда нет",
    "same_series": "вход и товар — один и тот же ряд",
    "pair_not_admissible": "пары «вход → товар» нет в списке допустимых пар",
    "pair_id_conflict": "идентификатор пары каталога совпадает с идентификатором объявленной пары другого состава",
    "catalog_error": "каталог рядов не дал ожидаемых полей",
    "snapshot_mismatch": "плоский файл снимка не совпадает с записанной сборкой",
    "data_error": "конвейер данных отказал",
    "insufficient_data": "тест не выполнялся: на этом окне данных меньше минимумов (SPEC, раздел 6) или изменения "
                         "цены входа не позволяют разделить лаги (SPEC 7.3)",
    "core_rejected": "замороженная процедура не приняла вход",
}

REQUEST_ECHO_CHARS = 200            # запрос возвращается в ответе не длиннее этого

_CORE_CACHE: OrderedDict[str, dict] = OrderedDict()
_CORE_CACHE_SIZE = 64
_LOCK = Lock()
_SNAPSHOT: dict[str, dict] = {}
_TIDY_CACHE: OrderedDict[str, dict] = OrderedDict()
_TIDY_CACHE_SIZE = 8
TIDY_SOURCE_PREFIX = "синтетический TIDY испытаний: "
LIMIT_TIDY = ("Ряды взяты из файла tidy_path (синтетика испытаний), а не из снимка: результат относится к испытанию "
              "процедуры, а не к реальному рынку.")


class Refusal(Exception):
    """Отказ с причиной; внутри модуля, наружу не выходит."""

    def __init__(self, code: str, detail: str = "", **extra):
        self.code, self.detail, self.extra = code, detail, extra
        super().__init__(f"{code}: {detail}")


# ---------------------------------------------------------------- снимок и ряды

def _read_json(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _snapshot() -> dict:
    """Наблюдения снимка, построенные замороженными функциями mc_data; кэш по sha256 плоского файла."""
    tidy_sha = sha256_file(ROOT / TIDY)
    cached = _SNAPSHOT.get(tidy_sha)
    if cached is not None:
        return cached
    build = _read_json(BUILD_MANIFEST)
    recorded = build["outputs"]["tidy"]["sha256"]
    if recorded != "sha256:" + tidy_sha:
        raise Refusal("snapshot_mismatch", f"{TIDY}: sha256 {tidy_sha[:16]}…, в {BUILD_MANIFEST} записан {recorded}")
    rows = read_tidy(ROOT / TIDY)
    require_unique_keys(rows, Path(TIDY).name)
    manifest = load_manifest(ROOT / SNAPSHOT_MANIFEST)
    lic = manifest["license"]
    # Те же поля, что у mc_data.convert.Context, без сверки сырого файла: его в репозитории нет (см. docstring).
    ctx = SimpleNamespace(
        source={"name": manifest["source"]["name"], "ref": manifest["source"]["url"],
                "license": f"{lic['file']} {lic['sha256']}"},
        hashes={f["path"]: f["sha256"] for f in manifest["files"]},
        retrieved_at=manifest["retrieved_at"])
    observations = []
    for row in rows:
        fields, why = availability(row, AVAILABILITY_RULE, None, ctx.retrieved_at)
        if why:
            raise DataError("D_AVAIL", why)
        observations.append(build_observation(row, ctx, fields, method="published_statistic", synthetic=False))
    snap = {"tidy_sha256": tidy_sha, "observations": observations, "products": sorted({r.product for r in rows})}
    with _LOCK:
        _SNAPSHOT.clear()
        _SNAPSHOT[tidy_sha] = snap
    return snap


def _check_tidy_path(tidy_path) -> Path:
    """tidy_path (T-SCREEN-2): только существующий обычный файл .csv; иначе отказ bad_tidy_path."""
    if isinstance(tidy_path, Path):
        path = tidy_path
    elif isinstance(tidy_path, str) and tidy_path:
        path = Path(tidy_path)
    else:
        raise Refusal("bad_tidy_path", f"ожидается путь к файлу .csv, получено {type(tidy_path).__name__}")
    try:
        ok = path.suffix.lower() == ".csv" and not path.is_symlink() and path.is_file()
    except (OSError, ValueError):
        ok = False
    if not ok:
        raise Refusal("bad_tidy_path", f"{path.name[:80]!r}: нужен существующий обычный файл .csv (не каталог и не ссылка)")
    return path


def _tidy_snapshot(path: Path) -> dict:
    """Наблюдения из TIDY-файла испытаний тем же замороженным путём mc_data; всегда помечены синтетическими."""
    raw_sha = sha256_file(path)
    key = f"{raw_sha}:{path.name}"
    with _LOCK:
        hit = _TIDY_CACHE.get(key)
        if hit is not None:
            _TIDY_CACHE.move_to_end(key)
            return hit
    rows = read_tidy(path)
    require_unique_keys(rows, path.name)
    # Снимка и манифеста у файла испытаний нет: источник — сам файл, его sha256 — «сырой» хеш каждой строки.
    # Время получения — конец последних суток, которые упоминает файл (конец периода или дата публикации).
    days = [r.period_end for r in rows] + [r.published_at[:10] for r in rows if r.published_at]
    ctx = SimpleNamespace(
        source={"name": TIDY_SOURCE_PREFIX + path.name, "ref": path.name, "license": "синтетика испытаний"},
        hashes={r.source_file: "sha256:" + raw_sha for r in rows},
        retrieved_at=max(days) + "T23:59:59Z")
    observations = []
    for row in rows:
        fields, why = availability(row, AVAILABILITY_RULE, None, ctx.retrieved_at)
        if why:
            raise DataError("D_AVAIL", why)
        observations.append(build_observation(row, ctx, fields, method="synthetic_generator", synthetic=True))
    snap = {"tidy_sha256": raw_sha, "file": path.name, "observations": observations,
            "products": sorted({r.product for r in rows})}
    with _LOCK:
        _TIDY_CACHE[key] = snap
        while len(_TIDY_CACHE) > _TIDY_CACHE_SIZE:
            _TIDY_CACHE.popitem(last=False)
    return snap


def _declared_pairs() -> list[dict]:
    pairs, _sha = load_pairs(ROOT / DECLARED_PAIRS)
    return [{"pair_id": p["id"], "output_name": p["product"], "input_name": p["input"], "declared": True,
             "source": DECLARED_PAIRS} for p in pairs]


def _catalog():
    """Модуль каталога команды DATA, если он уже есть в ветке; иначе None (ряды из CSV напрямую).

    Модуль есть, но не импортируется — отказ catalog_error, а не молчаливый переход на CSV."""
    if importlib.util.find_spec(f"{__package__}.catalog") is None:
        return None
    try:
        return importlib.import_module(f"{__package__}.catalog")
    except Exception as exc:  # noqa: BLE001 — дефект интеграции показывается отказом, сервер не падает
        raise Refusal("catalog_error", f"mc_mvp.catalog не импортируется: {type(exc).__name__}: {exc}"[:500]) from None


def _series_names(products: list[str]) -> tuple[dict[str, str], str]:
    """Идентификатор ряда -> название товара в снимке; и откуда взяты идентификаторы."""
    cat = _catalog()
    if cat is None:
        return {p: p for p in products}, f"{TIDY} (каталога нет: идентификатор ряда — название товара в снимке)"
    try:
        entries = cat.list_series()
        names = {str(e["id"]): str(e["name_ru"]) for e in entries}
    except Exception as exc:  # noqa: BLE001 — дефект интеграции показывается отказом, сервер не падает
        raise Refusal("catalog_error", f"mc_mvp.catalog.list_series(): {type(exc).__name__}: {exc}") from None
    return names, "mc_mvp.catalog.list_series() (значения — из снимка " + TIDY + ")"


def series_id(product: str) -> str | None:
    """Идентификатор ряда для названия товара в снимке: каталожный id, если каталог есть, иначе само название.

    Для регрессии и тестов: run() принимает только идентификаторы того источника, который действует сейчас."""
    names, _ = _series_names(_snapshot()["products"])
    ids = [i for i, n in names.items() if n == product]
    return ids[0] if len(ids) == 1 else None


def _catalog_pairs(names: dict[str, str]) -> list[dict]:
    cat = _catalog()
    if cat is None:
        return []
    try:
        out = []
        for p in cat.pairs():
            pid = p.get("pair_id") or p.get("id")
            if not isinstance(pid, str) or not pid:
                raise ValueError(f"у пары нет текстового pair_id/id: {str(p)[:120]}")
            out.append({"pair_id": pid, "output_name": names.get(str(p["output_id"])),
                        "input_name": names.get(str(p["input_id"])), "declared": False, "source": "mc_mvp.catalog.pairs()",
                        "origin": p.get("origin"), "input_id": str(p["input_id"]), "output_id": str(p["output_id"])})
    except Exception as exc:  # noqa: BLE001
        raise Refusal("catalog_error", f"mc_mvp.catalog.pairs(): {type(exc).__name__}: {exc}") from None
    return out


def _check_window(start, end) -> None:
    for name, value in (("start", start), ("end", end)):
        if not isinstance(value, str) or not value:
            raise Refusal("bad_argument", f"{name}: ожидается непустой текст, получено {type(value).__name__}")
        if not MONTH_RE.fullmatch(value):
            raise Refusal("bad_month", f"{name} = {value[:20]!r}")
    if start > end:
        raise Refusal("window_reversed", f"{start} > {end}")


def _resolve(input_id, output_id, start, end, tidy: Path | None = None) -> dict:
    """Проверка запроса: ряды, пара, окно. Возвращает выбранную пару и семью; при ошибке — Refusal."""
    for name, value in (("input_id", input_id), ("output_id", output_id), ("start", start), ("end", end)):
        if not isinstance(value, str) or not value:
            raise Refusal("bad_argument", f"{name}: ожидается непустой текст, получено {type(value).__name__}")
    _check_window(start, end)
    if tidy is None:
        snap = _snapshot()
        names, ids_from = _series_names(snap["products"])
    else:
        snap = _tidy_snapshot(tidy)
        names = {p: p for p in snap["products"]}
        ids_from = f"tidy_path {tidy.name} (идентификатор ряда — название товара в файле)"
    resolved = {}
    for role, sid in (("input", input_id), ("output", output_id)):
        product = names.get(sid)
        if product is None:
            raise Refusal("unknown_series", f"{role}_id = {sid[:80]!r}; рядов: {len(names)}; идентификаторы — {ids_from}")
        if product not in snap["products"]:
            raise Refusal("unknown_series", f"{role}_id = {sid[:80]!r}: ряда «{product}» нет в снимке {TIDY}")
        resolved[role] = product
    if resolved["input"] == resolved["output"]:
        raise Refusal("same_series", resolved["input"])
    declared = _declared_pairs()
    chosen = next((p for p in declared
                   if (p["input_name"], p["output_name"]) == (resolved["input"], resolved["output"])), None)
    if chosen is None and tidy is not None:
        # Синтетика испытаний: любая пара разных рядов файла — недекларированная, восьмая в семье.
        chosen = {"pair_id": f"tidy:{resolved['input']}->{resolved['output']}", "output_name": resolved["output"],
                  "input_name": resolved["input"], "declared": False, "source": f"tidy_path {tidy.name}"}
    if chosen is None:
        extra = [p for p in _catalog_pairs(names)
                 if (p["input_name"], p["output_name"]) == (resolved["input"], resolved["output"])]
        if not extra:
            raise Refusal("pair_not_admissible", f"«{resolved['input']}» → «{resolved['output']}»; допустимые пары — "
                                                 f"{DECLARED_PAIRS} и mc_mvp.catalog.pairs()")
        chosen = extra[0]
        if chosen["pair_id"] in {p["pair_id"] for p in declared}:
            raise Refusal("pair_id_conflict", chosen["pair_id"])
    family = _family_of(chosen, declared, _catalog_pairs(names) if tidy is None else [])
    return {"chosen": chosen, "family": family, "snapshot": snap, "series_ids_from": ids_from}


def _econ_family(declared: list[dict], catalog_pairs: list[dict]) -> list[dict]:
    """Семья (2): пары каталога с origin = mc_mvp/econ/pairs.json, кроме совпадающих по составу с объявленными."""
    known = {(p["input_name"], p["output_name"]) for p in declared}
    return [p for p in catalog_pairs if p.get("origin") == ECON_PAIRS and p["input_name"] and p["output_name"]
            and (p["input_name"], p["output_name"]) not in known]


def _family_of(chosen: dict, declared: list[dict], catalog_pairs: list[dict]) -> list[dict]:
    """Семья выбранной пары по FAMILY_DEFINITION."""
    if chosen["declared"]:
        return declared
    if chosen.get("origin") == ECON_PAIRS:
        return _econ_family(declared, catalog_pairs)
    return [*declared, chosen]


def _family_doc(family: list[dict], observations: list[dict], start: str, end: str, viewed: bool | None = None) -> dict:
    """Вход mc_screen.input/0.1: экспорт mc_data по семье на всю сетку снимка, затем окно [start, end]."""
    pairs = [{"id": p["pair_id"], "product": p["output_name"], "input": p["input_name"]} for p in family]
    try:
        doc, _info = export(observations, pairs, viewed=viewed)
    except DataError as exc:
        raise Refusal("data_error", "; ".join(exc.messages)[:500]) from None
    months = doc["pairs"][0]["months"]
    if start not in months or end not in months:
        raise Refusal("window_outside_snapshot", f"окно {start}…{end}; в снимке {months[0]}…{months[-1]}",
                      snapshot_first=months[0], snapshot_last=months[-1])
    i, j = months.index(start), months.index(end) + 1
    for p in doc["pairs"]:
        for key in ("months", "output_price", "input_price"):
            p[key] = p[key][i:j]
    return doc


def _screen(doc: dict, config: dict) -> dict:
    """mc_screen.screen с кэшем по sha256 входа и конфигурации: расчёт детерминирован (SPEC, раздел 12)."""
    key = sha256_hex(canonical(doc)) + ":" + sha256_hex(canonical(config))
    with _LOCK:
        hit = _CORE_CACHE.get(key)
        if hit is not None:
            _CORE_CACHE.move_to_end(key)
            return hit
    try:
        out = screen(doc, config)
    except (InputError, ConfigError) as exc:
        raise Refusal("core_rejected", f"{type(exc).__name__}: {exc}"[:500]) from None
    with _LOCK:
        _CORE_CACHE[key] = out
        while len(_CORE_CACHE) > _CORE_CACHE_SIZE:
            _CORE_CACHE.popitem(last=False)
    return out


def clear_cache() -> None:
    """Сброс кэшей (для замера времени холодного запуска)."""
    with _LOCK:
        _CORE_CACHE.clear()
        _SNAPSHOT.clear()
        _TIDY_CACHE.clear()


# ---------------------------------------------------------------- справка о качестве

def calibration(n_months_window: int | None = None) -> dict:
    """Только измеренные доли из файлов W2/benchmark: числитель, знаменатель, верхняя 95% граница из файла."""
    w2 = _read_json(W2_OPEN)
    method = w2["method"]

    def cell(entry: dict) -> dict:
        return {"numerator": entry["numerator"], "denominator": entry["denominator"], "upper_95": entry["upper_95"]}

    nulls = [(w, v) for w, v in method.items() if v.get("null") is True]
    alts = [(w, v) for w, v in method.items() if v.get("null") is False]
    in_range = None if n_months_window is None else BENCHMARK_MONTHS[0] <= n_months_window <= BENCHMARK_MONTHS[1]
    return {
        "status": w2["status"],
        "what": "Независимый оценщик W2, открытая часть бенчмарка: синтетические семьи из 7 пар, метод запущен "
                "как чёрный ящик с объявленной конфигурацией. Миры открыты (автор метода мог их видеть) — это не "
                "финальная оценка; на реальных рядах доли ложных сигналов и мощность не измерены.",
        "source": {"path": W2_OPEN, "sha256": sha256_file(ROOT / W2_OPEN)},
        "summary": {"path": BENCHMARK, "section": BENCHMARK_SECTION, "sha256": sha256_file(ROOT / BENCHMARK)},
        "conditions": {
            "world_months": list(BENCHMARK_MONTHS), "world_months_null_long": list(BENCHMARK_MONTHS_LONG_NULL),
            "family_size": 7, "source": W2_DESIGN,
            "window_months": n_months_window, "window_in_measured_range": in_range,
            "note": "Доли относятся к мирам этой длины; при другой длине окна они не измерены."},
        "bound": "односторонняя верхняя 95% граница Клоппера–Пирсона — как записана в файле",
        "false_signals": {
            "per_family_any": {**cell(method["all_null"]["false_signal_per_family"]),
                               "what": "семей из 7 пар хотя бы с одним ложным сигналом, все типы симметричных миров"},
            "per_pair": {**cell(method["all_null"]["false_signal_per_pair"]),
                         "what": "пар с ложным сигналом, все типы симметричных миров"},
            "insufficient_data_on_null": cell(method["all_null"]["insufficient_data"]),
            "by_world": [{"world": w, **cell(v["false_signal_per_pair"]),
                          "insufficient_data": v["insufficient_data"]["numerator"]} for w, v in nulls],
        },
        "power": {
            "what": "доля обнаружения на парах с заданной асимметрией CPT⁺ − CPT⁻ (среднее по мирам — из файла), "
                    "поправка Холма по семье из 7 пар",
            "by_effect": [{"world": w, "asymmetry_mean": v["effect_cpt_up_minus_down_mean"],
                           **cell(v["detection_per_pair"])} for w, v in alts],
        },
        "author_self_assessment": {
            "what": "Собственные испытания автора метода (W9) — самооценка, не независимая проверка",
            "summary": {"path": BENCHMARK, "section": "Скрининг: собственные испытания автора метода"}},
    }


# ---------------------------------------------------------------- результат

def _base(request: dict) -> dict:
    return {"schema": SCHEMA, "function": FUNCTION, "status": "refused", "refusal_reason": None,
            "notice": NOTICE["refused"], "request": request, "data_source": None, "pair": None, "window": None,
            "statistics": None, "p_value": None, "p_adjusted": None, "holm": None, "core": None,
            "limits": list(MVP_LIMITS), "calibration": None, "provenance": None}


def _prov(request: dict, extra: dict | None = None, tidy_snap: dict | None = None) -> dict:
    inputs = {"declared_pairs": DECLARED_PAIRS, "config": CONFIG, "calibration_w2": W2_OPEN, "benchmark": BENCHMARK}
    if tidy_snap is None:
        inputs.update(tidy=TIDY, snapshot_manifest=SNAPSHOT_MANIFEST, build_manifest=BUILD_MANIFEST)
    p = provenance(inputs, {"request": request, **(extra or {})})
    if tidy_snap is not None:
        # Файл испытаний может лежать вне репозитория: пишется только имя и sha256, не путь.
        p["inputs"]["tidy_path"] = {"path": tidy_snap["file"], "sha256": tidy_snap["tidy_sha256"], "synthetic": True}
    p["procedure"] = {"name": PROCEDURE_NAME, "version": PROCEDURE_VERSION}
    return p


def _refused(out: dict, r: Refusal) -> dict:
    out["refusal_reason"] = {"code": r.code, "text": REASON_TEXT.get(r.code, r.code), "detail": r.detail, **r.extra}
    try:
        out["provenance"] = _prov(out["request"])
    except OSError:          # нет одного из файлов: отказ всё равно возвращается
        out["provenance"] = None
    return out


def run(input_id, output_id, start, end, *, tidy_path=None) -> dict:
    """Скрининг пары «вход → товар» на окне [start, end] (месяцы ГГГГ-ММ включительно). Исключений не поднимает
    на ошибках пользователя: статус refused и refusal_reason.

    tidy_path (T-SCREEN-2, только внутренний вызов Python; сервер его не передаёт) — путь к существующему файлу
    .csv формата mc_data/TIDY.md вместо снимка каталога, чтобы испытатель (W2) прогонял синтетические пары тем же
    кодом продукта. Файл читается замороженным mc_data.tidy, ряды помечаются синтетическими, каталог не
    используется: идентификатор ряда — название товара в файле. Пара из названий объявленной пары — объявленная
    (семья из 7); любая другая пара разных рядов файла — восьмая в семье (FAMILY_DEFINITION)."""
    request = {k: (v if isinstance(v, str) else repr(v))[:REQUEST_ECHO_CHARS]
               for k, v in (("input_id", input_id), ("output_id", output_id), ("start", start), ("end", end))}
    request["tidy_path"] = None if tidy_path is None else Path(str(tidy_path)).name[:REQUEST_ECHO_CHARS]
    out = _base(request)
    try:
        return _run(out, input_id, output_id, start, end, tidy_path)
    except Refusal as r:
        return _refused(_base(request), r)
    except DataError as exc:
        return _refused(_base(request), Refusal("data_error", "; ".join(exc.messages)[:500]))
    except (OSError, json.JSONDecodeError) as exc:     # файл снимка, объявления, конфигурации или справки не читается
        return _refused(_base(request), Refusal("data_error", f"{type(exc).__name__}: {exc}"[:500]))


def _run(out: dict, input_id: str, output_id: str, start: str, end: str, tidy_path=None) -> dict:
    request = out["request"]
    tidy = None if tidy_path is None else _check_tidy_path(tidy_path)
    sel = _resolve(input_id, output_id, start, end, tidy)
    chosen, family = sel["chosen"], sel["family"]
    config = _read_json(CONFIG)
    doc = _family_doc(family, sel["snapshot"]["observations"], start, end, viewed=None if tidy is None else False)
    core = _screen(doc, config)
    snap = sel["snapshot"]
    out["data_source"] = {"mode": "snapshot" if tidy is None else "tidy_path",
                          "file": TIDY if tidy is None else snap["file"], "sha256": snap["tidy_sha256"],
                          "synthetic": doc["synthetic"], "viewed_before_declaration":
                              doc["source"]["viewed_before_declaration"]}
    if tidy is not None:
        out["limits"].append(LIMIT_TIDY)
    position = [p["pair_id"] for p in family].index(chosen["pair_id"])
    sig = copy.deepcopy(core["signals"][position])
    d = sig["details"]
    n_months = len(doc["pairs"][position]["months"])
    out["pair"] = {k: chosen[k] for k in ("pair_id", "input_name", "output_name", "declared", "source")}
    out["pair"].update(input_id=input_id, output_id=output_id)
    out["window"] = {"start": start, "end": end, "n_months": n_months,
                     "first_month_used": d["first_month_used"], "last_month_used": d["last_month_used"],
                     "is_recorded_w9_window": (start, end) == RECORDED_WINDOW}
    out["statistics"] = {
        "n_months_used": sig["n_months_used"], "n_input_up": sig["n_input_up"], "n_input_down": sig["n_input_down"],
        "lag_k": sig["lag_k"], "cpt_up": sig["cpt_up"], "cpt_down": sig["cpt_down"], "asymmetry": sig["asymmetry"],
        "t_stat": d.get("t_stat"), "by_lag": sig["explanation"]["by_lag"], "bootstrap": d.get("bootstrap"),
        "min_data": config["min_data"]}
    out["p_value"], out["p_adjusted"] = sig["p_value"], sig["p_adjusted"]
    out["holm"] = {
        "method": core["family"]["method"], "alpha": core["family"]["alpha"], "family_size": core["family"]["size"],
        "definition": FAMILY_DEFINITION,
        "members": [{"pair_id": p["pair_id"], "declared": p["declared"], "core_status": s["status"],
                     "p_value": s["p_value"], "p_adjusted": s["p_adjusted"]}
                    for p, s in zip(family, core["signals"])]}
    out["core"] = sig
    out["calibration"] = calibration(n_months)
    if sig["status"] == "insufficient_data":
        out["status"] = "refused"
        out["refusal_reason"] = {
            "code": "insufficient_data", "text": REASON_TEXT["insufficient_data"], "reasons": d["reasons"],
            "detail": sig["explanation"]["text"],
            "have": {"rows": sig["n_months_used"], "input_up": sig["n_input_up"], "input_down": sig["n_input_down"]},
            "need": config["min_data"]}
    else:
        out["status"] = sig["status"]
    out["notice"] = NOTICE[out["status"]]
    out["provenance"] = _prov(request, {
        "family": [p["pair_id"] for p in family], "window": [start, end], "series_ids_from": sel["series_ids_from"],
        "tidy_matches_build_manifest": True if tidy is None else None,
        "core_input_sha256": core["input_sha256"], "core_config_sha256": core["procedure"]["config_sha256"],
        "core_output_content_hash": core["content_hash"]}, tidy_snap=None if tidy is None else snap)
    return out


# ---------------------------------------------------------------- обзор: все пары каталога на одном окне (T-SCREEN-3)

OVERVIEW_SCHEMA = "mc_mvp.screening_overview/0.1"
ECON_LABEL = "выбраны по механизму, часть рядов просматривалась до объявления"
W9_LABEL = ("объявлены 25.11.2026 до прогона W9; ряды просмотрены до объявления процедуры — применение метода, "
            "а не его проверка")
# Раскрытие: исполнитель SCREEN видел p этой пары до объявления пар ECON (журнал работы T-SCREEN-1).
SCREEN_SAW_BEFORE_ECON = {
    "feed_barley": "Исполнитель SCREEN видел p этой пары (0,016; окно 2021-01…2026-10; тогда в семье из 8) при "
                   "отладке 29.11.2026 около 17:45 (+05), до объявления пар ECON в 17:58; в коммиты и сообщения это "
                   "число не попадало.",
}
OVERVIEW_LIMITS = (
    "Статус строки — по поправке Холма внутри её объявленной семьи. Семей две, поэтому вероятность хотя бы одного "
    "ложного сигнала во всей таблице — до суммы уровней семей (до 0,10, если метод держит свой уровень). Столбец "
    "p_holm_table — поправка Холма по всем парам таблицы: если вся таблица читается как одна проверка, опираться "
    "нужно на него.",
    "Пары с общим рядом (например, несколько пар с рядом «Комбикорм» или «Кукуруза») статистически зависимы. Поправка "
    "Холма верна при любой зависимости, но сигналы таких пар не являются независимыми подтверждениями друг друга.",
)


def _family_label(family_id: str) -> str:
    return {"w9_declared": W9_LABEL, "econ_declared": ECON_LABEL}.get(
        family_id, "пара вне объявленных семей: добавлена к семье W9 восьмой")


def _econ_declared_count() -> int | None:
    path = ROOT / ECON_PAIRS
    if not path.is_file():
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    items = doc["pairs"] if isinstance(doc, dict) else doc
    return len(items) if isinstance(items, list) else None


def run_all(start, end) -> dict:
    """Обзор мониторинга: все пары каталога на окне [start, end] одной таблицей.

    Каждая объявленная семья (FAMILY_DEFINITION) считается одним входным документом замороженного mc_screen; p пары
    то же, что у run() по одной (SPEC 8.2), p_holm — поправка внутри семьи, как у run(); p_holm_table — справочно
    поправка Холма (mc_screen.model.holm) по всем парам таблицы. Ошибки ввода — refused с причиной."""
    request = {k: (v if isinstance(v, str) else repr(v))[:REQUEST_ECHO_CHARS] for k, v in (("start", start), ("end", end))}
    out = {"schema": OVERVIEW_SCHEMA, "function": FUNCTION, "status": "refused", "refusal_reason": None,
           "notice": "Обзор — исследовательский скрининг: сигнал — повод для исследования, не доказательство нарушения.",
           "request": request, "window": None, "family_definition": FAMILY_DEFINITION, "families": None,
           "table_wide": None, "rows": [], "counts": None, "limits": [*MVP_LIMITS, *OVERVIEW_LIMITS],
           "calibration": None, "provenance": None}
    try:
        return _run_all(out, start, end)
    except Refusal as r:
        out["refusal_reason"] = {"code": r.code, "text": REASON_TEXT.get(r.code, r.code), "detail": r.detail, **r.extra}
    except DataError as exc:
        out["refusal_reason"] = {"code": "data_error", "text": REASON_TEXT["data_error"],
                                 "detail": "; ".join(exc.messages)[:500]}
    except (OSError, json.JSONDecodeError) as exc:
        out["refusal_reason"] = {"code": "data_error", "text": REASON_TEXT["data_error"],
                                 "detail": f"{type(exc).__name__}: {exc}"[:500]}
    try:
        out["provenance"] = _prov(request)
    except OSError:
        out["provenance"] = None
    return out


def _run_all(out: dict, start: str, end: str) -> dict:
    from mc_screen.model import holm  # noqa: PLC0415 — замороженная поправка для справочного столбца

    _check_window(start, end)
    snap = _snapshot()
    names, ids_from = _series_names(snap["products"])
    declared = _declared_pairs()
    cat_pairs = _catalog_pairs(names)
    by_names = {(p["input_name"], p["output_name"]): p for p in cat_pairs}
    viewed_products = {n for p in declared for n in (p["input_name"], p["output_name"])}
    config = _read_json(CONFIG)

    # Строки таблицы: пары каталога в его порядке; без каталога — 7 объявленных пар (идентификатор — название).
    if cat_pairs:
        listed = cat_pairs
    else:
        listed = [{**p, "input_id": p["input_name"], "output_id": p["output_name"], "origin": DECLARED_PAIRS}
                  for p in declared]
    families: dict[str, list[dict]] = {"w9_declared": declared}
    econ = _econ_family(declared, cat_pairs)
    if econ:
        families["econ_declared"] = econ
    row_family: dict[str, str] = {}
    for p in listed:
        if (p["input_name"], p["output_name"]) in {(d["input_name"], d["output_name"]) for d in declared}:
            row_family[p["pair_id"]] = "w9_declared"
        elif p in econ:
            row_family[p["pair_id"]] = "econ_declared"
        elif p["input_name"] and p["output_name"]:
            fid = f"w9_declared+{p['pair_id']}"
            families[fid] = [*declared, {**p, "declared": False}]
            row_family[p["pair_id"]] = fid
    cores = {}
    for fid, fam in families.items():
        doc = _family_doc(fam, snap["observations"], start, end)
        cores[fid] = (fam, doc, _screen(doc, config))

    rows = []
    for p in listed:
        fid = row_family.get(p["pair_id"])
        if fid is None:
            rows.append({"pair_id": p["pair_id"], "input_id": p.get("input_id"), "output_id": p.get("output_id"),
                         "status": "refused", "refusal": {"code": "unknown_series", "text": REASON_TEXT["unknown_series"]},
                         "family": None, "origin": p.get("origin"), "p_value": None, "p_holm": None})
            continue
        fam, _doc, core = cores[fid]
        ids = [f["pair_id"] for f in fam]
        decl = next((d for d in declared if (d["input_name"], d["output_name"]) == (p["input_name"], p["output_name"])),
                    None)
        sig = core["signals"][ids.index(decl["pair_id"] if decl else p["pair_id"])]
        status = "refused" if sig["status"] == "insufficient_data" else sig["status"]
        origin = p.get("origin") or DECLARED_PAIRS
        row = {
            "pair_id": p["pair_id"], "input_id": p.get("input_id"), "output_id": p.get("output_id"),
            "input_name": p["input_name"], "output_name": p["output_name"],
            "status": status, "core_status": sig["status"],
            "p_value": sig["p_value"], "p_holm": sig["p_adjusted"], "p_holm_table": None,
            "refusal": None if status != "refused" else {
                "code": "insufficient_data", "text": REASON_TEXT["insufficient_data"], "reasons": sig["details"]["reasons"],
                "have": {"rows": sig["n_months_used"], "input_up": sig["n_input_up"], "input_down": sig["n_input_down"]},
                "need": config["min_data"]},
            "cpt_up": sig["cpt_up"], "cpt_down": sig["cpt_down"], "asymmetry": sig["asymmetry"],
            "n_months_used": sig["n_months_used"], "n_input_up": sig["n_input_up"], "n_input_down": sig["n_input_down"],
            "family": fid, "family_size": core["family"]["size"], "origin": origin,
            "selection": _family_label("econ_declared" if fid == "econ_declared" else
                                       "w9_declared" if fid == "w9_declared" else fid),
            "series_viewed_before_declaration": sorted({p["input_name"], p["output_name"]} & viewed_products),
        }
        if p["pair_id"] in SCREEN_SAW_BEFORE_ECON and fid == "econ_declared":
            row["disclosure"] = SCREEN_SAW_BEFORE_ECON[p["pair_id"]]
        rows.append(row)
    tested = [r for r in rows if r.get("p_value") is not None]
    table_m = len([r for r in rows if r.get("family")])
    adjusted = holm([r["p_value"] for r in tested], table_m) if tested else []
    for r, q in zip(tested, adjusted):
        r["p_holm_table"] = round(q, 10) + 0.0
    alpha = config["family"]["alpha"]
    n_months = len(next(iter(cores.values()))[1]["pairs"][0]["months"])
    out["status"] = "ok"
    out["window"] = {"start": start, "end": end, "n_months": n_months,
                     "is_recorded_w9_window": (start, end) == RECORDED_WINDOW}
    econ_declared = _econ_declared_count()
    out["families"] = [{
        "id": fid, "size": core["family"]["size"], "method": core["family"]["method"], "alpha": core["family"]["alpha"],
        "members": [f["pair_id"] for f in fam], "source": DECLARED_PAIRS if fid.startswith("w9_declared") else ECON_PAIRS,
        "selection": _family_label(fid),
        **({"declared_in_file": econ_declared,
            "note": None if econ_declared == len(fam) else "каталог принял не все объявленные пары: семья меньше "
                                                            "объявленной, поправка мягче"} if fid == "econ_declared" else {}),
    } for fid, (fam, _doc, core) in cores.items()]
    out["table_wide"] = {"method": "holm", "alpha": alpha, "size": table_m, "column": "p_holm_table",
                         "what": "справочно: поправка Холма по всем парам таблицы; на статус строки не влияет",
                         "signals_at_alpha": sum(1 for r in tested if r["p_holm_table"] <= alpha)}
    out["rows"] = rows
    out["counts"] = {s: sum(1 for r in rows if r["status"] == s) for s in ("signal", "no_signal", "refused")}
    out["calibration"] = calibration(n_months)
    extra_inputs = {"econ_pairs": ECON_PAIRS} if (ROOT / ECON_PAIRS).is_file() else {}
    out["provenance"] = _prov(dict(out["request"]), {
        "window": [start, end], "series_ids_from": ids_from, "tidy_matches_build_manifest": True,
        "families": {fid: [f["pair_id"] for f in fam] for fid, (fam, _d, _c) in cores.items()},
        "core_output_content_hash": {fid: core["content_hash"] for fid, (_f, _d, core) in cores.items()},
        "core_input_sha256": {fid: core["input_sha256"] for fid, (_f, _d, core) in cores.items()}})
    for k, v in extra_inputs.items():
        out["provenance"]["inputs"][k] = {"path": v, "sha256": sha256_file(ROOT / v)}
    return out


def overview_timing(start: str = RECORDED_WINDOW[0], end: str = RECORDED_WINDOW[1], runs: int = 3) -> dict:
    """Время run_all на всех парах каталога: холодный запуск (без кэша) и повтор окна (расчёт ядра из кэша)."""
    cold, warm = [], []
    for _ in range(runs):
        clear_cache()
        t0 = time.perf_counter()
        res = run_all(start, end)
        cold.append(time.perf_counter() - t0)
        t0 = time.perf_counter()
        again = run_all(start, end)
        warm.append(time.perf_counter() - t0)
        if again != res:
            raise RuntimeError("повтор окна дал другой результат")
    return {"what": "секунды на один вызов run_all(); холодный — без кэша (снимок и все семьи заново), повтор — то же "
                    "окно, расчёт ядра из кэша по sha256 входа",
            "window": [start, end], "pairs": len(res["rows"]),
            "cold_seconds": [round(x, 4) for x in cold], "warm_seconds": [round(x, 4) for x in warm],
            "cold_median": round(statistics.median(cold), 4), "warm_median": round(statistics.median(warm), 4),
            "repeat_identical": True,
            "machine": {"python": platform.python_version(), "machine": platform.machine(), "cpu_count": os.cpu_count()},
            "conditions": "машина общая с другими исполнителями: замер с фоновой нагрузкой"}


# ---------------------------------------------------------------- подсказка: мощность и длина окна

W9_ALT = "evidence/w9/eval_alt.json"


def _ru(x: float) -> str:
    return f"{x:g}".replace(".", ",")

W9_WORLDS = "mc_screen/synth.py"
POWER_TARGET = 0.8


def power_by_length() -> dict:
    """Измеренные точки «длина ряда × асимметрия → доля обнаружения» из записанных файлов (новых прогонов нет).

    Подсказка специалисту, какой длины окно нужно для мощности 0,8. Точки двух источников показаны раздельно:
    независимый оценщик W2 (открытые миры, семья из 7 пар с Холмом — как в F3) и самооценка автора W9 (одна пара
    на запуск, без поправки Холма: при семье из 7 пар мощность была бы не выше). Параметры миров W9 (длина,
    асимметрия по построению, шум) читаются из определения миров mc_screen/synth.py, доли — из evidence/w9/eval_alt.json.
    «Мощность 0,8 не достигнута» пишется только там, где верхняя 95% граница из файла ниже 0,8.
    """
    import math  # noqa: PLC0415
    from mc_screen.synth import ALT_WORLDS  # noqa: PLC0415 — только чтение объявленных параметров миров

    w2 = _read_json(W2_OPEN)
    w9 = _read_json(W9_ALT)
    rows = []
    for world, v in w2["method"].items():
        if v.get("null") is not False:
            continue
        c = v["detection_per_pair"]
        rows.append({"source": W2_OPEN, "status": "независимый оценщик W2, открытые миры", "world": world,
                     "months": list(BENCHMARK_MONTHS), "asymmetry": v["effect_cpt_up_minus_down_mean"],
                     "asymmetry_note": "среднее CPT⁺ − CPT⁻ по мирам — из файла",
                     "family_size": 7, "numerator": c["numerator"], "denominator": c["denominator"],
                     "upper_95": c["upper_95"], "target_not_reached": c["upper_95"] < POWER_TARGET})
    measured = {w["world"]: w for w in w9["worlds"]}
    for spec in ALT_WORLDS:
        m = measured.get(spec.name)
        if m is None:
            continue
        rows.append({"source": W9_ALT, "status": "самооценка автора W9 на собственных мирах", "world": spec.name,
                     "months": [spec.months, spec.months],
                     "asymmetry": round(math.fsum(spec.b_up) - math.fsum(spec.b_down), 10),
                     "asymmetry_within_k": round(math.fsum(spec.b_up[:4]) - math.fsum(spec.b_down[:4]), 10),
                     "asymmetry_note": f"по построению мира ({W9_WORLDS})", "noise_sd": spec.noise_sd,
                     "noise_ar": spec.noise_ar, "input_drift": spec.input_drift, "missing_share": spec.missing_share,
                     "family_size": m["pairs_per_run"], "numerator": m["main"]["runs_with_signal"],
                     "denominator": m["runs"], "insufficient_data": m["main"]["pairs"]["insufficient_data"],
                     "upper_95": m["main"]["runs_with_signal_cp_upper95"],
                     "target_not_reached": m["main"]["runs_with_signal_cp_upper95"] < POWER_TARGET})
    open_rows = [r for r in rows if not r["target_not_reached"]]
    base_noise = {r["noise_sd"] for r in rows if r["world"] == "alt_magnitude"}
    longest = max((r for r in rows if r["source"] == W9_ALT and r.get("noise_sd") in base_noise and r["asymmetry"] > 0),
                  key=lambda r: r["months"][0])
    w2_best = max((r for r in rows if r["source"] == W2_OPEN), key=lambda r: r["numerator"] / r["denominator"])
    quiet = [r for r in rows if r.get("noise_sd") is not None and r["noise_sd"] < min(base_noise)]
    usual = [r for r in rows if r not in quiet]          # базовый или повышенный шум
    return {
        "what": "Какой длины окно нужно для мощности 0,8: измеренные точки из записанных файлов, без новых прогонов",
        "target_power": POWER_TARGET,
        "sources": {W2_OPEN: sha256_file(ROOT / W2_OPEN), W9_ALT: sha256_file(ROOT / W9_ALT),
                    W9_WORLDS: sha256_file(ROOT / W9_WORLDS), W2_DESIGN: sha256_file(ROOT / W2_DESIGN)},
        "bound": "односторонняя верхняя 95% граница Клоппера–Пирсона — как записана в файле; нижней границы в "
                 "файлах нет, поэтому достижение 0,8 этими данными не подтверждается",
        "rows": rows,
        "rows_target_not_reached": len(rows) - len(open_rows),
        "rows_not_excluded": [r["world"] for r in open_rows],
        "not_lowered_noise_all_below_target": all(r["target_not_reached"] for r in usual),
        "conclusion": (
            f"Точек без пониженного шума — {len(usual)}; у "
            f"{'всех' if all(r['target_not_reached'] for r in usual) else 'не всех'} верхняя 95% граница доли "
            f"обнаружения ниже 0,8, то есть мощность 0,8 в них не достигнута. Самая длинная измеренная серия с "
            f"асимметрией при базовом шуме — {longest['months'][0]} месяцев при A = {_ru(longest['asymmetry'])} "
            f"(самооценка автора, одна пара без поправки Холма): {longest['numerator']} из {longest['denominator']}. "
            f"В семье из 7 пар при {BENCHMARK_MONTHS[0]}–{BENCHMARK_MONTHS[1]} месяцах (независимый оценщик, "
            f"открытые миры) лучшая точка — {w2_best['numerator']} из {w2_best['denominator']} при средней "
            f"асимметрии {_ru(round(w2_best['asymmetry'], 2))}. Мощность 0,8 не исключена только в мирах: "
            f"{', '.join(r['world'] for r in open_rows) or 'нет'}"
            f"{' (шум ниже базового)' if open_rows and all(r in quiet for r in open_rows) else ''}. Окно набора 1329 — не "
            "длиннее 70 месяцев. Длина окна, при которой мощность 0,8 достигается без пониженного шума, этими файлами "
            "не измерена; для ответа нужен отдельный прогон с известной истиной по длинам окна (предложение для W2)."),
        "note": "eval_alt.json записан процедурой 0.1.0; в 0.1.1 изменено только объяснение, оценки и p те же "
                "(mc_screen/SPEC.md, «Версии»). Сигнал — повод для исследования, не доказательство нарушения.",
    }


# ---------------------------------------------------------------- регрессия и замер

def regression(timing_runs: int = 1) -> dict:
    """7 объявленных пар на записанном окне W9 против записанных сигналов; время холодного и тёплого запуска."""
    recorded = _read_json(RECORDED_W9)
    by_id = {s["pair_id"]: s for s in recorded["signals"]}
    rows, cold, warm = [], [], []
    ids_from = _series_names(_snapshot()["products"])[1]
    for p in _declared_pairs():
        ids = (series_id(p["input_name"]), series_id(p["output_name"]))
        for _ in range(timing_runs):
            clear_cache()
            t0 = time.perf_counter()
            res = run(*ids, *RECORDED_WINDOW)
            cold.append(time.perf_counter() - t0)
        t0 = time.perf_counter()
        run(*ids, *RECORDED_WINDOW)
        warm.append(time.perf_counter() - t0)
        rec = by_id[p["pair_id"]]
        live = res["core"] or {}
        fields = ("status", "n_months_used", "n_input_up", "n_input_down", "cpt_up", "cpt_down", "asymmetry",
                  "p_value", "p_adjusted")
        rows.append({
            "pair_id": p["pair_id"], "input": p["input_name"], "output": p["output_name"],
            "input_id": ids[0], "output_id": ids[1], "live_pair_id": (res["pair"] or {}).get("pair_id"),
            "recorded": {k: rec[k] for k in fields}, "live": {k: live.get(k) for k in fields},
            "mvp_status_expected": "refused" if rec["status"] == "insufficient_data" else rec["status"],
            "mvp_status": res["status"],
            "refusal_reasons": (res["refusal_reason"] or {}).get("reasons"),
            "count_ge": {"recorded": (rec["details"].get("bootstrap") or {}).get("count_ge"),
                         "live": ((live.get("details") or {}).get("bootstrap") or {}).get("count_ge")},
            "core_signal_identical": live == rec,
            "core_output_content_hash_identical":
                (res["provenance"] or {}).get("params", {}).get("core_output_content_hash") == recorded["content_hash"],
            "family_size": (res["holm"] or {}).get("family_size")})
    ok = all(r["core_signal_identical"] and r["core_output_content_hash_identical"]
             and r["mvp_status"] == r["mvp_status_expected"] and r["live_pair_id"] == r["pair_id"] for r in rows)
    return {
        "what": "F3 регрессия: 7 объявленных пар на записанном окне W9 через mc_mvp.screening_live.run",
        "command": "python -m mc_mvp.screening_live --regression evidence/mvp/screening/regression.json",
        "recorded": {"path": RECORDED_W9, "sha256": sha256_file(ROOT / RECORDED_W9),
                     "content_hash": recorded["content_hash"], "procedure": recorded["procedure"]},
        "window": list(RECORDED_WINDOW),
        "series_ids_from": ids_from,
        "family_definition": FAMILY_DEFINITION,
        "pairs": rows,
        "pairs_matching": sum(r["core_signal_identical"] for r in rows),
        "pairs_total": len(rows),
        "all_match": ok,
        "timing": {
            "what": "секунды на один вызов run(); холодный — без кэша (снимок и расчёт заново), тёплый — повтор "
                    "того же окна (расчёт ядра из кэша по sha256 входа)",
            "cold_seconds": [round(x, 4) for x in cold], "warm_seconds": [round(x, 4) for x in warm],
            "cold_median": round(statistics.median(cold), 4), "cold_max": round(max(cold), 4),
            "warm_median": round(statistics.median(warm), 4),
            "machine": {"python": platform.python_version(), "machine": platform.machine(),
                        "cpu_count": os.cpu_count()},
            "conditions": "машина общая с другими исполнителями (параллельные задачи): замер с фоновой нагрузкой; "
                          "время — wall-clock одного вызова в процессе Python, без запуска интерпретатора"},
        "note": "Совпадение показывает, что F3 вызывает замороженную процедуру на том же входе; правильность метода "
                "оно не доказывает. Сигнал хлеб ← мука 1 сорта (p с поправкой 0,021) — повод для исследования, не "
                "доказательство нарушения.",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_mvp.screening_live", description=__doc__.splitlines()[0])
    ap.add_argument("--regression", help="записать регрессию 7 пар и замер времени в этот файл")
    ap.add_argument("--timing-runs", type=int, default=3, help="холодных запусков на пару для замера")
    ap.add_argument("--power-table", help="записать таблицу «мощность и длина окна» (только чтение файлов)")
    ap.add_argument("--overview", help="записать обзор run_all на записанном окне W9 и замер времени в этот файл")
    ap.add_argument("--pair", nargs=4, metavar=("INPUT_ID", "OUTPUT_ID", "START", "END"), help="один запуск")
    a = ap.parse_args(argv)
    if a.pair:
        print(json.dumps(run(*a.pair), ensure_ascii=False, indent=2, sort_keys=True))
    if a.overview:
        rep = {"timing": overview_timing(runs=a.timing_runs), "overview": run_all(*RECORDED_WINDOW),
               "command": "python -m mc_mvp.screening_live --overview evidence/mvp/screening/run_all.json"}
        Path(a.overview).parent.mkdir(parents=True, exist_ok=True)
        Path(a.overview).write_text(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"пар {rep['timing']['pairs']}: холодный запуск медиана {rep['timing']['cold_median']} с, повтор окна "
              f"{rep['timing']['warm_median']} с; {rep['overview']['counts']}")
    if a.power_table:
        table = power_by_length()
        Path(a.power_table).parent.mkdir(parents=True, exist_ok=True)
        Path(a.power_table).write_text(json.dumps(table, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                       encoding="utf-8")
        print(table["conclusion"])
    if a.regression:
        rep = regression(a.timing_runs)
        Path(a.regression).parent.mkdir(parents=True, exist_ok=True)
        Path(a.regression).write_text(json.dumps(rep, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                      encoding="utf-8")
        print(f"пар совпало {rep['pairs_matching']} из {rep['pairs_total']}; холодный запуск: медиана "
              f"{rep['timing']['cold_median']} с, наибольшее {rep['timing']['cold_max']} с")
        return 0 if rep["all_match"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
