"""Таблица следствий: покрытие объявленной области, границы, пороги, согласованность с зафиксированным файлом."""
from __future__ import annotations

import functools
import itertools
import json
import random
from pathlib import Path

import pytest

from mc_contracts.hashing import sha256_hex
from mc_core import signatures as sg
from mc_model import declared as d

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "evidence" / "w3" / "signatures" / "table.json"
SEED = 20261119
POINTS = 20_000


def true_outcome(spec: dict, v0: float, v1: float) -> str:
    """Истинный исход переменной при нулевом шуме — теми же функциями реестра, что считает ядро."""
    labels = sg.registry_outcomes(sg.registry_change(spec, v0, v1), spec["dead_zone"], 0.0)
    assert len(labels) == 1, "при нулевом шуме исход один"
    return labels[0]


def assert_covered(family: str, hypothesis: str, params: dict, shocks: dict) -> None:
    table = sg.load_frozen()
    both = sg.union(table, d.FAMILIES)
    values = d.observables(family, params, shocks)
    for spec in d.MEASUREMENTS:
        var = spec["variable"]
        got = true_outcome(spec, *values[var])
        where = f"{family}/{hypothesis}/{var}: params={params} shocks={shocks}"
        assert got in table[family][hypothesis][var], where
        assert got in both[hypothesis][var], where


@functools.lru_cache(maxsize=1)
def coarse_derivation() -> dict:
    """Полный вывод таблицы на сетке из трёх точек на ось: один раз на весь модуль тестов."""
    return sg.derive(grid_n=3)


def random_valid_point(rng: random.Random, family: str, hypothesis: str) -> tuple[dict, dict, int]:
    """Случайная точка области модели: недопустимые точки отбрасываются. Третье значение — сколько отброшено."""
    for rejected in range(100_000):
        params = {k: rng.uniform(*r) for k, r in d.RANGES[family].items()}
        shocks = {s: rng.uniform(*d.SHOCK_RANGES[s]) for s in d.HYPOTHESES[hypothesis]}
        if d.valid(family, params, shocks):
            return params, shocks, rejected
    raise AssertionError(f"нет допустимых точек: {family}/{hypothesis}")


def test_true_outcome_belongs_to_set_on_20000_random_points():
    """20 000 допустимых точек области; точки вне области модели отбрасываются, а не исправляются."""
    rng = random.Random(SEED)
    seen, rejected = set(), 0
    for _ in range(POINTS):
        family = rng.choice(d.FAMILIES)
        hypothesis = rng.choice(list(d.HYPOTHESES))
        params, shocks, skipped = random_valid_point(rng, family, hypothesis)
        rejected += skipped
        assert_covered(family, hypothesis, params, shocks)
        seen.add((family, hypothesis))
    assert len(seen) == len(d.FAMILIES) * len(d.HYPOTHESES)      # каждая пара семейство-гипотеза встретилась
    assert rejected > 0                                          # область модели уже прямоугольника параметров


def test_true_outcome_belongs_to_set_on_every_valid_corner_of_the_domain():
    """Все углы прямоугольника параметров и шоков, входящие в область модели."""
    checked = outside = 0
    for family in d.FAMILIES:
        names = list(d.RANGES[family])
        for hypothesis, active in d.HYPOTHESES.items():
            axes = [d.RANGES[family][n] for n in names] + [d.SHOCK_RANGES[s] for s in active]
            for corner in itertools.product(*axes):
                params, shocks = dict(zip(names, corner[:len(names)])), dict(zip(active, corner[len(names):]))
                if not d.valid(family, params, shocks):
                    outside += 1
                    continue
                assert_covered(family, hypothesis, params, shocks)
                checked += 1
    assert checked > 3000 and outside > 0


def test_volume_change_exactly_at_threshold_is_covered():
    """Угол области линейного семейства, где изменение объёма при шоке издержек равно порогу точно:
    (a − c1) / (a − c0) = 99 / 100 при росте издержек и 101 / 100 при снижении."""
    params = {"a": 120.0, "b": 1.0, "c": 20.0, "theta": 0.3}
    for b in d.RANGES["fam_linear_conduct"]["b"]:
        for theta in (0.0, 0.25, 0.5):
            assert_covered("fam_linear_conduct", "hyp_cost_up", dict(params, b=b, theta=theta), {"cost_up": 0.05})
            assert_covered("fam_linear_conduct", "hyp_cost_down", dict(params, b=b, theta=theta), {"cost_down": 0.05})
    assert sg.load_frozen()["fam_linear_conduct"]["hyp_cost_up"]["sales_volume"] == ["down", "flat"]
    assert sg.load_frozen()["fam_linear_conduct"]["hyp_cost_down"]["sales_volume"] == ["flat", "up"]


