"""Тесты индекса цен на синтетическом файле: ожидаемые значения выведены вручную, а не получены из кода.

ВНИМАНИЕ. Входы синтетические (mc_data/tests/synthetic_siat.py). Таблица цен и вывод ожидаемых значений
(EXPECTED_INDEX) записаны там же: отношения цен подобраны так, чтобы геометрическое среднее считалось в уме.
"""
from __future__ import annotations

import copy
import csv
import json
import re
from pathlib import Path

import pytest

from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate
from mc_data import convert, index
from mc_data.tests import synthetic_siat as syn


def run_index(tmp_path, paths, *extra, name="index"):
    out, table, report = tmp_path / f"{name}.json", tmp_path / f"{name}.csv", tmp_path / f"{name}.report.json"
    code = syn.cli(index.main, paths["observations"], "--declared", paths["declared"], "--products", paths["journal"],
                   "-o", out, "--csv", table, "--report", report, *extra)
    return code, out, table, report


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def values(doc) -> dict:
    """Значения индекса из передачи: корзина -> месяц -> значение (по идентификаторам расчётов)."""
    out: dict = {}
    for r in doc["records"]:
        if r["type"] == "calculation":
            m = re.fullmatch(r"calc_jevons_([a-z0-9_]+)_(\d{4})(\d{2})_b\d{6}_[0-9a-f]{8}", r["id"])
            out.setdefault(m.group(1), {})[f"{m.group(2)}-{m.group(3)}"] = r["output"]["value"]
    return out


@pytest.fixture
def paths(tmp_path):
    return syn.pipeline(tmp_path)


def test_index_values_match_hand_arithmetic(tmp_path, paths):
    code, out, _, report_path = run_index(tmp_path, paths)
    assert code == 0
    doc, report = load(out), load(report_path)
    got = values(doc)
    assert set(got) == set(syn.EXPECTED_INDEX)                     # у корзины empty расчётов нет
    for basket, by_month in syn.EXPECTED_INDEX.items():
        assert set(got[basket]) == set(by_month)
        for month, expected in by_month.items():
            assert got[basket][month] == pytest.approx(expected, rel=1e-12), (basket, month)
    assert got["core"]["2022-01"] == got["pair"]["2022-01"] == got["seasonal"]["2022-01"] == 100.0   # база ровно 100
    assert got["pair"]["2022-02"] == pytest.approx(141.4213562373095, rel=1e-12)                      # 100·√2
    assert {b["id"]: b["n_products"] for b in report["baskets"]} == syn.EXPECTED_N


def test_fixed_basket_drops_products_with_gaps_and_says_why(tmp_path, paths):
    code, _, _, report_path = run_index(tmp_path, paths)
    assert code == 0
    baskets = {b["id"]: b for b in load(report_path)["baskets"]}
    assert [p["code"] for p in baskets["core"]["products"]] == ["001", "0002", "003"]
    assert baskets["core"]["dropped"] == [{"code": "0004", "product": "Товар Г (10 штук)",
                                           "reason": "нет наблюдения в части месяцев окна",
                                           "missing_months": 1, "missing": ["2022-03"]}]
    assert [(d["code"], d["missing"]) for d in baskets["seasonal"]["dropped"]] == [("006", ["2022-02"])]
    assert baskets["empty"]["n_products"] == 0 and baskets["empty"]["calculations"] == 0
    assert [d["code"] for d in baskets["empty"]["dropped"]] == ["0004", "006"]
    # единицы у товаров корзины разные, индексу это не мешает: отношение цен считается внутри товара
    assert [p["unit"] for p in baskets["core"]["products"]] == ["сум/кг", "сум/кг", "сум/л"]


