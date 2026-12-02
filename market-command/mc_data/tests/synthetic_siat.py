"""Синтетический файл в формате выгрузки siat.stat.uz для тестов адаптера, аудита и индекса.

ВНИМАНИЕ. Товары, цены и сведения о «должностном лице» выдуманы. Это проверка конвейера, а не данные
о ценах. В файл нарочно заложены те же ловушки, что найдены в реальном наборе 1329:
  - кириллическая буква «М» в ключах периодов 2021 года и латинская в остальных;
  - 0.0 вместо отсутствующего наблюдения (ряд начинается позже, сезонный разрыв, ряд обрывается);
  - единица набора «за кг», а у части товаров в названии «(1 литр)» и «(10 штук)»;
  - коды товаров разной ширины;
  - слово со смешением латиницы и кириллицы в метаданных.

Цены подобраны так, чтобы ожидаемые значения индекса выводились в уме (см. EXPECTED_INDEX).
"""
from __future__ import annotations

import json

CYR = "\u041c"     # кириллическая «М»
KEYS = [f"2021-{CYR}11", f"2021-{CYR}12", "2022-M01", "2022-M02", "2022-M03", "2022-M04"]
MONTHS = ["2021-11", "2021-12", "2022-01", "2022-02", "2022-03", "2022-04"]
REGION = "Синтетическая республика"
CONTACT_VALUES = ("Выдуманный Сотрудник Проверкович", "+000 00 000 00 00", "nobody@example.invalid")

# код, название (ru), подсказка единицы (uz, ru, en, uzc) или None, шесть значений по KEYS
GOODS = [
    ("001", "Товар А", None, [25.0, 64.0, 100.0, 200.0, 400.0, 300.0]),
    ("0002", "Товар Б", None, [0.0, 0.0, 50.0, 50.0, 12.5, 150.0]),                      # ряд начинается с 2022-01
    ("003", "Товар В", ("1 litr", "1 литр", "1 liter", "1 литр"), [10.0, 10.0, 10.0, 40.0, 10.0, 30.0]),
    ("0004", "Товар Г", ("10 dona", "10 штук", "10 pieces ", "10 дона"), [0.0, 0.0, 8.0, 8.0, 0.0, 8.0]),   # разрыв в 2022-03
    ("005", "Товар Д", None, [30.0, 0.0, 30.0, 60.0, 30.0, 30.0]),                       # сезонный разрыв в 2021-12
    ("006", "Товар Е", None, [0.0, 0.0, 5.0, 0.0, 5.0, 5.0]),                            # разрыв в 2022-02
]
CELLS = 36
ZEROS = 9            # 2 + 3 + 1 + 3 нулей у товаров Б, Г, Д, Е
ROWS = CELLS - ZEROS

DECLARED = {
    "dataset": "synthetic",
    "variable": "retail_price_stores",
    "region": REGION,
    "index": {"function": "jevons_index", "base_value": 100, "window_start": "2022-01", "window_end": "2022-04",
              "base_period": "2022-01"},
    "baskets": [
        {"id": "core", "title": "Синтетическая корзина", "seasonal": False, "codes": ["001", "0002", "003", "0004"]},
        {"id": "pair", "title": "Синтетическая пара", "seasonal": False, "codes": ["001", "0002"]},
        {"id": "seasonal", "title": "Синтетическая сезонная", "seasonal": True, "codes": ["005", "006"]},
        {"id": "empty", "title": "Корзина, из которой выпали все", "seasonal": False, "codes": ["0004", "006"]},
    ],
    "audit": {"jump_ratio": "1.25", "gross_jump_ratio": "3", "repeat_run": 3},
}

