"""T-SCREEN-2: run(..., tidy_path=) — синтетический TIDY через тот же код продукта даёт то же, что mc_screen на тех же рядах."""
from __future__ import annotations

import calendar
import csv
import inspect
import json
import os
from pathlib import Path

import pytest

from mc_contracts.hashing import canonical, sha256_hex
from mc_mvp import screening_live as sl
from mc_screen import screen
from mc_screen.synth import WORLDS, generate_pair
from mc_data.tidy import COLUMNS

CONFIG = json.loads((sl.ROOT / sl.CONFIG).read_text(encoding="utf-8"))
DECLARED = sl._declared_pairs()
N_FLOUR1, N_BREAD = "Мука пшеничная первого сорта", "Хлеб пшеничный из муки 1-го сорта"
SYN_IN, SYN_OUT = "Синтетический вход A", "Синтетический товар A"


def _series() -> dict[str, tuple[list[str], list[float | None]]]:
    """Ряды испытания: объявленная пара хлеб ← мука из мира с асимметрией, недекларированная — из симметричного
    мира с пропусками. Значения записываются в файл с 6 знаками; ожидание строится из тех же текстов."""
    alt = generate_pair(WORLDS["alt_magnitude"], 11, "x")
    null = generate_pair(WORLDS["null_missing"], 12, "y")
    return {N_FLOUR1: (alt["months"], alt["input_price"]), N_BREAD: (alt["months"], alt["output_price"]),
            SYN_IN: (null["months"], null["input_price"]), SYN_OUT: (null["months"], null["output_price"])}


def _text(v: float) -> str:
    return f"{v:.6f}"


def _write_tidy(path: Path, series: dict, variables=("retail_price_stores",)) -> Path:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS)
        for variable in variables:
            for product, (months, values) in series.items():
                for m, v in zip(months, values):
                    if v is None:
                        continue
                    last = calendar.monthrange(int(m[:4]), int(m[5:]))[1]
                    w.writerow([product, "Синтетический регион", f"{m}-01", f"{m}-{last:02d}", variable, _text(v),
                                "сум/кг", "synthetic_trial.json", f"/{product}/{m}", ""])
    return path


def _expected_doc(path: Path, series: dict, family: list[dict], start: str, end: str) -> dict:
    """Вход mc_screen, собранный без mc_data: сетка от первого до последнего месяца файла, пропуски — null."""
    all_months = sorted({m for months, values in series.values() for m, v in zip(months, values) if v is not None})
    y, mo = int(all_months[0][:4]), int(all_months[0][5:])
    grid = []
    while f"{y:04d}-{mo:02d}" <= all_months[-1]:
        grid.append(f"{y:04d}-{mo:02d}")
        y, mo = (y, mo + 1) if mo < 12 else (y + 1, 1)
    grid = [m for m in grid if start <= m <= end]

    def values(name):
        if name not in series:
            return [None] * len(grid)
        known = {m: float(_text(v)) for m, v in zip(*series[name]) if v is not None}
        return [known.get(m) for m in grid]

    sha = sl.sha256_file(path)
    return {"schema": "mc_screen.input/0.1", "synthetic": True,
            "source": {"name": sl.TIDY_SOURCE_PREFIX + path.name, "ref": path.name, "sha256": "sha256:" + sha,
                       "viewed_before_declaration": False},
            "pairs": [{"pair_id": p["pair_id"], "output_name": p["output_name"], "input_name": p["input_name"],
                       "months": grid, "output_price": values(p["output_name"]), "input_price": values(p["input_name"])}
                      for p in family]}


@pytest.fixture()
def tidy(tmp_path):
    series = _series()
    return _write_tidy(tmp_path / "trial.csv", series), series


EXTRA = {"pair_id": f"tidy:{SYN_IN}->{SYN_OUT}", "output_name": SYN_OUT, "input_name": SYN_IN}