def test_other_window_gives_other_fixed_basket(tmp_path, paths):
    code, out, _, report_path = run_index(tmp_path, paths, "--window-start", "2021-11", "--base", "2022-M01")
    assert code == 0
    baskets = {b["id"]: b for b in load(report_path)["baskets"]}
    # Товар Б начинается с 2022-01 и из окна 2021-11…2022-04 выпадает; остаются А и В
    assert [p["code"] for p in baskets["core"]["products"]] == ["001", "003"]
    assert [(d["code"], d["missing"]) for d in baskets["core"]["dropped"]] == [
        ("0002", ["2021-11…2021-12"]), ("0004", ["2021-11…2021-12", "2022-03"])]
    got = values(load(out))["core"]
    # А: 25/100 = 1/4 и 64/100 = 0.64; В: 10/10 = 1.  (1/4·1)^(1/2) = 0.5;  (0.64·1)^(1/2) = 0.8;  (2·4)^(1/2) = 2√2
    assert got["2021-11"] == pytest.approx(50.0, rel=1e-12) and got["2021-12"] == pytest.approx(80.0, rel=1e-12)
    assert got["2022-01"] == 100.0 and got["2022-02"] == pytest.approx(200.0 * syn.SQRT2, rel=1e-12)
    # в паре Б выпал, остался один товар А: индекс равен отношению его цен — 25, 64 и 200 при базе 100
    assert baskets["pair"]["n_products"] == 1
    pair = values(load(out))["pair"]
    assert (pair["2021-11"], pair["2021-12"], pair["2022-02"]) == (25.0, 64.0, 200.0)
    # сезонная: у Д нет значения в 2021-12, у Е — в 2021-11, 2021-12 и 2022-02; выпали оба, расчётов нет
    assert baskets["seasonal"]["n_products"] == 0 and "seasonal" not in values(load(out))


def test_each_value_is_a_calculation_over_observations_and_handoff_is_self_contained(tmp_path, paths):
    code, out, table_path, report_path = run_index(tmp_path, paths)
    assert code == 0
    doc = load(out)
    assert [str(i) for i in validate(doc)] == []
    observations = {r["id"]: r for r in doc["records"] if r["type"] == "observation"}
    calculations = [r for r in doc["records"] if r["type"] == "calculation"]
    assert len(calculations) == 3 * 4                              # три непустые корзины, четыре месяца
    by_point = {(o["entity"]["product"], o["observed_period"]["start"][:7]): o["id"] for o in observations.values()}
    core_feb = next(c for c in calculations if c["id"].startswith("calc_jevons_core_202202_b202201_"))
    # входы — пары «месяц, база» по товарам в объявленном порядке кодов
    assert core_feb["inputs"] == [by_point[(p, m)] for p in ("Товар А", "Товар Б", "Товар В (1 литр)")
                                  for m in ("2022-02", "2022-01")]
    assert core_feb["function"] == {"name": "jevons_index", "version": "0.2.0"} and core_feb["params"] == {"base": 100}
    assert core_feb["as_of"] == syn.T_RETRIEVED
    # единица каждого расчёта несёт пометку, что это не ИПЦ: значение нельзя процитировать без неё
    assert core_feb["output"]["unit"] == "экспериментальный индекс, не официальный ИПЦ (2022-01 = 100)"
    assert {c["output"]["unit"] for c in calculations} == {core_feb["output"]["unit"]}
    assert core_feb["content_hash"] == content_hash(core_feb)
    # в передаче ровно те наблюдения, на которые ссылаются расчёты
    referenced = {i for c in calculations for i in c["inputs"]}
    assert referenced == set(observations) and len(observations) == 16     # А, Б, В, Д по четыре месяца
    without_one = {**doc, "records": [r for r in doc["records"] if r["id"] != core_feb["inputs"][0]]}
    assert "E_REF" in {i.code for i in validate(without_one)}
    # подмена заявленного значения ловится пересчётом валидатора
    forged = copy.deepcopy(doc)
    target = next(r for r in forged["records"] if r["id"] == core_feb["id"])
    target["output"]["value"] = 250.0
    target["content_hash"] = content_hash(target)
    assert {i.code for i in validate(forged)} == {"E_CALC_MISMATCH"}

    # таблица для интерфейса: строка на расчёт, значения те же
    with table_path.open(encoding="utf-8", newline="") as f:
        table = list(csv.DictReader(f))
    assert list(table[0]) == ["month", "basket", "value", "n_products", "base_month", "calculation_id", "label"]
    assert len(table) == len(calculations)
    by_id = {c["id"]: c for c in calculations}
    for row in table:
        assert float(row["value"]) == by_id[row["calculation_id"]]["output"]["value"]
        assert int(row["n_products"]) == syn.EXPECTED_N[row["basket"]] and row["base_month"] == "2022-01"
    report = load(report_path)
    assert report["counts"] == {"baskets": 4, "calculations": 12, "observations_referenced": 16}
    assert report["outputs"]["handoff"]["bytes"] == out.stat().st_size and report["synthetic"] is True
    assert any("не официальный ИПЦ" in text for text in report["limitations"])
    assert "цены только в магазинах" in report["limitations"]             # охват каналов — по переменной набора
    assert report["unassigned_products"] == []