# Ожидаемые значения выведены вручную из GOODS, без кода индекса. Отношения цен к базе 2022-01:
#   А: 200/100 = 2, 400/100 = 4, 300/100 = 3;   Б: 50/50 = 1, 12.5/50 = 1/4, 150/50 = 3;
#   В: 40/10 = 4, 10/10 = 1, 30/10 = 3;         Д: 60/30 = 2, 30/30 = 1, 30/30 = 1.
# core = А, Б, В (Г выпал: нет значения в 2022-03):  (2·1·4)^(1/3) = 2;  (4·1/4·1)^(1/3) = 1;  (3·3·3)^(1/3) = 3.
# pair = А, Б:                                       (2·1)^(1/2) = √2;   (4·1/4)^(1/2) = 1;    (3·3)^(1/2) = 3.
# seasonal = Д (Е выпал: нет значения в 2022-02):    2;  1;  1.
SQRT2 = 1.4142135623730951
EXPECTED_INDEX = {
    "core": {"2022-01": 100.0, "2022-02": 200.0, "2022-03": 100.0, "2022-04": 300.0},
    "pair": {"2022-01": 100.0, "2022-02": 100.0 * SQRT2, "2022-03": 100.0, "2022-04": 300.0},
    "seasonal": {"2022-01": 100.0, "2022-02": 200.0, "2022-03": 100.0, "2022-04": 100.0},
}
EXPECTED_N = {"core": 3, "pair": 2, "seasonal": 1, "empty": 0}


def metadata(unit=("1 kg so\u2018mda", "В сумах за кг", "In soums for kilogram", "1 кг сўмда"), periodicity="monthly") -> list[dict]:
    def entry(name_en: str, values) -> dict:
        values = (values,) * 4 if isinstance(values, str) else values
        return {"name_uz": name_en, "name_ru": name_en, "name_en": name_en, "name_uzc": name_en,
                "value_uz": values[0], "value_ru": values[1], "value_en": values[2], "value_uzc": values[3]}
    return [
        entry("Date of first publication", "2022-08-10"),
        entry("Last modified date", "2026-11-16"),
        entry("Indicator identification number (code)", "0.00.00.0000"),
        entry("Indicator name", "Синтетический набор для проверки конвейера"),
        entry("Periodicity", periodicity),
        entry("Unit of measurement", unit),
        entry("Responsible officer name", CONTACT_VALUES[0]),
        entry("Phone number :", CONTACT_VALUES[1]),
        entry("Email", CONTACT_VALUES[2]),
        entry("Primary source of information", "\u041ebservation form (синтетика)"),    # первая буква кириллическая
        entry("Note", "Синтетика. Не данные о ценах."),
    ]


def item(code: str, name: str, hint, values, keys=KEYS) -> dict:
    hints = [f" ({h})" for h in hint] if hint else ["", "", "", ""]
    latin = name.replace("Товар", "Tovar")
    out = {"Code": code, "Klassifikator": latin + hints[0], "Klassifikator_ru": name + hints[1],
           "Klassifikator_en": latin.replace("Tovar", "Item") + hints[2], "Klassifikator_uzc": name + hints[3]}
    out.update(zip(keys, values))
    return out


def document() -> list:
    return [{"metadata": metadata(), "data": [item(*g) for g in GOODS]}]


