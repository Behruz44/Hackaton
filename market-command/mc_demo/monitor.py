"""Данные экрана «Мониторинг»: таблица индекса по корзинам и плоский файл цен W1.

Каталог данных содержит три файла:
    index.csv    период (ГГГГ-ММ), корзина, значение индекса, число товаров
    prices.csv   плоский файл цен по mc_data/TIDY.md
    source.json  происхождение: {"kind": "synthetic"} или {"kind": "statcom", "snapshot": "<имя снимка>"}

Имена столбцов таблицы индекса читаются терпимо: соответствие имён собрано в одном месте — INDEX_ALIASES.
Чтобы принять другой заголовок, достаточно дописать его вариант туда.

    python -m mc_demo.monitor --make-sample demo/sample     # пересоздать синтетический образец
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "demo" / "sample"

# Единственное место, где имена столбцов таблицы индекса сопоставляются со смыслом.
INDEX_ALIASES = {
    "period": ("period", "период", "month", "месяц", "date", "дата", "davr", "oy"),
    "basket": ("basket", "корзина", "group", "группа", "category", "категория", "savat", "guruh"),
    "value": ("index", "value", "indexvalue", "значение", "индекс", "значениеиндекса", "indeks", "qiymat"),
    "items": ("items", "nitems", "nproducts", "count", "n", "числотоваров", "товаров", "tovarlarsoni"),
    "calc": ("calculationid", "calcid", "calculation", "расчёт", "идентификаторрасчёта"),   # запись расчёта индекса
    "base": ("basemonth", "baseperiod", "base", "база", "базовыймесяц"),
}
TIDY_COLUMNS = ("product", "region", "period_start", "period_end", "variable", "value", "unit",
                "source_file", "source_locator", "published_at")
PERIOD = re.compile(r"(\d{4})-(\d{2})")
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


class MonitorError(Exception):
    """Файл данных не читается; сообщение называет файл, строку и столбец."""


@dataclass(frozen=True)
class Cell:
    """Число из файла вместе с местом, откуда оно взято."""
    value: float | int
    raw: str
    file: str      # ключ файла: index или prices
    line: int      # номер строки файла, заголовок — первая
    column: str    # имя столбца, как в заголовке файла
    position: int  # номер столбца с единицы: в идентификатор источника идёт он, имя может содержать любые знаки

    @property
    def tag(self) -> str:
        return f"csv:{self.file}:{self.line}:{self.position}"


def _norm(name: str) -> str:
    return re.sub(r"[\s_\-.]+", "", name.strip().lower().lstrip("﻿"))


def _number(text: str, where: str) -> float | int:
    t = text.strip().replace(" ", "").replace(" ", "")
    if "," in t and "." not in t:
        t = t.replace(",", ".")
    if not NUMBER.fullmatch(t):
        raise MonitorError(f"{where}: не число: {text!r}")
    return float(t) if "." in t else int(t)


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise MonitorError(f"{path.name}: не читается как JSON") from exc


def _read(path: Path) -> tuple[list[str], list[tuple[int, list[str]]]]:
    text = path.read_text(encoding="utf-8-sig")
    first = text.splitlines()[0] if text.strip() else ""
    delimiter = ";" if first.count(";") > first.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = [(reader.line_num, row) for row in reader if any(c.strip() for c in row)]
    if len(rows) < 2:
        raise MonitorError(f"{path.name}: нужен заголовок и хотя бы одна строка данных")
    return [c.strip() for c in rows[0][1]], rows[1:]


def read_index(path: Path) -> list[dict]:
    header, rows = _read(path)
    where: dict[str, int] = {}
    for meaning, names in INDEX_ALIASES.items():
        hits = [i for i, h in enumerate(header) if _norm(h) in names]
        if len(hits) > 1:
            raise MonitorError(f"{path.name}: несколько столбцов подходят под «{meaning}»: {[header[i] for i in hits]}")
        if hits:
            where[meaning] = hits[0]
    missing = [m for m in ("period", "basket", "value") if m not in where]
    if missing:
        raise MonitorError(f"{path.name}: в заголовке {header} не найдены столбцы {missing}; "
                           "допустимые имена — mc_demo.monitor.INDEX_ALIASES")
    out = []
    for line, row in rows:
        if len(row) != len(header):
            raise MonitorError(f"{path.name}:{line}: полей {len(row)}, в заголовке {len(header)}")
        period = row[where["period"]].strip()[:7]
        if not PERIOD.fullmatch(period):
            raise MonitorError(f"{path.name}:{line}: период не в виде ГГГГ-ММ: {row[where['period']]!r}")
        basket = row[where["basket"]].strip()
        if not basket:
            raise MonitorError(f"{path.name}:{line}: пустое имя корзины")

        def cell(meaning):
            i = where[meaning]
            return Cell(_number(row[i], f"{path.name}:{line}:{header[i]}"), row[i].strip(), "index", line, header[i],
                        i + 1)

        items = cell("items") if "items" in where and row[where["items"]].strip() else None
        out.append({"period": period, "basket": basket, "value": cell("value"), "items": items,
                    "calc": row[where["calc"]].strip() if "calc" in where else None,
                    "base": row[where["base"]].strip()[:7] if "base" in where else None})
    keys = [(r["period"], r["basket"]) for r in out]
    if len(set(keys)) != len(keys):
        raise MonitorError(f"{path.name}: две строки на один период и корзину")
    return out


def read_prices(path: Path) -> list[dict]:
    header, rows = _read(path)
    if tuple(header) != TIDY_COLUMNS:
        raise MonitorError(f"{path.name}: заголовок не совпадает с mc_data/TIDY.md: {header}")
    out = []
    for line, row in rows:
        if len(row) != len(header):
            raise MonitorError(f"{path.name}:{line}: полей {len(row)}, в заголовке {len(header)}")
        r = dict(zip(header, (c.strip() for c in row)))
        if not PERIOD.match(r["period_start"]):
            raise MonitorError(f"{path.name}:{line}: period_start не дата: {r['period_start']!r}")
        out.append({"product": r["product"], "region": r["region"], "period": r["period_start"][:7],
                    "variable": r["variable"], "unit": r["unit"],
                    "value": Cell(_number(r["value"], f"{path.name}:{line}:value"), r["value"], "prices", line, "value",
                                  header.index("value") + 1)})
    keys = [(r["product"], r["region"], r["variable"], r["period"]) for r in out]
    if len(set(keys)) != len(keys):
        raise MonitorError(f"{path.name}: две строки на одну точку ряда и месяц")
    return out


REAL_DIR = ROOT / "demo" / "real"
# Передача потока — не пакет: у неё нет кейса и журнала. Для показа записей им нужна пустая оболочка.
EMPTY_CASE = {"id": "w1_index", "title": "", "questions": [], "market_object": {"product": "", "regions": [], "unit": ""},
              "period": {"start": "", "end": ""}, "declared_families": [], "budget": None, "created_at": "",
              "synthetic": False}


class Monitor:
    """Прочитанные данные мониторинга и сведения об их происхождении.

    В каталоге лежит source.json. Без поля files данные — index.csv и prices.csv рядом с ним (синтетический образец).
    С полем files пути даны от корня репозитория: index, prices, а также declared (названия корзин), audit
    (аудит данных) и index_handoff (передача W1 с записями расчёта индекса и его входов).
    """

    def __init__(self, folder: Path = SAMPLE_DIR, root: Path = ROOT):
        self.folder = folder
        declared = folder / "source.json"
        self.source = json.loads(declared.read_text(encoding="utf-8")) if declared.is_file() else {}
        if not isinstance(self.source, dict):
            raise MonitorError("source.json: ожидался объект")
        listed = self.source.get("files") if isinstance(self.source.get("files"), dict) else None
        paths = {k: root / str(v) for k, v in listed.items()} if listed else \
            {"index": folder / "index.csv", "prices": folder / "prices.csv"}
        self.files: dict[str, dict] = {}
        for key in ("index", "prices", "declared", "audit", "index_handoff"):
            path = paths.get(key)
            if path is None:
                continue
            if not path.is_file():
                raise MonitorError(f"нет файла {path.name} ({key}) из описания данных мониторинга")
            name = str(listed[key]) if listed else path.name
            self.files[key] = {"name": name, "path": path, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for key in ("index", "prices"):
            if key not in self.files:
                raise MonitorError(f"в описании данных мониторинга не назван файл {key}")
        self.kind = self.source.get("kind") if self.source.get("kind") in ("synthetic", "statcom") else "undeclared"
        self.snapshot = str(self.source.get("snapshot") or "")
        self.index = read_index(self.files["index"]["path"])
        self.prices = read_prices(self.files["prices"]["path"])
        self.products = sorted({r["product"] for r in self.prices})
        self.titles: dict[str, str] = {}
        order: list[str] = []
        self.declared: dict = {}
        if "declared" in self.files:
            doc = _json(self.files["declared"]["path"])
            self.declared = doc if isinstance(doc, dict) else {}
            for b in doc.get("baskets", []) if isinstance(doc, dict) else []:
                if isinstance(b, dict) and isinstance(b.get("id"), str) and isinstance(b.get("title"), str):
                    self.titles[b["id"]] = b["title"]
                    order.append(b["id"])
        present = {r["basket"] for r in self.index}
        self.baskets = [b for b in order if b in present] + sorted(present - set(order))
        self.audit = _json(self.files["audit"]["path"]) if "audit" in self.files else None
        self.handoff: dict | None = None      # оболочка с записями расчёта индекса: для блоков «откуда»
        self.records: dict[str, dict] = {}
        if "index_handoff" in self.files:
            doc = _json(self.files["index_handoff"]["path"])
            records = doc.get("records") if isinstance(doc, dict) else None
            if not isinstance(records, list):
                raise MonitorError("передача с расчётом индекса: нет списка records")
            self.handoff = {"schema_version": doc.get("schema_version"), "case": EMPTY_CASE, "records": records,
                            "journal": []}
            self.records = {r["id"]: r for r in records}
            for r in self.index:
                c = self.records.get(r["calc"] or "")
                if c is None or c.get("type") != "calculation":
                    raise MonitorError(f"индекс: расчёта {r['calc']!r} нет в передаче с расчётом индекса")
                if c["output"]["value"] != r["value"].value:
                    raise MonitorError(f"индекс: значение строки {r['value'].line} не равно значению расчёта {r['calc']}")

    def title(self, basket: str) -> str:
        """Название корзины из объявления; без объявления — её имя из файла."""
        return self.titles.get(basket, basket)

    def cell_text(self, tag: str) -> str | None:
        """Текст ячейки по идентификатору источника csv:<файл>:<строка>:<номер столбца> — читается из файла заново."""
        parts = tag.split(":")
        if len(parts) != 4 or parts[0] != "csv" or parts[1] not in self.files or not (parts[2] + parts[3]).isdigit():
            return None
        header, rows = _read(self.files[parts[1]]["path"])
        row = next((row for line, row in rows if line == int(parts[2])), None)
        i = int(parts[3])
        return None if row is None or not 1 <= i <= len(row) else row[i - 1].strip()


# ---------- синтетический образец ----------

def make_sample(folder: Path) -> None:
    """Маленький вымышленный набор: значения заданы формулой, случайности нет."""
    months = [f"2026-{m:02d}" for m in range(1, 11)]
    ends = ["31", "28", "31", "30", "31", "30", "31", "31", "30", "31"]
    baskets = {"Плодоовощная": (0.9, 14), "Мясомолочная": (0.5, 11), "Бакалея": (0.3, 17)}
    index = ["period,basket,index,n_items"]
    for name, (slope, items) in baskets.items():
        for i, month in enumerate(months):
            value = 100 + slope * i + (1.5 if (name == "Плодоовощная" and i in (6, 7)) else 0) - (0.4 if i == 3 else 0)
            index.append(f"{month},{name},{value:.1f},{items}")
    products = {"Картофель": (4200, 55), "Лук": (3600, -20), "Говядина": (92000, 650), "Рис": (15500, 90)}
    regions = {"Регион А": 1.00, "Регион Б": 0.94}
    prices = [",".join(TIDY_COLUMNS)]
    n = 1
    for product, (base, step) in products.items():
        for region, factor in regions.items():
            for i, (month, end) in enumerate(zip(months, ends)):
                n += 1
                value = round((base + step * i + (300 if (product == "Картофель" and i >= 6) else 0)) * factor)
                prices.append(f"{product},{region},{month}-01,{month}-{end},retail_price,{value},UZS/кг,"
                              f"synthetic/prices.csv,row {n},")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.csv").write_text("\n".join(index) + "\n", encoding="utf-8")
    (folder / "prices.csv").write_text("\n".join(prices) + "\n", encoding="utf-8")
    (folder / "source.json").write_text(json.dumps({
        "kind": "synthetic",
        "note": "Вымышленные значения для проверки экрана. Это не данные Статкомитета и не оценка реальных цен.",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] != "--make-sample":
        print(__doc__)
        return 2
    make_sample(Path(argv[1]))
    m = Monitor(Path(argv[1]))
    print(f"OK {argv[1]}: строк индекса {len(m.index)}, строк цен {len(m.prices)}, происхождение {m.kind}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
