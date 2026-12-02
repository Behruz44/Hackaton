"""Проверка выходов по реальному набору 1329 (siat.stat.uz) независимым пересчётом из сырого файла.

Здесь нет вызовов адаптера, конвертера и модуля индекса для получения ожидаемых значений: ожидаемое
выводится прямо из сырого JSON своей арифметикой (десятичные числа, логарифм и экспонента высокой
точности) либо записано числами, выписанными из сырого файла вручную. Сверяются файлы, лежащие
в репозитории: handoffs/w1, evidence/w1, data/tidy.

Если сырого файла в рабочем дереве нет, тесты пропускаются с объяснением: без него сверять не с чем.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from decimal import Decimal, getcontext
from pathlib import Path

import pytest

from mc_data import build_siat, index, index_recalc
from mc_data.siat_datasets import DATASETS

ROOT = Path(__file__).resolve().parent.parent.parent
SNAPSHOT = DATASETS["1329"]["default_snapshot"]
RAW = ROOT / SNAPSHOT["snapshot_dir"] / "sdmx_data_1329.json"
LICENSE_FILE = SNAPSHOT["license_file"]
# Выходы сборки набора 1329: имя -> путь относительно корня (как их раскладывает mc_data.build_siat).
OUTPUTS = {
    "manifest": "data/raw/siat_1329_20261125/manifest.json",
    "tidy": "data/tidy/siat_1329_20261125.csv",
    "journal": "evidence/w1/adapter_journal_1329.json",
    "observations": "handoffs/w1/siat_1329_observations.json",
    "audit_json": "evidence/w1/data_audit_1329.json",
    "audit_md": "evidence/w1/data_audit_1329.md",
    "index": "handoffs/w1/siat_1329_index.json",
    "index_csv": "evidence/w1/index_1329.csv",
    "index_report": "evidence/w1/index_1329_report.json",
    "screen_input": "handoffs/w1/screen_input_1329.json",
    "screen_input_report": "evidence/w1/screen_input_1329_report.json",
    "build_manifest": "evidence/w1/build_siat_1329.json",
}
# Подпись индекса набора 1329, записанная здесь отдельно от кода: в базовую корзину вошло 25 товаров из 26 объявленных.
LABEL_1329 = ("Экспериментальный невзвешенный индекс Джевонса по открытым средним ценам. Не является официальным "
              "индексом потребительских цен (ИПЦ) и не заменяет его: нет весов потребления, 25 товаров в базовой "
              "корзине, средние по стране, номинальные цены.")
pytestmark = pytest.mark.skipif(not RAW.exists(), reason="сырого файла набора 1329 нет в рабочем дереве: сверять не с чем")

RAW_SHA256 = "870ecff6c7efc86d8687b37c651cbb4a41fb6b3d11fb2ad40eececf7111e251e"
RETRIEVED_AT = "2026-11-25T18:20:00Z"
NAME_KEYS = ("Code", "Klassifikator", "Klassifikator_ru", "Klassifikator_en", "Klassifikator_uzc")
WINDOW = [f"{y}-{m:02d}" for y in range(2022, 2027) for m in range(1, 13) if (y, m) <= (2026, 10)]
getcontext().prec = 50


def load(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def raw_items() -> list[dict]:
    return json.loads(RAW.read_bytes().decode("utf-8"), parse_float=Decimal)[0]["data"]


@pytest.fixture(scope="module")
def cells(raw_items) -> dict:
    """(код, месяц ГГГГ-ММ) -> (значение, номер товара в файле, ключ как в файле). Буква в ключе — любая из двух «М»."""
    out = {}
    for i, it in enumerate(raw_items):
        for key, value in it.items():
            if key in NAME_KEYS:
                continue
            m = re.fullmatch("([0-9]{4})-[MМ]([0-9]{2})", key)
            assert m, key
            assert (it["Code"], f"{m.group(1)}-{m.group(2)}") not in out
            out[(it["Code"], f"{m.group(1)}-{m.group(2)}")] = (value, i, key)
    return out


def test_raw_file_is_the_described_one(raw_items, cells):
    data = RAW.read_bytes()
    assert (len(data), hashlib.sha256(data).hexdigest()) == (68803, RAW_SHA256)
    assert len(raw_items) == 42 and len(cells) == 42 * 70 == 2940
    assert sum(1 for v, _, _ in cells.values() if v == 0) == 143
    assert sum(1 for _, _, key in cells.values() if "М" in key) == 12 * 42       # кириллическая буква только в 2021 году
    assert {key[:4] for _, _, key in cells.values() if "М" in key} == {"2021"}
    manifest = load(OUTPUTS["manifest"])
    assert manifest["files"] == [{"path": "sdmx_data_1329.json", "bytes": 68803, "sha256": "sha256:" + RAW_SHA256}]
    assert manifest["retrieved_at"] == RETRIEVED_AT and manifest["synthetic"] is False
    assert manifest["license"]["text"] == (ROOT / LICENSE_FILE).read_text(encoding="utf-8")


def test_every_nonzero_cell_is_one_observation_and_zeros_are_none(raw_items, cells):
    doc = load(OUTPUTS["observations"])
    records = doc["records"]
    nonzero = {k: v for k, v in cells.items() if v[0] != 0}
    assert len(records) == len(nonzero) == 2797                      # число наблюдений = число ненулевых ячеек источника
    by_locator = {r["raw_ref"]["locator"]: r for r in records}
    assert len(by_locator) == len(records)
    for (code, month), (value, i, key) in nonzero.items():
        rec = by_locator[f"sdmx_data_1329.json#/0/data/{i}/{key}"]
        item = raw_items[i]
        year, mon = int(month[:4]), int(month[5:])
        last_day = [31, 29 if year % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mon - 1]
        assert rec["value"] == float(value) and rec["value"] > 0
        assert rec["entity"] == {"product": item["Klassifikator_ru"], "region": "Республика Узбекистан"}
        assert rec["observed_period"] == {"start": f"{month}-01", "end": f"{month}-{last_day:02d}"}
        hint = re.search(r"\((.*?)\)", item["Klassifikator_ru"])
        assert rec["unit"] == {None: "сум/кг", "1 литр": "сум/л", "10 штук": "сум/10 шт"}[hint.group(1) if hint else None]
        assert rec["variable"] == "retail_price_stores"
    # дата публикации не выдумана; значение считается доступным с момента получения снимка
    assert {(r["published_at"], r["availability_basis"], r["available_at"], r["retrieved_at"]) for r in records} == {
        (None, "retrieved_at", RETRIEVED_AT, RETRIEVED_AT)}
    assert {(r["synthetic"], r["method"], r["revision"], r["supersedes"]) for r in records} == {
        (False, "published_statistic", 0, None)}
    assert {r["raw_ref"]["sha256"] for r in records} == {"sha256:" + RAW_SHA256}
    assert {r["unit"] for r in records} == {"сум/кг", "сум/л", "сум/10 шт"}

    journal = load(OUTPUTS["journal"])
    zeros = sorted((code, month) for (code, month), v in cells.items() if v[0] == 0)
    assert sorted((m["code"], m["period"]) for m in journal["missing"]) == zeros
    assert journal["counts"]["cyrillic_period_key_places"] == 504 and journal["counts"]["rows"] == 2797


def independent_index(cells, codes: list[str], month: str, base: str = "2022-01") -> tuple[Decimal, list[str]]:
    """Индекс Джевонса своей арифметикой: фиксированная корзина — товары без нулей во всём окне."""
    fixed = [c for c in codes if all(cells[(c, m)][0] != 0 for m in WINDOW)]
    product = Decimal(1)
    for c in fixed:
        product *= cells[(c, month)][0] / cells[(c, base)][0]
    return Decimal(100) * (product.ln() / len(fixed)).exp(), fixed


def test_all_index_values_recomputed_from_raw_file(cells):
    declared = load("mc_data/declared/siat_1329.json")
    with (ROOT / OUTPUTS["index_csv"]).open(encoding="utf-8", newline="") as f:
        table = {(r["basket"], r["month"]): r for r in csv.DictReader(f)}
    doc = load(OUTPUTS["index"])
    calculations = {r["id"]: r for r in doc["records"] if r["type"] == "calculation"}
    observations = {r["id"]: r for r in doc["records"] if r["type"] == "observation"}
    assert len(table) == len(calculations) == 5 * 58 == 290
    assert all(i in observations for c in calculations.values() for i in c["inputs"])      # передача самодостаточна
    worst = Decimal(0)
    for basket in declared["baskets"]:
        for month in WINDOW:
            expected, fixed = independent_index(cells, basket["codes"], month)
            row = table[(basket["id"], month)]
            calc = calculations[row["calculation_id"]]
            assert int(row["n_products"]) == len(fixed) == len(calc["inputs"]) // 2
            assert float(row["value"]) == calc["output"]["value"] and calc["as_of"] == RETRIEVED_AT
            worst = max(worst, abs(Decimal(row["value"]) - expected) / expected)
    assert worst < Decimal("1e-12"), worst
    assert {b["id"]: len(independent_index(cells, b["codes"], "2022-01")[1]) for b in declared["baskets"]} == {
        "nonseasonal": 25, "grain_flour_bread": 7, "meat_milk_eggs": 5, "oils_sugar": 4, "vegetables_fruits": 14}
    assert all(table[(b["id"], "2022-01")]["value"] == "100.0" for b in declared["baskets"])     # база ровно 100


# Четыре точки, выписанные из сырого файла вручную: код -> (цена месяца, цена базы 2022-M01).
# Ожидаемое значение — 100 · (произведение отношений)^(1/n), посчитано отдельно десятичной арифметикой.
HAND_POINTS = [
    ("oils_sugar", "2026-10", {"035": ("21096.7", "17101.1"), "0036": ("22372.4", "19802.2"),
                               "037": ("94245.8", "51154.7"), "073": ("12786.4", "9151.4")}, "137.627970664104"),
    ("meat_milk_eggs", "2023-12", {"017": ("80549.9", "66281.0"), "0020": ("83583.9", "68429.5"), "022": ("33828.3", "26306.1"),
                                   "027": ("10267.0", "7214.0"), "034": ("16628.4", "11357.1")}, "131.803175099399"),
    ("grain_flour_bread", "2024-12", {"001": ("20696.8", "10245.9"), "003": ("3514.7", "3625.7"), "0004": ("3092.6", "3535.5"),
                                      "005": ("3481.1", "3736.5"), "011": ("10082.5", "6026.0"), "0012": ("6854.5", "4535.5"),
                                      "013": ("6185.1", "3348.8")}, "133.234686693828"),
    ("oils_sugar", "2022-12", {"035": ("19320.4", "17101.1"), "0036": ("21261.5", "19802.2"),
                               "037": ("58126.9", "51154.7"), "073": ("13069.4", "9151.4")}, "118.449454289364"),
]


@pytest.mark.parametrize("basket,month,inputs,expected", HAND_POINTS, ids=[f"{p[0]}-{p[1]}" for p in HAND_POINTS])
def test_hand_copied_points(cells, basket, month, inputs, expected):
    for code, (now, base) in inputs.items():                      # выписанные числа действительно стоят в сыром файле
        assert cells[(code, month)][0] == Decimal(now) and cells[(code, "2022-01")][0] == Decimal(base), code
    product = Decimal(1)
    for now, base in inputs.values():
        product *= Decimal(now) / Decimal(base)
    by_hand = Decimal(100) * (product.ln() / len(inputs)).exp()
    assert abs(by_hand - Decimal(expected)) < Decimal("1e-11")
    with (ROOT / OUTPUTS["index_csv"]).open(encoding="utf-8", newline="") as f:
        row = next(r for r in csv.DictReader(f) if (r["basket"], r["month"]) == (basket, month))
    assert int(row["n_products"]) == len(inputs)
    assert abs(Decimal(row["value"]) - by_hand) / by_hand < Decimal("1e-12")


def test_audit_counts_recounted_from_raw_file(raw_items):
    audit = load(OUTPUTS["audit_json"])
    k, gross_k = Decimal(audit["thresholds"]["jump_ratio"]), Decimal(audit["thresholds"]["gross_jump_ratio"])
    assert (k, gross_k, audit["thresholds"]["repeat_run"]) == (Decimal("1.25"), Decimal("3"), 3)   # как объявлено
    jumps = gross = across = spikes = 0
    per_code: dict[str, int] = {}
    for it in raw_items:
        values = [v for key, v in it.items() if key not in NAME_KEYS]
        directions = []
        for a, b in zip(values, values[1:]):
            d = None if a == 0 or b == 0 else "rise" if b > a * k else "fall" if b * k < a else ""
            directions.append(d)
            if d:
                jumps += 1
                per_code[it["Code"]] = per_code.get(it["Code"], 0) + 1
                gross += b > a * gross_k or b * gross_k < a
        spikes += sum(1 for x, y in zip(directions, directions[1:]) if x and y and x != y)
        present = [(i, v) for i, v in enumerate(values) if v != 0]
        across += sum(1 for (i, a), (j, b) in zip(present, present[1:]) if j != i + 1 and (b > a * k or b * k < a))
    c = audit["counts"]
    assert (c["jumps"], c["gross_jumps"], c["jump_pairs_across_gaps"], c["spike_and_return"]) == (jumps, gross, across, spikes)
    assert {e["code"]: e["jumps"] for e in audit["jumps"]["by_series"]} == per_code
    assert (c["series"], c["points"], c["grid_cells"], c["absent_cells"]) == (42, 2797, 2940, 143)
    # 9 рядов начинаются с 2022-01 (9 · 12 = 108); арбуз 5 и дыня 2 внутри ряда; крупа манная обрывается после 2024-06 (28)
    assert (c["absent_leading"], c["absent_internal"], c["absent_trailing"]) == (108, 7, 28)
    assert audit["journal_consistency"]["match"] is True and audit["grid"]["months_missing_in_every_series"] == []


def test_contact_details_of_the_official_are_not_copied_anywhere():
    metadata = json.loads(RAW.read_bytes().decode("utf-8"))[0]["metadata"]
    private = {e[f"value_{lang}"] for e in metadata if e["name_en"] in ("Responsible officer name", "Phone number :", "Email")
               for lang in ("uz", "ru", "en", "uzc")}
    assert len(private) >= 3
    files = {**OUTPUTS, "index_recalc": "evidence/w1/index_recalc.json", "license": "evidence/w1/license_1329.md"}
    for name, rel in files.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not [p for p in private if p in text], name


def test_declaration_is_the_one_recorded_before_the_first_run():
    recorded = load("evidence/w1/index_predeclared_1329.json")["files_sha256_before_first_run"]
    declared_path = ROOT / "mc_data" / "declared" / "siat_1329.json"
    assert "sha256:" + hashlib.sha256(declared_path.read_bytes()).hexdigest() == recorded["mc_data/declared/siat_1329.json"]
    index_md = (ROOT / "mc_data" / "INDEX.md").read_text(encoding="utf-8")
    declared = json.loads(declared_path.read_text(encoding="utf-8"))
    for basket in declared["baskets"]:
        row = next(line for line in index_md.splitlines() if line.startswith(f"| `{basket['id']}`"))
        assert row.split("|")[2].replace(" ", "").split(",") == basket["codes"], basket["id"]
    assert (declared["index"]["window_start"], declared["index"]["window_end"], declared["index"]["base_period"]) == (
        "2022-01", "2026-10", "2022-01")


def test_files_in_repository_equal_a_fresh_build_from_the_snapshot(capsys):
    assert build_siat.main(["--dataset", "1329", "--check"]) == 0, capsys.readouterr().out
    assert f"все {len(OUTPUTS)} файлов совпали с повторной сборкой" in capsys.readouterr().out
    manifest = load(OUTPUTS["build_manifest"])
    assert {name: entry["path"] for name, entry in manifest["outputs"].items()} == {
        name: rel for name, rel in OUTPUTS.items() if name != "build_manifest"}
    assert manifest["raw"] == {"file": "sdmx_data_1329.json", "bytes": 68803, "sha256": "sha256:" + RAW_SHA256,
                               "in_repository": False, "matches_known_snapshot": True}


def test_index_label_is_the_same_text_wherever_the_index_goes_out():
    """Подпись «не ИПЦ»: передача, каждый расчёт, таблица, отчёт, манифест сборки, описание индекса."""
    assert index.index_label(25) == LABEL_1329
    doc = load(OUTPUTS["index"])
    assert doc["note"].startswith(LABEL_1329 + " ")
    units = {r["output"]["unit"] for r in doc["records"] if r["type"] == "calculation"}
    assert units == {"экспериментальный индекс, не официальный ИПЦ (2022-01 = 100)"}
    with (ROOT / OUTPUTS["index_csv"]).open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 290 and {r["label"] for r in rows} == {LABEL_1329}
    assert load(OUTPUTS["index_report"])["label"] == LABEL_1329
    assert load(OUTPUTS["build_manifest"])["index_label"] == LABEL_1329
    assert LABEL_1329 in (ROOT / "mc_data" / "INDEX.md").read_text(encoding="utf-8")
    # число в подписи — из расчёта: в базовой корзине 25 товаров, объявлено 26
    base = load(OUTPUTS["index_report"])["baskets"][0]
    assert (base["id"], base["n_products"], base["declared"]) == ("nonseasonal", 25, 26)


def test_saved_recalculation_report_is_reproduced(tmp_path, capsys):
    out = tmp_path / "index_recalc.json"
    code = index_recalc.main(["--observations", str(ROOT / OUTPUTS["observations"]), "--index", str(ROOT / OUTPUTS["index"]),
                              "--declared", str(ROOT / "mc_data/declared/siat_1329.json"),
                              "--products", str(ROOT / OUTPUTS["journal"]), "-o", str(out)])
    assert code == 0, capsys.readouterr().out
    assert out.read_bytes() == (ROOT / "evidence/w1/index_recalc.json").read_bytes()
    r = json.loads(out.read_text(encoding="utf-8"))
    assert (r["values_expected"], r["values_in_handoff"], r["values_matched"], r["values_mismatched"]) == (290, 290, 290, 0)
    assert r["all_matched"] is True and float(r["max_rel_diff"]) < 1e-12
    assert r["inputs"]["index"]["sha256"] == "sha256:" + hashlib.sha256((ROOT / OUTPUTS["index"]).read_bytes()).hexdigest()


def test_screen_input_series_equal_the_raw_cells(raw_items, cells):
    """Вход скрининга сверяется с сырым файлом напрямую: по названию товара и месяцу, ноль в файле — null."""
    doc = load(OUTPUTS["screen_input"])
    assert set(doc) == {"schema", "synthetic", "source", "pairs"}
    assert (doc["schema"], doc["synthetic"]) == ("mc_screen.input/0.1", False)
    assert doc["source"] == {"name": "siat.stat.uz, набор 1329", "ref": SNAPSHOT["url"],
                             "sha256": "sha256:" + RAW_SHA256, "viewed_before_declaration": True}
    declared = load("mc_model/real_pairs.json")["pairs"]
    assert [(p["pair_id"], p["output_name"], p["input_name"]) for p in doc["pairs"]] == [
        (d["id"], d["product"], d["input"]) for d in declared]
    assert len(doc["pairs"]) == 7
    code_of = {it["Klassifikator_ru"]: it["Code"] for it in raw_items}
    months = [f"{y}-{m:02d}" for y in range(2021, 2027) for m in range(1, 13) if (y, m) <= (2026, 10)]
    for pair in doc["pairs"]:
        assert pair["months"] == months and len(months) == 70             # месяцы подряд, вся сетка набора
        for name, series in ((pair["output_name"], pair["output_price"]), (pair["input_name"], pair["input_price"])):
            expected = [None if cells[(code_of[name], m)][0] == 0 else float(cells[(code_of[name], m)][0]) for m in months]
            assert series == expected, (pair["pair_id"], name)
            assert all(v is None or v > 0 for v in series)