def raw_bytes(doc=None) -> bytes:
    return json.dumps(document() if doc is None else doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


# ---------- сборка синтетического конвейера во временном каталоге ----------

T_RETRIEVED = "2022-06-01T09:00:00Z"


def cli(main, *args) -> int:
    from mc_data.common import run
    return run(main, [str(a) for a in args])


def write_raw(tmp_path, doc=None, raw: bytes | None = None, name: str = "snapshot"):
    """Каталог снимка с одним синтетическим исходным файлом. Возвращает путь к исходному файлу."""
    directory = tmp_path / name
    directory.mkdir()
    path = directory / "sdmx_data_synthetic.json"
    path.write_bytes(raw if raw is not None else raw_bytes(doc))
    return path


def adapt(tmp_path, raw_path, *extra):
    """Запуск адаптера. Возвращает код возврата, путь плоского файла и путь журнала."""
    from mc_data.adapters import siat_sdmx
    tidy, journal = tmp_path / f"{raw_path.parent.name}.tidy.csv", tmp_path / f"{raw_path.parent.name}.journal.json"
    code = cli(siat_sdmx.main, raw_path, "--region", REGION, "-o", tidy, "--journal", journal, *extra)
    return code, tidy, journal


def pipeline(tmp_path, doc=None, name: str = "snapshot") -> dict:
    """Синтетика целиком: снимок, адаптер, конвертер. Возвращает пути файлов."""
    from mc_data import convert, snapshot
    raw_path = write_raw(tmp_path, doc, name=name)
    terms = tmp_path / f"{name}_terms.txt"
    terms.write_text("Синтетика для проверки конвейера. Условий использования нет: источник выдуман.\n", encoding="utf-8")
    assert cli(snapshot.main, raw_path.parent, "--source-name", "synthetic_siat_check", "--url",
               "https://example.invalid/sdmx_data_synthetic.json", "--license-file", terms,
               "--retrieved-at", T_RETRIEVED, "--synthetic") == 0
    code, tidy, journal = adapt(tmp_path, raw_path)
    assert code == 0
    observations = tmp_path / f"{name}.observations.json"
    assert cli(convert.main, tidy, "--manifest", raw_path.parent / "manifest.json", "--availability", "retrieved_at",
               "--synthetic", "-o", observations) == 0
    declared = tmp_path / f"{name}.declared.json"
    declared.write_text(json.dumps(DECLARED, ensure_ascii=False), encoding="utf-8")
    return {"raw": raw_path, "manifest": raw_path.parent / "manifest.json", "tidy": tidy, "journal": journal,
            "observations": observations, "declared": declared}


# ---------- пары для входа скрининга и корень для сборки одной командой ----------

# Объявление пар того же вида, что mc_model/real_pairs.json (читаются только id, product, input).
PAIRS = {"pairs": [
    {"id": "a_from_b", "product": "Товар А", "input": "Товар Б"},
    {"id": "v_from_g", "product": "Товар В (1 литр)", "input": "Товар Г (10 штук)"},
    {"id": "a_from_absent", "product": "Товар А", "input": "Товара нет в наборе"},
]}
# Ожидаемые ряды выписаны вручную из GOODS на сетке MONTHS; None — наблюдения нет.
EXPECTED_SERIES = {
    "Товар А": [25.0, 64.0, 100.0, 200.0, 400.0, 300.0],
    "Товар Б": [None, None, 50.0, 50.0, 12.5, 150.0],
    "Товар В (1 литр)": [10.0, 10.0, 10.0, 40.0, 10.0, 30.0],
    "Товар Г (10 штук)": [None, None, 8.0, 8.0, None, 8.0],
    "Товара нет в наборе": [None] * 6,
}


def build_root(tmp_path, doc=None, *, dataset: str = "synth", name: str = "root") -> tuple:
    """Корень с раскладкой репозитория для сборки одной командой: снимок, объявление, условия, пары.

    Возвращает путь корня и параметры сборки (те же поля, что записывает mc_data.build_siat).
    """
    root = tmp_path / name
    snapshot_dir = f"data/raw/siat_{dataset}_20220601"
    (root / snapshot_dir).mkdir(parents=True)
    (root / snapshot_dir / f"sdmx_data_{dataset}.json").write_bytes(raw_bytes(doc))
    (root / "declared.json").write_text(json.dumps(DECLARED, ensure_ascii=False), encoding="utf-8")
    (root / "pairs.json").write_text(json.dumps(PAIRS, ensure_ascii=False), encoding="utf-8")
    (root / "terms.txt").write_text("Синтетика для проверки конвейера. Источник выдуман.\n", encoding="utf-8")
    params = {
        "dataset": dataset, "source_name": "synthetic_siat_check",
        "snapshot_dir": snapshot_dir, "raw_file": f"sdmx_data_{dataset}.json",
        "url": "https://example.invalid/sdmx_data_synthetic.json", "license_file": "terms.txt",
        "retrieved_at": T_RETRIEVED, "declared": "declared.json", "variable": DECLARED["variable"], "region": REGION,
        "pairs": "pairs.json", "viewed_before_declaration": True, "price_analysis": True,
        "synthetic": True, "handoff_dir": "synthetic_out",
    }
    return root, params