LABEL_3 = ("Экспериментальный невзвешенный индекс Джевонса по открытым средним ценам. Не является официальным "
           "индексом потребительских цен (ИПЦ) и не заменяет его: нет весов потребления, 3 товара в базовой корзине, "
           "средние по стране, номинальные цены.")


def test_index_label_is_one_text_everywhere(tmp_path, paths):
    """Подпись записана в коде один раз; в передачу, таблицу и отчёт попадает один и тот же текст."""
    assert index.index_label(3) == LABEL_3                   # число товаров — из базовой (первой) корзины: А, Б, В
    assert [index.index_label(n).split("потребления, ")[1].split(" в базовой")[0] for n in (1, 2, 4, 5, 11, 12, 21, 22, 25, 26)] == [
        "1 товар", "2 товара", "4 товара", "5 товаров", "11 товаров", "12 товаров", "21 товар", "22 товара",
        "25 товаров", "26 товаров"]
    code, out, table_path, report_path = run_index(tmp_path, paths)
    assert code == 0
    doc, report = load(out), load(report_path)
    assert doc["note"].startswith(LABEL_3 + " ") and report["label"] == LABEL_3
    with table_path.open(encoding="utf-8", newline="") as f:
        assert {row["label"] for row in csv.DictReader(f)} == {LABEL_3}
    # формулировка записана в исходном коде пакета ровно один раз
    root = Path(index.__file__).resolve().parent
    key = "Не является официальным индексом потребительских цен"
    holders = [p.relative_to(root).as_posix() for p in sorted(root.rglob("*.py"))
               if "tests" not in p.relative_to(root).parts and key in p.read_text(encoding="utf-8")]
    assert holders == ["index.py"]
    assert (root / "index.py").read_text(encoding="utf-8").count(key) == 1


def declared_with(paths, **changes) -> None:
    doc = copy.deepcopy(syn.DECLARED)
    doc.update(changes)
    paths["declared"].write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def test_code_absent_from_dataset_is_dropped_only_when_declared_so(tmp_path, paths, capsys):
    baskets = copy.deepcopy(syn.DECLARED["baskets"])
    baskets[0]["codes"].append("999")                       # такого товара в наборе нет
    declared_with(paths, baskets=baskets)
    assert run_index(tmp_path, paths, name="refused")[0] == 2
    assert "кода '999' нет в таблице товаров" in capsys.readouterr().err
    declared_with(paths, baskets=baskets, absent_code="drop", expected_products={"999": "Товар из другого набора"})
    code, out, _, report_path = run_index(tmp_path, paths, name="dropped")
    assert code == 0
    core = load(report_path)["baskets"][0]
    assert core["n_products"] == 3 and core["dropped"][-1] == {
        "code": "999", "product": "Товар из другого набора", "reason": "товара с таким кодом нет в наборе",
        "missing_months": 4, "missing": ["2022-01…2022-04"]}
    got = values(load(out))["core"]                          # значения те же: отсутствующий товар в расчёт не входит
    assert [got[m] for m in ("2022-01", "2022-02", "2022-03", "2022-04")] == pytest.approx([100.0, 200.0, 100.0, 300.0], rel=1e-12)