def test_tidy_path_is_keyword_only_and_default_is_snapshot():
    param = inspect.signature(sl.run).parameters["tidy_path"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY and param.default is None


@pytest.mark.parametrize("start, end", [("2019-01", "2024-12"), ("2019-07", "2024-06")])
def test_declared_pair_from_tidy_equals_core_on_same_series(tidy, start, end):
    path, series = tidy
    res = sl.run(N_FLOUR1, N_BREAD, start, end, tidy_path=path)
    expected = screen(_expected_doc(path, series, DECLARED, start, end), CONFIG)
    assert res["core"] == expected["signals"][0]
    assert res["provenance"]["params"]["core_output_content_hash"] == expected["content_hash"]
    assert res["holm"]["family_size"] == 7 and res["pair"]["pair_id"] == "bread_flour1" and res["pair"]["declared"]
    assert res["status"] in ("signal", "no_signal") and res["core"]["status"] != "insufficient_data"
    # объявленные пары, рядов которых в файле нет, остаются в семье с недостатком данных
    assert [m["core_status"] for m in res["holm"]["members"][1:]] == ["insufficient_data"] * 6
    assert res["data_source"] == {"mode": "tidy_path", "file": "trial.csv", "sha256": sl.sha256_file(path),
                                  "synthetic": True, "viewed_before_declaration": False}
    assert sl.LIMIT_TIDY in res["limits"]


def test_new_pair_from_tidy_is_eighth_and_equals_core(tidy):
    path, series = tidy
    res = sl.run(SYN_IN, SYN_OUT, "2019-01", "2024-12", tidy_path=str(path))
    family = [*DECLARED, {**EXTRA, "declared": False}]
    expected = screen(_expected_doc(path, series, family, "2019-01", "2024-12"), CONFIG)
    assert res["core"] == expected["signals"][-1]
    assert res["provenance"]["params"]["core_output_content_hash"] == expected["content_hash"]
    assert res["pair"]["pair_id"] == EXTRA["pair_id"] and not res["pair"]["declared"]
    assert res["holm"]["family_size"] == 8
    assert res["core"]["details"]["n_missing_output"] + res["core"]["details"]["n_missing_input"] > 0   # пропуски
    # p пары не зависит от семьи: та же пара одна в документе даёт то же p
    alone = screen({**_expected_doc(path, series, [EXTRA], "2019-01", "2024-12")}, CONFIG)["signals"][0]
    assert alone["p_value"] == res["p_value"]


def test_tidy_result_has_no_absolute_path_and_ignores_catalog(tidy, tmp_path):
    path, _ = tidy
    res = sl.run(N_FLOUR1, N_BREAD, "2019-01", "2024-12", tidy_path=path)
    text = json.dumps(res, ensure_ascii=False, allow_nan=False)
    assert str(tmp_path) not in text and res["request"]["tidy_path"] == "trial.csv"
    assert res["provenance"]["inputs"]["tidy_path"] == {"path": "trial.csv", "sha256": sl.sha256_file(path),
                                                        "synthetic": True}
    assert "tidy" not in res["provenance"]["inputs"]                       # снимок 1329 здесь не вход
    # идентификаторы каталога в режиме tidy_path не действуют: ряд — название товара в файле
    assert sl.run("flour_first", "bread_first", "2019-01", "2024-12", tidy_path=path)["refusal_reason"]["code"] == \
        "unknown_series"


def test_tidy_window_outside_file_and_short_window(tidy):
    path, _ = tidy
    assert sl.run(N_FLOUR1, N_BREAD, "2018-12", "2024-12", tidy_path=path)["refusal_reason"]["code"] == \
        "window_outside_snapshot"
    short = sl.run(N_FLOUR1, N_BREAD, "2023-01", "2024-12", tidy_path=path)
    assert short["status"] == "refused" and "too_few_rows" in short["refusal_reason"]["reasons"]


def _bad_paths(tmp_path: Path, good: Path) -> tuple[list, bool]:
    """Плохие пути и признак, что символьная ссылка создана (на Windows без привилегии — WinError 1314)."""
    (tmp_path / "dir.csv").mkdir()
    txt = tmp_path / "trial.txt"
    txt.write_text(good.read_text(encoding="utf-8"), encoding="utf-8")
    link = tmp_path / "link.csv"
    try:
        os.symlink(good, link)
        links = [link]
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        links = []
    bad = [tmp_path / "missing.csv", tmp_path / "dir.csv", txt, *links, str(good) + "\0x.csv", "", 5, b"trial.csv"]
    return bad, bool(links)


def test_bad_tidy_paths_are_refused(tidy, tmp_path):
    path, _ = tidy
    bad_paths, linked = _bad_paths(tmp_path, path)
    for bad in bad_paths:
        res = sl.run(N_FLOUR1, N_BREAD, "2019-01", "2024-12", tidy_path=bad)
        assert res["status"] == "refused" and res["refusal_reason"]["code"] == "bad_tidy_path", bad
        json.dumps(res, allow_nan=False)
    if not linked:
        pytest.skip("символьная ссылка не создана: у пользователя Windows нет привилегии SeCreateSymbolicLinkPrivilege "
                    "(WinError 1314); остальные проверки теста выполнены, отказ для ссылки не проверен")


def test_malformed_or_ambiguous_tidy_is_data_error(tmp_path):
    broken = tmp_path / "broken.csv"
    broken.write_text("product,value\nХлеб,1\n", encoding="utf-8")
    two = _write_tidy(tmp_path / "two_variables.csv", _series(), variables=("retail_price_stores", "other_price"))
    for path in (broken, two):
        res = sl.run(N_FLOUR1, N_BREAD, "2019-01", "2024-12", tidy_path=path)
        assert res["status"] == "refused" and res["refusal_reason"]["code"] == "data_error", path.name


def test_input_document_from_tidy_is_the_expected_document(tidy):
    path, series = tidy
    snap = sl._tidy_snapshot(path)
    doc = sl._family_doc(DECLARED, snap["observations"], "2019-01", "2024-12", viewed=False)
    expected = _expected_doc(path, series, DECLARED, "2019-01", "2024-12")
    assert doc == expected and sha256_hex(canonical(doc)) == sha256_hex(canonical(expected))