def test_every_hypothesis_has_valid_points_in_both_families():
    """Граница области: у гипотез со снижением theta и со снижением спроса при росте издержек сетка обязана
    содержать допустимые точки в обоих семействах. Пара без допустимых точек — находка, она записана в таблице."""
    doc = json.loads(sg.FROZEN_PATH.read_text(encoding="utf-8"))
    assert doc["no_valid_points"] == []
    coarse = coarse_derivation()
    assert coarse["no_valid_points"] == [] and coarse["table"] == doc["table"]
    for family in d.FAMILIES:
        for hypothesis, shocks in d.HYPOTHESES.items():
            for domain in (doc["domain"][family][hypothesis], coarse["domain"][family][hypothesis]):
                assert domain["valid_nodes"] > 0, (family, hypothesis)
                assert domain["valid_nodes"] + domain["skipped_nodes"] == domain["grid_nodes"]
            if "conduct_down" in shocks:               # theta1 = theta0 − d < 0 на части сетки в любом семействе
                assert doc["domain"][family][hypothesis]["skipped_nodes"] > 0
    # рынок исчезает (a1 <= c1) только в линейном семействе: спрос снизился, издержки выросли
    assert doc["domain"]["fam_linear_conduct"]["hyp_cost_up_demand_down"]["skipped_nodes"] > 0
    assert doc["domain"]["fam_ces"]["hyp_cost_up_demand_down"]["skipped_nodes"] == 0
    assert doc["nodes_skipped_outside_model"] == sum(x["skipped_nodes"] for f in doc["domain"].values() for x in f.values())


def test_points_on_the_edge_of_the_model_domain_are_covered_and_points_outside_are_never_used():
    """Край области, которого нет среди углов прямоугольника: theta1 = 0 ровно и рынок на грани исчезновения."""
    rng = random.Random(SEED + 2)
    for hypothesis, shocks in d.HYPOTHESES.items():
        for family in d.FAMILIES:
            for _ in range(40):
                params, sh, _ = random_valid_point(rng, family, hypothesis)
                if "conduct_down" in shocks:                       # theta0 = d: рыночная власть падает ровно до нуля
                    sh["conduct_down"] = min(0.5, max(0.1, sh["conduct_down"]))
                    params["theta"] = sh["conduct_down"]
                if family == "fam_linear_conduct" and "demand_down" in shocks:
                    # спрос после шока лишь на миллионную долю выше издержек после шока
                    c1 = params["c"] * (1.0 + sh.get("cost_up", 0.0) - sh.get("cost_down", 0.0))
                    wanted_a = c1 * (1.0 + 1e-6) / (1.0 - sh["demand_down"])
                    if d.RANGES[family]["a"][0] <= wanted_a <= d.RANGES[family]["a"][1]:
                        params["a"] = wanted_a
                if d.valid(family, params, sh):
                    assert_covered(family, hypothesis, params, sh)
    # точка вне области: theta1 < 0
    outside = ("fam_ces", {"A": 1000.0, "eps": 2.0, "c": 30.0, "theta": 0.1}, {"conduct_down": 0.3})
    assert not d.valid(*outside)
    with pytest.raises(ValueError):
        d.observables(*outside)
    for family in d.FAMILIES:                                      # крайние точки трассы сами лежат в области модели
        for cell in sg.derive_pair(family, "hyp_cost_up_conduct_down_demand_down", grid_n=3).values():
            for point in (cell["at_min"], cell["at_max"]):
                assert d.valid(family, point["params"], point["shocks"])


def test_null_hypothesis_predicts_flat_for_every_variable_in_both_families():
    """Гипотеза без шоков: осей шоков нет, t0 и t1 считаются из одних и тех же чисел, изменение равно нулю точно."""
    assert d.HYPOTHESES["hyp_none"] == ()
    for family in d.FAMILIES:
        assert sg.load_frozen()[family]["hyp_none"] == {v: ["flat"] for v in sg.VARIABLES}
        cells = sg.derive_pair(family, "hyp_none", grid_n=3)
        for variable, cell in cells.items():
            assert (cell["min"], cell["max"]) == (0.0, 0.0), (family, variable)
            assert cell["grid_labels"] == cell["labels"] == ["flat"] and cell["added_by_caution"] == []
            assert cell["at_min"]["shocks"] == {} and cell["grid_nodes"] == 3 ** len(d.RANGES[family])
    assert sg.implications("hyp_none", d.FAMILIES) == [(v, ["flat"]) for v in sg.VARIABLES]


def test_points_just_inside_the_boundaries_are_covered():
    """Точки на расстоянии одного-двух шагов округления от границ прямоугольника (только допустимые)."""
    rng = random.Random(SEED + 1)
    eps = 1e-12
    checked = 0
    for _ in range(4000):
        family = rng.choice(d.FAMILIES)
        hypothesis = rng.choice(list(d.HYPOTHESES))
        params = {k: rng.choice((lo, lo + (hi - lo) * eps, hi - (hi - lo) * eps, hi))
                  for k, (lo, hi) in d.RANGES[family].items()}
        shocks = {s: rng.choice((lo, lo + (hi - lo) * eps, hi - (hi - lo) * eps, hi))
                  for s, (lo, hi) in ((s, d.SHOCK_RANGES[s]) for s in d.HYPOTHESES[hypothesis])}
        if d.valid(family, params, shocks):
            assert_covered(family, hypothesis, params, shocks)
            checked += 1
    assert checked > 2000