def test_expected_product_name_mismatch_stops_the_index(tmp_path, paths, capsys):
    declared_with(paths, expected_products={"001": "Товар А", "0002": "Совсем другой товар"})
    code, out, _, _ = run_index(tmp_path, paths)
    err = capsys.readouterr().err
    assert code == 2 and "D_INDEX" in err and "назван «Товар Б»" in err and "ожидалось «Совсем другой товар»" in err
    assert not out.exists()
    declared_with(paths, expected_products={"001": "Товар А", "0002": "Товар Б", "777": "Нет в наборе"})
    assert run_index(tmp_path, paths)[0] == 0                # имя кода, которого в наборе нет, ничему не противоречит


def test_products_outside_all_baskets_are_listed(tmp_path, paths):
    declared_with(paths, baskets=[b for b in syn.DECLARED["baskets"] if b["id"] in ("core", "pair")])
    code, _, _, report_path = run_index(tmp_path, paths)
    assert code == 0
    assert load(report_path)["unassigned_products"] == [{"code": "005", "product": "Товар Д"},
                                                         {"code": "006", "product": "Товар Е"}]


def test_rerun_is_byte_identical(tmp_path, paths):
    first = run_index(tmp_path, paths, name="first")
    second = run_index(tmp_path, paths, name="second")
    assert first[0] == second[0] == 0
    assert first[1].read_bytes() == second[1].read_bytes() and first[2].read_bytes() == second[2].read_bytes()


def edited_observations(tmp_path, paths, change) -> dict:
    """Передача наблюдений с правкой, сделанной в обход адаптера; хеши записей пересчитаны."""
    doc = load(paths["observations"])
    change(doc["records"])
    for r in doc["records"]:
        r["content_hash"] = content_hash(r)
    edited = tmp_path / "edited.observations.json"
    edited.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return {**paths, "observations": edited}


def record(records, product, month):
    return next(r for r in records if r["entity"]["product"] == product and r["observed_period"]["start"].startswith(month))


def _zero_price(records):
    record(records, "Товар А", "2022-02")["value"] = 0


def _unit_change(records):
    record(records, "Товар Б", "2022-03")["unit"] = "сум/л"


def _two_live(records):
    twin = copy.deepcopy(record(records, "Товар А", "2022-02"))
    twin["id"] = twin["id"][:-3] + "_r9"
    twin["value"] = 201.0
    records.append(twin)


def _not_a_month(records):
    record(records, "Товар А", "2022-02")["observed_period"]["end"] = "2022-02-27"


def _mixed_synthetic(records):
    record(records, "Товар А", "2022-02").update(synthetic=False, method="published_statistic")


REFUSED = [
    ("ноль как цена", _zero_price, "не больше нуля"),
    ("смена единицы внутри окна", _unit_change, "меняется единица"),
    ("два действующих наблюдения на точку", _two_live, "два действующих наблюдения"),
    ("период не календарный месяц", _not_a_month, "не является календарным месяцем"),
    ("синтетика вперемешку с несинтетикой", _mixed_synthetic, "и синтетические, и несинтетические"),
]


@pytest.mark.parametrize("what,change,fragment", REFUSED, ids=[r[0] for r in REFUSED])
def test_planted_errors_in_observations_stop_the_index(tmp_path, paths, capsys, what, change, fragment):
    code, out, table, report = run_index(tmp_path, edited_observations(tmp_path, paths, change))
    err = capsys.readouterr().err
    assert code == 2 and "D_INDEX" in err and fragment in err, err
    assert not out.exists() and not table.exists() and not report.exists()


