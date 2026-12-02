"""F3 «Скрининг по выбору»: регрессия 7 реальных пар, произвольные окна, отказы, семья Холма, справка о качестве."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from mc_contracts.hashing import canonical, sha256_hex
from mc_mvp import catalog
from mc_mvp import screening_live as sl
from mc_mvp.provenance import ROOT, sha256_file
from mc_screen import screen
from mc_screen.model import holm

RECORDED = json.loads((ROOT / sl.RECORDED_W9).read_text(encoding="utf-8"))
RECORDED_BY_ID = {s["pair_id"]: s for s in RECORDED["signals"]}
W9_INPUT = json.loads((ROOT / "handoffs/w1/screen_input_1329.json").read_text(encoding="utf-8"))
CONFIG = json.loads((ROOT / sl.CONFIG).read_text(encoding="utf-8"))
DECLARED = sl._declared_pairs()
N_FLOUR1, N_BREAD, N_WHEAT = "Мука пшеничная первого сорта", "Хлеб пшеничный из муки 1-го сорта", "Пшеница"
# Каталог DATA (mc_mvp/catalog.py) есть: run() принимает его идентификаторы рядов, пары — из catalog.pairs().
CAT_IDS = {s["name_ru"]: s["id"] for s in catalog.list_series()}
CAT_PAIRS = {p["id"]: p for p in catalog.pairs()}
FLOUR1, BREAD, WHEAT, RICE = (CAT_IDS[n] for n in (N_FLOUR1, N_BREAD, N_WHEAT, "Рис"))


def _ids(pair_id: str) -> tuple[str, str]:
    return CAT_PAIRS[pair_id]["input_id"], CAT_PAIRS[pair_id]["output_id"]


def _sliced_w9_input(start: str, end: str, extra: list[dict] | None = None) -> dict:
    """Независимый путь данных: записанный вход W9 (а не CSV), окно — срезом по месяцам."""
    doc = copy.deepcopy(W9_INPUT)
    months = doc["pairs"][0]["months"]
    i, j = months.index(start), months.index(end) + 1
    doc["pairs"] += extra or []
    for p in doc["pairs"]:
        for key in ("months", "output_price", "input_price"):
            p[key] = p[key][i:j]
    return doc


# ------------------------------------------------------------------ регрессия W9

def test_declared_family_is_the_w9_family():
    assert [p["pair_id"] for p in DECLARED] == [s["pair_id"] for s in RECORDED["signals"]]
    assert RECORDED["family"]["size"] == len(DECLARED) == 7


def test_catalog_pairs_agree_with_declared_family():
    for p in DECLARED:
        c = CAT_PAIRS[p["pair_id"]]
        assert (c["input_name_ru"], c["output_name_ru"]) == (p["input_name"], p["output_name"])
        assert sl.series_id(p["input_name"]) == c["input_id"] and sl.series_id(p["output_name"]) == c["output_id"]
    assert sl.run(FLOUR1, BREAD, "2021-06", "2026-10")["provenance"]["params"]["series_ids_from"].startswith(
        "mc_mvp.catalog.list_series()")


def test_without_catalog_product_names_are_ids(monkeypatch):
    """Отдельный случай: каталога нет — идентификатор ряда равен названию товара в CSV."""
    monkeypatch.setattr(sl, "_catalog", lambda: None)
    res = sl.run(N_FLOUR1, N_BREAD, *sl.RECORDED_WINDOW)
    assert res["core"] == RECORDED_BY_ID["bread_flour1"] and res["status"] == "signal"
    assert res["provenance"]["params"]["core_output_content_hash"] == RECORDED["content_hash"]
    assert res["provenance"]["params"]["series_ids_from"].startswith(sl.TIDY)
    beef = next(p for p in DECLARED if p["pair_id"] == "beef_feed")
    assert sl.run(beef["input_name"], beef["output_name"], *sl.RECORDED_WINDOW)["refusal_reason"]["reasons"] == \
        RECORDED_BY_ID["beef_feed"]["details"]["reasons"]
    assert sl.run(FLOUR1, BREAD, *sl.RECORDED_WINDOW)["refusal_reason"]["code"] == "unknown_series"
    assert sl.run(N_WHEAT, "Рис", *sl.RECORDED_WINDOW)["refusal_reason"]["code"] == "pair_not_admissible"


def test_input_built_from_csv_equals_recorded_w9_input():
    snap = sl._snapshot()
    doc = sl._family_doc(DECLARED, snap["observations"], *sl.RECORDED_WINDOW)
    assert doc == W9_INPUT
    assert "sha256:" + sha256_hex(canonical(doc)) == RECORDED["input_sha256"]


@pytest.mark.parametrize("pair", DECLARED, ids=[p["pair_id"] for p in DECLARED])
def test_regression_seven_real_pairs(pair):
    res = sl.run(*_ids(pair["pair_id"]), *sl.RECORDED_WINDOW)
    rec = RECORDED_BY_ID[pair["pair_id"]]
    assert res["pair"]["pair_id"] == pair["pair_id"] and res["pair"]["declared"]
    assert res["core"] == rec                                    # статистики, p, Холм, статус, объяснение — целиком
    assert res["provenance"]["params"]["core_output_content_hash"] == RECORDED["content_hash"]
    assert res["holm"]["family_size"] == 7 and res["window"]["is_recorded_w9_window"]
    json.dumps(res, allow_nan=False)
    for key in ("p_value", "p_adjusted"):
        assert res[key] == rec[key]
    for key in ("cpt_up", "cpt_down", "asymmetry", "n_months_used", "n_input_up", "n_input_down"):
        assert res["statistics"][key] == rec[key]
    if rec["status"] == "insufficient_data":
        assert res["status"] == "refused"
        assert res["refusal_reason"]["code"] == "insufficient_data"
        assert res["refusal_reason"]["reasons"] == rec["details"]["reasons"]
        assert res["p_value"] is None and res["p_adjusted"] is None
    else:
        assert res["status"] == rec["status"]


def test_bread_flour_signal_is_not_called_proof():
    res = sl.run(FLOUR1, BREAD, *sl.RECORDED_WINDOW)
    assert res["status"] == "signal" and res["p_adjusted"] == 0.021
    assert res["notice"].startswith("Сигнал для исследования, не доказательство нарушения.")
    assert res["core"]["explanation"]["text"].startswith("Сигнал для исследования, не доказательство нарушения.")
    assert any("не доказательство нарушения" in x for x in res["limits"])


# ------------------------------------------------------------------ произвольные окна

@pytest.mark.parametrize("pair_id, start, end", [
    ("bread_flour1", "2021-06", "2026-10"),
    ("bread_flour1", "2021-01", "2025-12"),
    ("flour1_wheat", "2022-03", "2026-08"),
    ("flour_high_wheat", "2022-01", "2026-06"),
])
def test_arbitrary_window_equals_core_on_independently_sliced_input(pair_id, start, end):
    res = sl.run(*_ids(pair_id), start, end)
    expected = screen(_sliced_w9_input(start, end), CONFIG)
    position = [p["pair_id"] for p in DECLARED].index(pair_id)
    assert res["core"] == expected["signals"][position]
    assert res["holm"]["family_size"] == 7
    assert res["holm"]["members"] == [
        {"pair_id": p["pair_id"], "declared": True, "core_status": s["status"], "p_value": s["p_value"],
         "p_adjusted": s["p_adjusted"]} for p, s in zip(DECLARED, expected["signals"])]
    assert res["status"] in ("signal", "no_signal", "refused")
    assert res["window"]["n_months"] == len(_sliced_w9_input(start, end)["pairs"][position]["months"])
    assert res["calibration"]["conditions"]["window_months"] == res["window"]["n_months"]


def test_short_window_refused_with_reason():
    res = sl.run(FLOUR1, BREAD, "2024-01", "2026-10")
    assert res["status"] == "refused"
    why = res["refusal_reason"]
    assert why["code"] == "insufficient_data" and "too_few_rows" in why["reasons"]
    assert why["have"]["rows"] < why["need"]["rows"] == CONFIG["min_data"]["rows"]
    assert "Данных недостаточно" in why["detail"]
    assert res["p_value"] is None and res["provenance"]["mvp_version"].startswith("mvp-")


@pytest.mark.parametrize("args, code", [
    ((None, BREAD, "2021-01", "2026-10"), "bad_argument"),
    ((FLOUR1, 7, "2021-01", "2026-10"), "bad_argument"),
    ((FLOUR1, BREAD, "2021-13", "2026-10"), "bad_month"),
    ((FLOUR1, BREAD, "2021-1", "2026-10"), "bad_month"),
    ((FLOUR1, BREAD, "2021-01", "2026-10'; DROP"), "bad_month"),
    ((FLOUR1, BREAD, "2021-01\n", "2026-10"), "bad_month"),
    ((FLOUR1, BREAD, "٢٠٢١-01", "2026-10"), "bad_month"),                 # цифры не ASCII
    ((FLOUR1, BREAD, "2026-10", "2021-01"), "window_reversed"),
    ((FLOUR1, BREAD, "2020-01", "2026-10"), "window_outside_snapshot"),
    ((FLOUR1, BREAD, "2021-01", "2026-11"), "window_outside_snapshot"),
    (("нет такого ряда", BREAD, "2021-01", "2026-10"), "unknown_series"),
    ((BREAD, BREAD, "2021-01", "2026-10"), "same_series"),
    ((BREAD, FLOUR1, "2021-01", "2026-10"), "pair_not_admissible"),      # направление обратное
    ((WHEAT, RICE, "2021-01", "2026-10"), "pair_not_admissible"),
    ((N_FLOUR1, N_BREAD, "2021-01", "2026-10"), "unknown_series"),     # при каталоге название — не идентификатор
])
def test_user_errors_are_refusals_not_exceptions(args, code):
    res = sl.run(*args)
    assert res["status"] == "refused" and res["refusal_reason"]["code"] == code
    assert res["refusal_reason"]["text"] == sl.REASON_TEXT[code]
    assert res["p_value"] is None and res["core"] is None and res["provenance"] is not None
    json.dumps(res, allow_nan=False)                               # результат сериализуется


def test_long_request_is_echoed_truncated():
    res = sl.run("x" * 100_000, BREAD, "2021-01", "2026-10")
    assert res["refusal_reason"]["code"] == "unknown_series"
    assert len(res["request"]["input_id"]) == sl.REQUEST_ECHO_CHARS
    assert len(json.dumps(res, ensure_ascii=False)) < 20_000


def test_result_is_deterministic_and_cache_is_not_shared():
    a = sl.run(FLOUR1, BREAD, "2021-06", "2026-10")
    a["core"]["p_value"] = -1.0
    a["holm"]["members"].clear()
    b = sl.run(FLOUR1, BREAD, "2021-06", "2026-10")
    sl.clear_cache()
    c = sl.run(FLOUR1, BREAD, "2021-06", "2026-10")
    assert b == c and b["core"]["p_value"] != -1.0 and len(b["holm"]["members"]) == 7


def test_snapshot_mismatch_is_refused(monkeypatch):
    sl.clear_cache()
    monkeypatch.setattr(sl, "sha256_file", lambda path: "0" * 64)
    res = sl.run(FLOUR1, BREAD, *sl.RECORDED_WINDOW)
    assert res["status"] == "refused" and res["refusal_reason"]["code"] == "snapshot_mismatch"
    monkeypatch.undo()
    sl.clear_cache()


# ------------------------------------------------------------------ каталог и семья Холма

def _fake_catalog(names: dict[str, str], pairs: list[dict]):
    return SimpleNamespace(list_series=lambda: [{"id": k, "name_ru": v} for k, v in names.items()],
                           pairs=lambda: pairs)


NAMES = {"s_wheat": N_WHEAT, "s_bran": "Отруби", "s_flour1": N_FLOUR1, "s_bread": N_BREAD, "s_ghost": "Нет в снимке"}


def test_catalog_ids_map_to_declared_pair(monkeypatch):
    monkeypatch.setattr(sl, "_catalog", lambda: _fake_catalog(NAMES, []))
    res = sl.run("s_flour1", "s_bread", *sl.RECORDED_WINDOW)
    assert res["pair"]["pair_id"] == "bread_flour1" and res["pair"]["declared"]
    assert res["core"] == RECORDED_BY_ID["bread_flour1"]
    assert sl.run(N_FLOUR1, N_BREAD, *sl.RECORDED_WINDOW)["refusal_reason"]["code"] == "unknown_series"
    assert sl.run("s_ghost", "s_bread", *sl.RECORDED_WINDOW)["refusal_reason"]["code"] == "unknown_series"


def test_new_catalog_pair_joins_family_as_eighth(monkeypatch):
    new = {"id": "bran_wheat", "input_id": "s_wheat", "output_id": "s_bran"}
    monkeypatch.setattr(sl, "_catalog", lambda: _fake_catalog(NAMES, [new]))
    res = sl.run("s_wheat", "s_bran", *sl.RECORDED_WINDOW)
    assert res["pair"] == {"pair_id": "bran_wheat", "input_name": N_WHEAT, "output_name": "Отруби", "declared": False,
                           "source": "mc_mvp.catalog.pairs()", "input_id": "s_wheat", "output_id": "s_bran"}
    assert res["holm"]["family_size"] == 8
    assert [m["pair_id"] for m in res["holm"]["members"]] == [*RECORDED_BY_ID, "bran_wheat"]
    # p-значение пары не зависит от семьи (свой генератор по pair_id); от семьи зависит только поправка
    extra = {"pair_id": "bran_wheat", "output_name": "Отруби", "input_name": N_WHEAT}
    full = sl._family_doc([*DECLARED, {**extra, "declared": False}], sl._snapshot()["observations"],
                          *sl.RECORDED_WINDOW)
    alone = screen({**full, "pairs": full["pairs"][-1:]}, CONFIG)["signals"][0]
    assert res["p_value"] == alone["p_value"] and alone["p_adjusted"] == alone["p_value"]
    ps = [m["p_value"] for m in res["holm"]["members"]]
    assert res["p_adjusted"] == round(holm(ps, 8)[-1], 10)
    # объявленные пары в семье из восьми сохраняют свои p (их p_adjusted меняется — это ожидаемо)
    for m in res["holm"]["members"][:7]:
        assert m["p_value"] == RECORDED_BY_ID[m["pair_id"]]["p_value"]


def test_catalog_pair_id_conflict_and_catalog_error(monkeypatch):
    clash = {"id": "bread_flour1", "input_id": "s_wheat", "output_id": "s_bran"}
    monkeypatch.setattr(sl, "_catalog", lambda: _fake_catalog(NAMES, [clash]))
    assert sl.run("s_wheat", "s_bran", *sl.RECORDED_WINDOW)["refusal_reason"]["code"] == "pair_id_conflict"

    monkeypatch.setattr(sl, "_catalog", lambda: _fake_catalog(NAMES, [{"input_id": "s_wheat", "output_id": "s_bran"}]))
    assert sl.run("s_wheat", "s_bran", *sl.RECORDED_WINDOW)["refusal_reason"]["code"] == "catalog_error"

    def broken():
        raise RuntimeError("сбой")
    monkeypatch.setattr(sl, "_catalog", lambda: SimpleNamespace(list_series=broken, pairs=broken))
    res = sl.run("s_wheat", "s_bran", *sl.RECORDED_WINDOW)
    assert res["status"] == "refused" and res["refusal_reason"]["code"] == "catalog_error"


def test_broken_catalog_module_is_refused_not_silent_fallback(monkeypatch):
    import importlib
    import importlib.util
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if name == "mc_mvp.catalog" else None)

    def boom(name):
        raise SyntaxError("сломанный модуль")
    monkeypatch.setattr(importlib, "import_module", boom)
    res = sl.run(FLOUR1, BREAD, *sl.RECORDED_WINDOW)
    assert res["status"] == "refused" and res["refusal_reason"]["code"] == "catalog_error"


def test_family_definition_is_written_and_reported():
    res = sl.run(WHEAT, FLOUR1, *sl.RECORDED_WINDOW)
    assert res["holm"]["definition"] == sl.FAMILY_DEFINITION
    for words in ("SPEC, раздел 9", "mc_model/real_pairs.json", "восьмой", "SPEC 8.2"):
        assert words in sl.FAMILY_DEFINITION
    assert "семья" in sl.__doc__.lower() and "SPEC 13.1" in sl.__doc__


# ------------------------------------------------------------------ справка о качестве

def _cells(obj):
    if isinstance(obj, dict):
        if {"numerator", "denominator", "upper_95"} <= obj.keys():
            yield obj
        for v in obj.values():
            yield from _cells(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _cells(v)


def test_calibration_only_measured_counts_from_w2_file():
    res = sl.run(FLOUR1, BREAD, *sl.RECORDED_WINDOW)
    cal = res["calibration"]
    w2 = json.loads((ROOT / sl.W2_OPEN).read_text(encoding="utf-8"))
    assert cal["source"] == {"path": sl.W2_OPEN, "sha256": sha256_file(ROOT / sl.W2_OPEN)}
    assert cal["summary"]["path"] == sl.BENCHMARK
    assert cal["summary"]["section"] in (ROOT / sl.BENCHMARK).read_text(encoding="utf-8")
    measured = {(c["numerator"], c["denominator"], c["upper_95"]) for c in _cells(w2["method"])}
    cells = list(_cells(cal))
    assert len(cells) == 3 + 9 + 5                       # итоги, 9 нулевых миров, 5 альтернатив
    for c in cells:
        assert (c["numerator"], c["denominator"], c["upper_95"]) in measured
    fam = cal["false_signals"]["per_family_any"]
    assert (fam["numerator"], fam["denominator"]) == (18, 540)               # docs/benchmark.md, та же строка
    power = {p["world"]: (p["numerator"], p["denominator"]) for p in cal["power"]["by_effect"]}
    assert power["alt_mag_large"] == (131, 280) and power["alt_mag_small"] == (4, 280)
    assert cal["conditions"]["window_months"] == 70 and cal["conditions"]["window_in_measured_range"] is True
    assert sl.calibration(46)["conditions"]["window_in_measured_range"] is False             # окно короче миров W2
    text = json.dumps(cal, ensure_ascii=False)
    assert "value" not in {k for c in cells for k in c}                      # только счёт и граница из файла
    assert "%" not in text.replace("95%", "") and "точность" not in text.lower()   # только «95% граница»


def test_texts_have_no_forbidden_claims():
    texts = [*sl.MVP_LIMITS, *sl.NOTICE.values(), sl.FAMILY_DEFINITION, *sl.REASON_TEXT.values()]
    for t in texts:
        low = t.lower()
        for bad in ("ошибок нет", "точность", "полностью проверено", "нарушение установлено", "сговор установлен",
                    "доказывает нарушение"):
            assert bad not in low, (bad, t)


# ------------------------------------------------------------------ запись регрессии и времени

def test_recorded_regression_evidence_is_consistent():
    path = ROOT / "evidence/mvp/screening/regression.json"
    rep = json.loads(path.read_text(encoding="utf-8"))
    assert rep["all_match"] is True and rep["pairs_matching"] == rep["pairs_total"] == 7
    assert rep["recorded"]["sha256"] == sha256_file(ROOT / sl.RECORDED_W9)
    assert rep["family_definition"] == sl.FAMILY_DEFINITION
    assert rep["series_ids_from"].startswith("mc_mvp.catalog.list_series()")
    assert [(r["input_id"], r["output_id"]) for r in rep["pairs"]] == [_ids(p["pair_id"]) for p in DECLARED]
    assert rep["timing"]["cold_seconds"] and rep["timing"]["cold_median"] > 0


# ------------------------------------------------------------------ подсказка: мощность и длина окна

def test_power_by_length_reads_only_recorded_counts():
    table = sl.power_by_length()
    w2 = json.loads((ROOT / sl.W2_OPEN).read_text(encoding="utf-8"))["method"]
    w9 = {w["world"]: w for w in json.loads((ROOT / sl.W9_ALT).read_text(encoding="utf-8"))["worlds"]}
    assert table["sources"][sl.W2_OPEN] == sha256_file(ROOT / sl.W2_OPEN)
    for r in table["rows"]:
        if r["source"] == sl.W2_OPEN:
            c = w2[r["world"]]["detection_per_pair"]
            assert (r["numerator"], r["denominator"], r["upper_95"]) == (c["numerator"], c["denominator"], c["upper_95"])
            assert r["family_size"] == 7
        else:
            m = w9[r["world"]]
            assert (r["numerator"], r["denominator"]) == (m["main"]["runs_with_signal"], m["runs"])
            assert r["upper_95"] == m["main"]["runs_with_signal_cp_upper95"] and r["family_size"] == 1
        assert r["target_not_reached"] == (r["upper_95"] < 0.8)
    lengths = {r["world"]: r["months"][0] for r in table["rows"] if r["source"] == sl.W9_ALT}
    assert lengths["alt_short_series"] == 36 and lengths["alt_long_series"] == 120
    assert table["not_lowered_noise_all_below_target"] is True
    assert table["rows_not_excluded"] == ["alt_magnitude_quiet"]
    assert "315 из 500" in table["conclusion"] and "131 из 280" in table["conclusion"]
    assert "не измерена" in table["conclusion"]


def test_power_table_evidence_matches_function():
    path = ROOT / "evidence/mvp/screening/power_by_length.json"
    assert json.loads(path.read_text(encoding="utf-8")) == json.loads(json.dumps(sl.power_by_length()))