def test_frozen_table_equals_fresh_derivation_on_a_coarser_grid():
    """Множества не зависят от плотности сетки: крайние значения лежат на границах или уточняются поиском."""
    fresh = coarse_derivation()
    assert fresh["table"] == sg.load_frozen()
    for cell in fresh["cells"]:
        assert set(cell["grid_labels"]) <= set(cell["labels"])
        assert cell["min"] <= cell["max"]


def test_union_never_shrinks_when_a_family_is_added():
    table = sg.load_frozen()
    both = sg.union(table, d.FAMILIES)
    for family in d.FAMILIES:
        one = sg.union(table, [family])
        for h in d.HYPOTHESES:
            for v in sg.VARIABLES:
                assert set(one[h][v]) <= set(both[h][v])
                assert both[h][v] == sg.ordered(both[h][v]) and both[h][v]


def test_implications_cover_all_declared_variables_in_declared_order():
    for h in d.HYPOTHESES:
        got = sg.implications(h, d.FAMILIES)
        assert [v for v, _ in got] == [m["variable"] for m in d.MEASUREMENTS]
    with pytest.raises(sg.SignatureError):
        sg.implications("hyp_unknown", d.FAMILIES)
    with pytest.raises(sg.SignatureError):
        sg.union(sg.load_frozen(), ["fam_undeclared"])
    with pytest.raises(sg.SignatureError):
        sg.union(sg.load_frozen(), [])


def test_frozen_table_is_rejected_when_declared_model_changes(monkeypatch):
    sg.clear_cache()
    monkeypatch.setitem(d.SHOCK_RANGES, "cost_up", (0.01, 0.40))   # шок издержек меньше порога: таблица устарела бы
    try:
        with pytest.raises(sg.SignatureError):
            sg.load_frozen()
    finally:
        monkeypatch.undo()
        sg.clear_cache()
    assert sg.load_frozen()


def test_fingerprint_depends_on_declared_model_source(monkeypatch, tmp_path):
    """Правка формул без смены версии и областей тоже делает таблицу устаревшей; переводы строк не влияют."""
    original = Path(d.__file__).read_bytes()
    before = sg.model_fingerprint()
    edited = tmp_path / "declared.py"
    edited.write_bytes(original.replace(b"price ** (-eps)", b"price ** (-eps) * 1.0"))
    assert edited.read_bytes() != original
    monkeypatch.setattr(d, "__file__", str(edited))
    assert sg.model_fingerprint() != before
    edited.write_bytes(original.replace(b"\n", b"\r\n"))
    assert sg.model_fingerprint() == before


def test_derivation_follows_changed_ranges(monkeypatch):
    """Вывод следует объявленной области: при шоке издержек от 0.5% цена и издержки могут остаться в зоне нечувствительности."""
    monkeypatch.setitem(d.SHOCK_RANGES, "cost_up", (0.005, 0.40))
    cells = sg.derive_pair("fam_ces", "hyp_cost_up", grid_n=3)
    assert cells["upstream_cost"]["labels"] == ["flat", "up"]
    assert cells["retail_price"]["labels"] == ["flat", "up"]


def test_guard_adds_outcome_next_to_threshold(monkeypatch):
    """Крайнее значение чуть за порогом: соседний исход включается расширением, хотя узлы сетки его не дают."""
    monkeypatch.setitem(d.SHOCK_RANGES, "cost_up", (0.0102, 0.40))  # издержки растут минимум на 1.02% при пороге 1%
    cell = sg.derive_pair("fam_ces", "hyp_cost_up", grid_n=3)["upstream_cost"]
    assert cell["grid_labels"] == ["up"]
    assert cell["labels"] == ["flat", "up"] and cell["added_by_caution"] == ["flat"]
    assert cell["extremes_within_guard_of_threshold"] == ["min у порога +dead_zone"]


def test_evidence_trace_matches_frozen_table():
    if not EVIDENCE.exists():
        pytest.skip("трасса вывода не входит в поставку ядра без каталога evidence")
    doc = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    assert doc["frozen_table_sha256"] == "sha256:" + sha256_hex(sg.FROZEN_PATH.read_bytes())
    assert doc["frozen_table_matches"] is True
    assert doc["table_by_family"] == sg.load_frozen()
    assert doc["table_union_of_declared_families"] == sg.union(sg.load_frozen(), d.FAMILIES)
    assert doc["model_fingerprint"] == sg.model_fingerprint()
    assert len(doc["cells"]) == len(d.FAMILIES) * len(d.HYPOTHESES) * len(d.MEASUREMENTS)