def test_superseded_observation_is_not_used(tmp_path, paths):
    def revise(records):
        old = record(records, "Товар А", "2022-02")
        new = copy.deepcopy(old)
        new.update(id=old["id"][:-3] + "_r1", value=800.0, revision=1, supersedes=old["id"])
        records.append(new)
    code, out, _, _ = run_index(tmp_path, edited_observations(tmp_path, paths, revise))
    assert code == 0
    # А: 800/100 = 8 вместо 2.  core: (8·1·4)^(1/3) = 32^(1/3);  pair: (8·1)^(1/2) = 2√2
    doc = load(out)
    got = values(doc)
    assert got["pair"]["2022-02"] == pytest.approx(200.0 * syn.SQRT2, rel=1e-12)
    assert got["core"]["2022-02"] == pytest.approx(100.0 * 32 ** (1 / 3), rel=1e-12)
    # передача осталась самодостаточной: замещённое наблюдение вошло в неё вместе с ревизией, но в расчёты не идёт
    assert validate(doc) == []
    revisions = [r for r in doc["records"] if r["type"] == "observation" and r["revision"] == 1]
    assert len(revisions) == 1
    old_id = revisions[0]["supersedes"]
    assert old_id in {r["id"] for r in doc["records"]}
    assert not any(old_id in c["inputs"] for c in doc["records"] if c["type"] == "calculation")


def test_declaration_and_parameter_errors(tmp_path, paths, capsys):
    declared = copy.deepcopy(syn.DECLARED)
    declared["baskets"][0]["codes"].append("999")
    paths["declared"].write_text(json.dumps(declared, ensure_ascii=False), encoding="utf-8")
    assert run_index(tmp_path, paths)[0] == 2
    assert "кода '999' нет в таблице товаров" in capsys.readouterr().err

    paths["declared"].write_text(json.dumps(syn.DECLARED, ensure_ascii=False), encoding="utf-8")
    for extra in (["--base", "2021-12"], ["--window-start", "2022-05"], ["--base", "2022-13"], ["--base", "январь"]):
        code, out, _, _ = run_index(tmp_path, paths, *extra, name="bad")
        assert code == 2 and not out.exists(), extra
    assert capsys.readouterr().err.count("D_USAGE") == 4

    bad = copy.deepcopy(syn.DECLARED)
    bad["baskets"][1]["id"] = "core"                    # повтор идентификатора корзины
    paths["declared"].write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    assert run_index(tmp_path, paths)[0] == 2
    bad = copy.deepcopy(syn.DECLARED)
    bad["index"]["function"] = "laspeyres"              # другая формула объявлением не задаётся
    paths["declared"].write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    assert run_index(tmp_path, paths)[0] == 2
    assert capsys.readouterr().err.count("D_INDEX") >= 2


def test_synthetic_index_is_not_written_into_handoffs(tmp_path, paths, capsys):
    target = tmp_path / "handoffs" / "w1"
    target.mkdir(parents=True)
    code = syn.cli(index.main, paths["observations"], "--declared", paths["declared"], "--products", paths["journal"],
                   "-o", target / "index.json")
    assert code == 2 and "D_SYNTHETIC" in capsys.readouterr().err and list(target.iterdir()) == []


def test_zero_placed_into_flat_file_past_the_adapter_never_reaches_the_index(tmp_path, paths, capsys):
    """Ноль, вписанный в плоский файл руками: конвертер его примет как число, индекс — откажет."""
    text = paths["tidy"].read_text(encoding="utf-8").replace(",200.0,сум/кг,", ",0,сум/кг,", 1)
    paths["tidy"].write_text(text, encoding="utf-8")
    observations = tmp_path / "with_zero.observations.json"
    assert syn.cli(convert.main, paths["tidy"], "--manifest", paths["manifest"], "--availability", "retrieved_at",
                   "--synthetic", "-o", observations) == 0
    code, out, _, _ = run_index(tmp_path, {**paths, "observations": observations})
    assert code == 2 and "не больше нуля" in capsys.readouterr().err and not out.exists()
