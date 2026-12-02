"""F1. Каталог данных: какие реальные ряды есть в снимке Статкомитета и какие пары «вход -> товар» допустимы.

Чтение снимка — замороженными функциями mc_data (read_tidy), логика чтения не копируется. Сводка по ряду
(число наблюдений, первый и последний месяц, пропуски) считается здесь по строкам снимка; тесты сверяют её
с независимым пересчётом прямо по CSV.

Интерфейс (docs/MVP.md): list_series(), series(id), pairs(). Ошибка пользователя (неизвестный ряд, плохая пара) —
словарь со status = "refused" и refusal_reason, не исключение.

    python -m mc_mvp.catalog          # записать evidence/mvp/data/catalog.json
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from mc_data.siat_datasets import DATASETS
from mc_data.tidy import read_tidy

from . import CORE_TAG, VERSION
from .provenance import ROOT, provenance, sha256_file

SNAPSHOT_CSV = "data/tidy/siat_1329_20261125.csv"
SNAPSHOT_MANIFEST = "data/raw/siat_1329_20261125/manifest.json"
REAL_PAIRS = "mc_model/real_pairs.json"
ECON_PAIRS = "mc_mvp/econ/pairs.json"
DATASET = "1329"
EVIDENCE = "evidence/mvp/data/catalog.json"

# Названия товаров: латинский идентификатор, узбекское название (латиница, официальная орфография: ʻ U+02BB в
# o'/g', ʼ U+02BC для тутук белгиси). Узбекские названия не вычитаны носителем языка (поле name_uz_status).
_SLUGS: dict[str, str] = {
    "Рис": "rice",
    "Ячмень": "barley",
    "Пшеница": "wheat",
    "Кукуруза": "maize",
    "Отруби": "bran",
    "Шрот": "oilseed_meal",
    "Шелуха": "husk",
    "Комбикорм": "compound_feed",
    "Мука пшеничная высшего сорта": "flour_high",
    "Мука пшеничная первого сорта": "flour_first",
    "Хлеб пшеничный из муки 1-го сорта": "bread_first",
    "Говядина": "beef",
    "Баранина": "mutton",
    "Мясо птицы": "poultry",
    "Рыба всякая": "fish",
    "Молоко свежее (1 литр)": "milk",
    "Яйца (10 штук)": "eggs",
    "Масло хлопковое (1 литр)": "oil_cotton",
    "Масло подсолнечное (1 литр)": "oil_sunflower",
    "Масло сливочное": "butter",
    "Лимоны": "lemons",
    "Яблоки": "apples",
    "Груши": "pears",
    "Виноград": "grapes",
    "Арбуз": "watermelon",
    "Дыня": "melon",
    "Кишмиш": "raisins",
    "Капуста": "cabbage",
    "Огурцы": "cucumbers",
    "Помидоры": "tomatoes",
    "Баклажаны": "eggplants",
    "Перец болгарский": "pepper",
    "Тыква": "pumpkin",
    "Морковь": "carrots",
    "Чеснок": "garlic",
    "Лук репчатый": "onion",
    "Картофель": "potatoes",
    "Фасоль": "beans",
    "Горох": "peas",
    "Маш": "mung",
    "Сахар песок": "sugar",
    "Крупа манная": "semolina",
}
NAMES_UZ_FILE = "mc_mvp/names_uz.json"
NAME_UZ_OFFICIAL = ("официальное название из поля Klassifikator набора 1329 (апострофы приведены к ʻ U+02BB и ʼ U+02BC); "
                    "оно названо источником, не переводом проекта")
NAME_UZ_MISSING = "официального узбекского названия нет в mc_mvp/names_uz.json: ряд новее файла названий"


def load_names_uz() -> dict[str, str]:
    """{русское название ряда: официальное узбекское название} из mc_mvp/names_uz.json."""
    doc = json.loads((ROOT / NAMES_UZ_FILE).read_text(encoding="utf-8"))
    return {k: v["uz"] for k, v in doc["names"].items()}


def official_uz(text: str) -> str:
    """Апостроф после o/g (в любом регистре) -> ʻ U+02BB, любой другой апостроф -> ʼ U+02BC (официальная орфография)."""
    out = []
    for i, ch in enumerate(text):
        if ch in "'`\u2018\u2019":
            out.append("\u02bb" if i and text[i - 1] in "oOgG" else "\u02bc")
        else:
            out.append(ch)
    return "".join(out)


def extract_names_uz(raw: bytes, source_name: str = "sdmx_data_1329.json") -> dict:
    """Названия рядов (RU -> UZ) из сырого файла выгрузки siat. Метаданные не читаются и не копируются.

    Берутся только поля Klassifikator_ru и Klassifikator каждой позиции; значение, похожее на контакт
    (почта, телефон), или пустое — отказ ValueError. Получатель: mc_mvp/names_uz.json.
    """
    from mc_data.adapters.base import load_json_strict
    from .refresh import CONTACT_LIKE, DATE_LIKE

    doc = load_json_strict(raw, source_name)
    names = {}
    for item in doc[0]["data"]:
        ru, uz = item["Klassifikator_ru"].strip(), item["Klassifikator"].strip()
        if not ru or not uz:
            raise ValueError("пустое название ряда в файле")
        for text in (ru, uz):
            if CONTACT_LIKE.search(DATE_LIKE.sub(" ", text)):
                raise ValueError(f"название похоже на контакт: {text!r}")
        if ru in names:
            raise ValueError(f"название {ru!r} повторяется")
        names[ru] = {"uz": official_uz(uz), "uz_as_in_file": uz}
    return {"source": "siat.stat.uz, набор 1329, поле Klassifikator (узбекская латиница) каждой позиции; "
                      "поля метаданных набора не копировались",
            "orthography": "апостроф после o/g приведён к ʻ (U+02BB), прочие — к ʼ (U+02BC); исходная запись — в uz_as_in_file",
            "names": names}


_UNITS_UZ = {"сум/кг": "soʻm/kg", "сум/л": "soʻm/l", "сум/10 шт": "soʻm/10 dona"}
_REGIONS_UZ = {"Республика Узбекистан": "Oʻzbekiston Respublikasi"}
_VARIABLE_RU = {"retail_price_stores": "средняя розничная цена в магазинах"}
_VARIABLE_UZ = {"retail_price_stores": "doʻkonlardagi oʻrtacha chakana narx"}


def _month(date_text: str) -> str:
    return date_text[:7]


def _month_range(first: str, last: str) -> list[str]:
    y, m = int(first[:4]), int(first[5:7])
    ly, lm = int(last[:4]), int(last[5:7])
    out = []
    while (y, m) <= (ly, lm):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _slug(product: str) -> str:
    if product in _SLUGS:
        return _SLUGS[product]
    import hashlib
    return "s_" + hashlib.sha256(product.encode("utf-8")).hexdigest()[:8]


@lru_cache(maxsize=4)
def _build(csv_rel: str = SNAPSHOT_CSV) -> tuple[dict, ...]:
    path = ROOT / csv_rel
    rows = read_tidy(path)
    snap_sha = sha256_file(path)
    ds = DATASETS[DATASET]
    raw_sha = ds["known_snapshots"][0]["sha256"].removeprefix("sha256:")
    names_uz = load_names_uz()
    by: dict[tuple, list] = {}
    for r in rows:
        by.setdefault(r.series, []).append(r)
    out = []
    for (product, region, variable), rs in sorted(by.items()):
        months = sorted({_month(r.period_start) for r in rs})
        expected = _month_range(months[0], months[-1])
        have = set(months)
        missing = [m for m in expected if m not in have]
        units = sorted({r.unit for r in rs})
        unit = units[0]
        out.append({
            "id": _slug(product),
            "product_ru": product,
            "name_ru": product,
            "name_uz": names_uz.get(product),
            "name_uz_status": NAME_UZ_OFFICIAL if product in names_uz else NAME_UZ_MISSING,
            "name_uz_source": NAMES_UZ_FILE if product in names_uz else None,
            "variable": variable,
            "variable_ru": _VARIABLE_RU.get(variable, variable),
            "variable_uz": _VARIABLE_UZ.get(variable),
            "region": region,
            "region_uz": _REGIONS_UZ.get(region),
            "unit": unit,
            "unit_uz": _UNITS_UZ.get(unit),
            "units_seen": units,
            "freq": "monthly",
            "periods": [months[0], months[-1]],
            "n_obs": len(rs),
            "missing": len(missing),
            "missing_periods": missing,
            "source": f"{ds['source_name']} ({ds['title']}), код показателя 1.11.03.0003",
            "source_url": ds["default_snapshot"]["url"],
            "snapshot_file": csv_rel,
            "snapshot_sha256": snap_sha,
            "raw_sha256": raw_sha,
            "retrieved_at": ds["default_snapshot"]["retrieved_at"],
        })
    ids = [s["id"] for s in out]
    if len(set(ids)) != len(ids):
        raise RuntimeError("идентификаторы рядов каталога не уникальны")
    return tuple(out)


def list_series() -> list[dict]:
    """Все ряды снимка. Копии: изменение результата кэш не портит."""
    return [{**s, "periods": list(s["periods"]), "missing_periods": list(s["missing_periods"]),
             "units_seen": list(s["units_seen"]), "status": "ok"} for s in _build()]


def series(id: str) -> dict:  # noqa: A002 - имя из интерфейса docs/MVP.md
    for s in list_series():
        if s["id"] == id:
            return s
    return {"status": "refused", "refusal_reason": f"ряда «{id}» нет в каталоге; допустимые идентификаторы — list_series()",
            "id": id}


def _resolve(ref, index: dict[str, dict]) -> str | None:
    """Идентификатор ряда по записи пары: id ряда или русское название товара."""
    if not isinstance(ref, str):
        return None
    if ref in index:
        return ref
    for s in index.values():
        if s["product_ru"] == ref:
            return s["id"]
    return None


def _load_pair_sources() -> tuple[list[dict], list[dict]]:
    """Сырые записи пар: (из real_pairs.json, из econ/pairs.json) + ошибки чтения файла как отказы."""
    real = json.loads((ROOT / REAL_PAIRS).read_text(encoding="utf-8"))
    base = [{"id": p.get("id"), "input": p.get("input"), "output": p.get("product"), "origin": REAL_PAIRS,
             "rationale": real.get("proxy_note") or real.get("rule")} for p in real.get("pairs", [])]
    extra: list[dict] = []
    econ = ROOT / ECON_PAIRS
    if econ.exists():
        try:
            data = json.loads(econ.read_text(encoding="utf-8"))
            items = data["pairs"] if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise ValueError("«pairs» не список")
        except (ValueError, KeyError, OSError) as exc:
            return base, [{"id": None, "origin": ECON_PAIRS, "_file_error": f"файл пар ECON не читается: {exc}"}]
        for p in items:
            if not isinstance(p, dict):
                extra.append({"id": None, "origin": ECON_PAIRS, "_file_error": "запись пары не объект"})
                continue
            extra.append({
                "id": p.get("id"),
                "input": p.get("input_id", p.get("input")),
                "output": p.get("output_id", p.get("output", p.get("product"))),
                "origin": ECON_PAIRS,
                "rationale": p.get("rationale") or p.get("mechanism") or p.get("mechanism_ru") or p.get("reason"),
            })
    return base, extra


def pairs_checked() -> dict:
    """Все пары с проверкой: {"pairs": допустимые, "refused": отклонённые с причиной, "provenance": ...}."""
    index = {s["id"]: s for s in _build()}
    ok, refused, seen = [], [], set()
    base, extra = _load_pair_sources()
    for p in base + extra:
        pid = p.get("id")
        reason = p.get("_file_error")
        in_id = out_id = None
        if reason is None:
            if not isinstance(pid, str) or not pid:
                reason = "у пары нет идентификатора"
            elif pid in seen:
                reason = f"идентификатор пары «{pid}» повторяется"
            else:
                in_id, out_id = _resolve(p.get("input"), index), _resolve(p.get("output"), index)
                if in_id is None:
                    reason = f"ряда входа «{p.get('input')}» нет в снимке"
                elif out_id is None:
                    reason = f"ряда товара «{p.get('output')}» нет в снимке"
                elif in_id == out_id:
                    reason = "вход и товар — один и тот же ряд"
                elif not p.get("rationale"):
                    reason = "у пары нет обоснования механизма"
        if reason is not None:
            refused.append({"id": pid, "origin": p["origin"], "status": "refused", "refusal_reason": reason})
            continue
        seen.add(pid)
        ok.append({"id": pid, "input_id": in_id, "output_id": out_id,
                   "input_name_ru": index[in_id]["name_ru"], "output_name_ru": index[out_id]["name_ru"],
                   "input_name_uz": index[in_id]["name_uz"], "output_name_uz": index[out_id]["name_uz"],
                   "rationale": p.get("rationale"), "origin": p["origin"], "status": "ok"})
    inputs = {"snapshot": SNAPSHOT_CSV, "real_pairs": REAL_PAIRS}
    if (ROOT / ECON_PAIRS).exists():
        inputs["econ_pairs"] = ECON_PAIRS
    return {"pairs": ok, "refused": refused, "provenance": provenance(inputs)}


def pairs() -> list[dict]:
    """Допустимые пары «input_id -> output_id»; отклонённые — в pairs_checked()["refused"]."""
    return pairs_checked()["pairs"]


def catalog() -> dict:
    s = list_series()
    chk = pairs_checked()
    return {"mvp_version": VERSION, "core_tag": CORE_TAG, "dataset": DATASET, "series_count": len(s), "series": s,
            "pairs": chk["pairs"], "pairs_refused": chk["refused"], "provenance": chk["provenance"],
            "honest_note": "Каталог перечисляет имеющиеся ряды и их пропуски; он не оценивает достоверность данных "
                           "и не делает выводов о поведении продавцов."}


def write_evidence(path: str = EVIDENCE) -> Path:
    out = ROOT / path
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(catalog(), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
                   newline="\n")    # без newline Windows пишет CRLF и переписывает файл в репозитории
    return out



# ---------------------------------------------------------------------------------------------------------
# T-DATA-2. Официальные наборы siat, которые дали бы прямые издержки, и адаптер чтения такого файла.
# Список — факты с открытых страниц siat.stat.uz (страницы наборов, 29.11.2026); сами файлы не скачивались.
# ---------------------------------------------------------------------------------------------------------
_PAGE = "https://siat.stat.uz/data/{id}/?lang=en"
_VERIFIED_PAGE = "страница набора открыта 29.11.2026"
_VERIFIED_CATALOG = ("строка каталога https://siat.stat.uz/data/ (29.11.2026); страница самого набора не открывалась: "
                     "код, название и периодичность по названию в каталоге не проверены по странице")

COST_DATASETS: list[dict] = [
    {"siat_id": "1581", "code": "1.11.02.0001", "kind": "ppi_industry", "freq": "monthly", "unit": "процент к предыдущему месяцу",
     "title_en": "Dynamics of the producer price index of industrial goods (to the previous month)",
     "content": "сводный индекс; добыча; обрабатывающая промышленность с подотраслями (пищевые продукты, напитки, "
                "текстиль, химия, нефтепродукты, неметаллические минералы, металлургия, металлоизделия, электрооборудование, "
                "автотранспорт); электроэнергия, газ, пар; водоснабжение и отходы",
     "periods": "2013-01 .. 2026-10 (на 29.11.2026)", "updated": "2026-11-16", "verified": _VERIFIED_PAGE,
     "usefulness": "цены производителей по видам деятельности: выход одной отрасли и вход для следующей (например, "
                   "«пищевые продукты» для торговли); по отдельному товару разбивки нет",
     "adapter_ready": True},
    {"siat_id": "2961", "code": "1.11.02.0023", "kind": "ppi_agriculture", "freq": "quarterly", "unit": "процент к предыдущему кварталу",
     "title_en": "Dynamics of the price index of producers of agricultural, forestry and fisheries products (compared to the previous quarter)",
     "content": "сельское, лесное и рыбное хозяйство в целом; сельскохозяйственная продукция и охота; лесное хозяйство; рыба",
     "periods": "2022-Q2 .. 2026-Q2", "updated": "2026-07-10", "verified": _VERIFIED_PAGE,
     "usefulness": "цены производителей сельхозпродукции — вход переработки (зерно, молоко, мясо); по отдельному товару "
                   "разбивки нет; квартальный",
     "adapter_ready": False},
    {"siat_id": "3769", "code": "1.11.02.0030", "kind": "ppi_agriculture", "freq": "quarterly", "unit": "процент к тому же кварталу прошлого года",
     "title_en": "Producer price index for agriculture, forestry and fishery products (against the same quarter of the prior year)",
     "content": "те же четыре строки, что у 2961", "periods": "2023-Q1 .. 2026-Q2", "updated": "2026-07-10",
     "verified": _VERIFIED_PAGE, "usefulness": "то же, что 2961, но к тому же кварталу прошлого года", "adapter_ready": False},
    {"siat_id": "1577", "code": "1.11.02.0003", "kind": "ppi_industry", "freq": "annual", "unit": "доля (к декабрю прошлого года)",
     "title_en": "Annual dynamics of the producer price index for industrial goods (to December of the previous year)",
     "content": "одна строка — Республика в целом", "periods": "2000 .. 2025", "updated": "2026-01-16", "verified": _VERIFIED_PAGE,
     "usefulness": "годовой, без разбивки: для пар по месяцам не подходит", "adapter_ready": False},
    {"siat_id": "2959", "code": "1.11.02.0021", "kind": "ppi_industry", "freq": "annual", "unit": "процент (к декабрю прошлого года)",
     "title_en": "Annual dynamics of the producer price index of industrial goods by type (by December of the previous year)",
     "content": "виды деятельности, как у 1581", "periods": "2016 .. 2025", "updated": "2026-01-16", "verified": _VERIFIED_PAGE,
     "usefulness": "годовой: ориентир, для окон по месяцам не подходит", "adapter_ready": False},
    {"siat_id": "1320", "code": "1.11.02.0016", "kind": "import_price", "freq": "monthly", "unit": "индекс к предыдущему месяцу (единица не проверена)",
     "title_en": "Import price index dynamics (to the previous month) — по названию на узбекском в каталоге",
     "content": "состав разбивки неизвестен: страница не открывалась", "periods": "неизвестно", "updated": "неизвестно",
     "verified": _VERIFIED_CATALOG,
     "usefulness": "импортные цены входов; пригоден, только если в наборе есть группы товаров (проверить после скачивания директором)",
     "adapter_ready": True},
    {"siat_id": "1323", "code": "1.11.02.0017", "kind": "import_price", "freq": "annual", "unit": "индекс к декабрю прошлого года (единица не проверена)",
     "title_en": "Import price index annual dynamics (to December of the previous year) — по каталогу",
     "content": "неизвестно", "periods": "неизвестно", "updated": "неизвестно", "verified": _VERIFIED_CATALOG,
     "usefulness": "годовой: для окон по месяцам не подходит", "adapter_ready": False},
    {"siat_id": "506", "code": "2.02.02.1000", "kind": "wages", "freq": "quarterly", "unit": "сум (единица не проверена)",
     "title_en": "Average monthly nominal accrued wages by type of economic activity (quarterly) — по каталогу",
     "content": "по видам экономической деятельности; точный состав не открывался", "periods": "неизвестно", "updated": "неизвестно",
     "verified": _VERIFIED_CATALOG,
     "usefulness": "прямые издержки на труд по видам деятельности (пищевая промышленность, торговля); квартальный",
     "adapter_ready": False},
    {"siat_id": "464", "code": "2.02.02.1100", "kind": "wages", "freq": "annual", "unit": "сум",
     "title_en": "Average monthly nominal accrued wages by type of economic activity (annual)",
     "content": "19 видов экономической деятельности (сельское хозяйство, обработка, торговля, гостиницы и питание и др.)",
     "periods": "2019 .. 2025", "updated": "2026-07-08", "verified": _VERIFIED_PAGE,
     "usefulness": "заработная плата по видам деятельности; годовой — для окон по месяцам не подходит, годится как справка "
                   "экономиста", "adapter_ready": False},
]
for _d in COST_DATASETS:
    _d["url"] = _PAGE.format(id=_d["siat_id"])
    _d["download_note"] = "файл не скачивался; скачивание выполняет директор отдельно"

COST_COVERAGE_NOTE = (
    "Ни один из этих наборов не даёт цену входа конкретного товара. Индексы цен производителей и импорта и зарплата "
    "даны по видам деятельности или в целом; месячный ряд по товару (как комбикорм в наборе 1329) в списке есть "
    "только у набора 1329 (розничная цена, заместитель). Прямых издержек по товару открытые наборы не дают; "
    "их мог бы дать орган с правом запроса сведений. Поиск шёл по каталогу siat и странице stat.uz «цены и индексы» "
    "и не исчерпывающий: номера 1314 (экспорт, месячный) и 1321/1323 (годовые) найдены только в каталоге."
)


def cost_datasets() -> dict:
    return {"datasets": [dict(d) for d in COST_DATASETS], "note": COST_COVERAGE_NOTE}


# --- Адаптер файла набора-индекса (формат выгрузки siat, как у набора 1329) -------------------------------

_CYR_EM = "М"
_PERIOD_KEY = re.compile("^([0-9]{4})-([MМ])([0-9]{2})$")
_ITEM_FIELDS = ("Code", "Klassifikator", "Klassifikator_ru", "Klassifikator_en", "Klassifikator_uzc")
TIDY_COLUMNS = ("product", "region", "period_start", "period_end", "variable", "value", "unit", "source_file",
                "source_locator", "published_at")
INDEX_VARIABLES = {
    "ppi_mom": "ppi_industry_mom_percent",       # индекс цен производителей, к предыдущему месяцу
    "import_price_mom": "import_price_mom_percent",
}


def read_index_file(raw: bytes, *, kind: str, region: str, source_file: str, unit: str = "процент к предыдущему месяцу") -> dict:
    """Файл набора-индекса (месячный, JSON выгрузки siat) -> строки плоского формата (mc_data/TIDY.md).

    kind — ключ INDEX_VARIABLES; region задаётся оператором (в файле территории нет); unit — единица, как в
    источнике, задаётся явно. Переменная — индекс к предыдущему месяцу, не уровень цены: в переменную цены его
    класть нельзя. Ошибка входа — {"status": "refused", "refusal_reason": ...}, не исключение.
    Значение 0 — «нет наблюдения» (правило набора 1329): строкой не становится, перечисляется в missing.
    Отрицательное число, null, строка, повтор периода, неизвестный формат — отказ. Ничего не пересчитывается.
    Формат выгрузки индексов выведен из набора 1329 и страницы набора; настоящий файл не видели — первый
    прогон на нём должен подтвердить формат.
    """
    from decimal import Decimal

    from mc_data.adapters.base import decimal_text, is_number, json_pointer, load_json_strict, month_period
    from mc_data.common import DataError

    def refuse(reason: str) -> dict:
        return {"status": "refused", "refusal_reason": reason}

    if kind not in INDEX_VARIABLES:
        return refuse(f"неизвестный вид набора «{kind}»; допустимы: {', '.join(sorted(INDEX_VARIABLES))}")
    if not isinstance(region, str) or not region.strip():
        return refuse("регион должен быть задан оператором: в файле территории нет")
    variable = INDEX_VARIABLES[kind]
    try:
        doc = load_json_strict(raw, source_file)
    except DataError as exc:
        return refuse("; ".join(exc.messages))
    if not (isinstance(doc, list) and len(doc) == 1 and isinstance(doc[0], dict) and set(doc[0]) == {"metadata", "data"}):
        return refuse("ожидается массив из одного объекта с ключами metadata и data")
    meta, items = doc[0]["metadata"], doc[0]["data"]
    periodicity = None
    if isinstance(meta, list):
        for e in meta:
            if isinstance(e, dict) and e.get("name_en") == "Periodicity":
                periodicity = e.get("value_en")
    if periodicity != "monthly":
        return refuse(f"периодичность набора «{periodicity}»: адаптер читает только месячные наборы")
    if not isinstance(items, list) or not items:
        return refuse("data: ожидается непустой список строк набора")
    rows, missing, cyr, problems = [], [], [], []
    seen_products: dict[str, int] = {}
    for i, item in enumerate(items):
        where = json_pointer(0, "data", i)
        if not isinstance(item, dict) or not all(isinstance(item.get(f), str) and item[f] for f in _ITEM_FIELDS):
            problems.append(f"{where}: ожидается объект с непустыми текстовыми полями {', '.join(_ITEM_FIELDS)}")
            continue
        product = item["Klassifikator_ru"].strip()
        if product in seen_products:
            problems.append(f"{where}: название «{product}» повторяет строку {seen_products[product]}")
            continue
        seen_products[product] = i
        periods: dict[str, str] = {}
        for key, value in item.items():
            if key in _ITEM_FIELDS:
                continue
            m = _PERIOD_KEY.match(key)
            if not m or not 1 <= int(m.group(3)) <= 12:
                problems.append(f"{where}: ключ {key!r} не период вида ГГГГ-MММ")
                continue
            year, letter, month = m.groups()
            period = f"{year}-{month}"
            if letter == _CYR_EM:
                cyr.append({"where": json_pointer(0, "data", i, key), "normalized": f"{year}-M{month}"})
            if period in periods:
                problems.append(f"{where}: ключи {periods[period]!r} и {key!r} дают один период {period}")
                continue
            periods[period] = key
            loc = json_pointer(0, "data", i, key)
            if not is_number(value) or value < 0:
                problems.append(f"{loc}: значение {value!r} не неотрицательное число")
            elif value == Decimal(0):
                missing.append({"product": product, "period": period, "locator": loc, "reason": "ноль = нет наблюдения"})
            else:
                start, end = month_period(int(year), int(month))
                rows.append({"product": product, "region": region.strip(), "period_start": start, "period_end": end,
                             "variable": variable, "value": decimal_text(value), "unit": unit,
                             "source_file": source_file, "source_locator": loc, "published_at": ""})
    if problems:
        return refuse("; ".join(problems[:20]) + (f"; ... всего замечаний {len(problems)}" if len(problems) > 20 else ""))
    if not rows:
        return refuse("в файле нет ни одного ненулевого значения")
    return {"status": "ok", "rows": rows,
            "journal": {"variable": variable, "kind": kind, "cells": len(rows) + len(missing), "rows": len(rows),
                        "missing": missing, "cyrillic_letter_in_period_key": cyr,
                        "region_given_by_operator": region.strip()}}


def write_index_tidy(path: Path, result: dict) -> str:
    """Записывает строки результата read_index_file плоским файлом и проверяет его штатным читателем mc_data."""
    from mc_data.adapters.base import write_tidy
    if result.get("status") != "ok":
        raise ValueError("нечего записывать: чтение файла завершилось отказом")
    sha, _ = write_tidy(path, result["rows"])
    return sha


def write_cost_evidence(path: str = "evidence/mvp/data/cost_datasets.json") -> Path:
    out = ROOT / path
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(cost_datasets(), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
                   newline="\n")
    return out


if __name__ == "__main__":
    print(write_evidence())
    print(write_cost_evidence())
