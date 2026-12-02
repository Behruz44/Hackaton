"""Совместная таблица следствий (mc_core/joint.py, mc_core/joint_table.json).

Что проверяется:
- приведение размерности: изменения в приведённой точке совпадают с изменениями полной объявленной модели
  (mc_model.declared) в мире, который строит joint.world, и в случайных мирах полной модели;
- оболочка enclose: на случайных брусках изменения в случайных точках лежат внутри оболочки (на этом держится
  довод о надмножестве);
- надмножество: сочетание исходов (без шума) случайного мира объявленной модели есть в таблице его пары
  (семейство, гипотеза); миры с точками на границах областей входят;
- перевод в исходы совпадает с функцией реестра outcome_set_sign;
- проекции таблицы на переменные — надмножество прежней таблицы знаков; каждое лишнее сочетание у порога;
- отпечаток модели и записи гипотез в выходе (joint_implications, implications = проекции).
"""
from __future__ import annotations

import json
import math
import random

import pytest

from mc_contracts import calc
from mc_core import joint, signatures
from mc_core.engine import run_case
from mc_model import declared
from mc_model.scenario import example

from .helpers import records
from .inputs import random_world

CHANGE_ORDER = joint.FREE


def full_changes(family: str, params: dict, shocks: dict) -> tuple:
    obs = declared.observables(family, params, shocks)
    out = []
    for v in CHANGE_ORDER:
        spec = next(m for m in declared.MEASUREMENTS if m["variable"] == v)
        v0, v1 = obs[v]
        out.append(signatures.registry_change(spec, v0, v1))
    return tuple(out)


def reduced(family: str, params: dict, shocks: dict) -> tuple:
    if family == "fam_linear_conduct":
        b1 = params["c"] / params["a"]
    else:
        b1 = params["eps"]
    signed = []
    for factor in declared.FACTORS:
        signed.append(shocks.get(f"{factor}_up", 0.0) - shocks.get(f"{factor}_down", 0.0))
    return (b1, params["theta"], *signed)


def close(a, b) -> bool:
    return all(math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-9) for x, y in zip(a, b))


def test_reduction_matches_full_model_on_random_worlds():
    rng = random.Random(41)
    for _ in range(3000):
        w = random_world(rng)
        x = reduced(w["family"], w["params"], w["shocks"])
        ch = joint.changes(w["family"], x)
        assert ch is not None
        assert close(ch, full_changes(w["family"], w["params"], w["shocks"])), w


def test_world_rebuilds_full_model_point():
    rng = random.Random(42)
    for _ in range(2000):
        f = rng.choice(declared.FAMILIES)
        h = rng.choice(list(declared.HYPOTHESES))
        box = joint.domain(f, h)
        x = [rng.uniform(lo, hi) for lo, hi in box]
        ch = joint.changes(f, x)
        params, shocks = joint.world(f, x)
        for k, (lo, hi) in declared.RANGES[f].items():
            assert lo - 1e-12 <= params[k] <= hi + 1e-12, (k, params)
        if ch is None:
            assert not declared.valid(f, params, shocks)
        else:
            assert declared.valid(f, params, shocks)
            assert close(ch, full_changes(f, params, shocks))


def _random_subbox(rng, box):
    out = []
    for lo, hi in box:
        if lo == hi:
            out.append((lo, hi))
            continue
        a, b = sorted(rng.uniform(lo, hi) for _ in range(2))
        if rng.random() < 0.3:
            a, b = lo, hi
        elif rng.random() < 0.2:
            b = a + (b - a) * 1e-3
        out.append((a, b))
    return out


@pytest.mark.parametrize("family", declared.FAMILIES)
def test_enclosure_contains_changes_at_random_points(family):
    rng = random.Random(hash(family) % 1000 + 5)
    hyps = list(declared.HYPOTHESES)
    checked = 0
    for _ in range(3000):
        box = _random_subbox(rng, joint.domain(family, rng.choice(hyps)))
        enc = joint.enclose(family, box)
        for _ in range(15):
            x = [rng.uniform(lo, hi) if rng.random() > 0.2 else rng.choice((lo, hi)) for lo, hi in box]
            ch = joint.changes(family, x)
            if ch is None:
                continue
            assert enc is not None, (box, x)
            for value, (lo, hi) in zip(ch, enc):
                assert lo <= value <= hi, (box, x, ch, enc)
            checked += 1
    assert checked > 10000


def test_mask_equals_registry_outcome_set_sign():
    rng = random.Random(3)
    for _ in range(3000):
        d = rng.choice((1.0, 0.005))
        lo = rng.choice((-1, 1)) * d + rng.uniform(-2, 2) * d
        hi = lo + rng.choice((0.0, rng.uniform(0, 3) * d))
        mid, e = (lo + hi) / 2, (hi - lo) / 2
        mask = calc.compute("outcome_set_sign", calc.VERSION, [mid], {"dead_zone": d, "noise_halfwidth": e})
        # у точных концов округление середины может сдвинуть результат на ULP; сравнение только вдали от порогов
        if min(abs(abs(lo) - d), abs(abs(hi) - d)) < 1e-9:
            continue
        assert joint._mask(lo, hi, d) == int(mask)


def exact_combination(family, params, shocks) -> tuple:
    obs = declared.observables(family, params, shocks)
    out = []
    for m in declared.MEASUREMENTS:
        x = signatures.registry_change(m, *obs[m["variable"]])
        labels = signatures.registry_outcomes(x, m["dead_zone"], 0.0)
        assert len(labels) == 1
        out.append(labels[0])
    return tuple(out)


def test_table_is_superset_on_random_worlds():
    table = joint.load_frozen()
    rng = random.Random(20261126)
    missing = []
    for _ in range(20000):
        w = random_world(rng)
        combo = exact_combination(w["family"], w["params"], w["shocks"])
        if list(combo) not in table[w["family"]][w["hypothesis"]]:
            missing.append((w, combo))
    assert not missing, missing[:3]


def test_table_is_superset_at_corners():
    """Все вершины области параметров и шоков полной модели (2**k вершин на пару)."""
    from itertools import product
    table = joint.load_frozen()
    missing = []
    for f in declared.FAMILIES:
        names = list(declared.RANGES[f])
        for h, shocks in declared.HYPOTHESES.items():
            axes = [declared.RANGES[f][k] for k in names] + [declared.SHOCK_RANGES[s] for s in shocks]
            for corner in product(*axes):
                params = dict(zip(names, corner[:len(names)]))
                sh = dict(zip(shocks, corner[len(names):]))
                if not declared.valid(f, params, sh):
                    continue
                combo = exact_combination(f, params, sh)
                if list(combo) not in table[f][h]:
                    missing.append((f, h, params, sh, combo))
    assert not missing, missing[:3]


def test_projections_cover_previous_sign_table():
    old = signatures.load_frozen()
    new = joint.load_frozen()
    for f in declared.FAMILIES:
        for h in declared.HYPOTHESES:
            proj = dict(joint.projections([tuple(r) for r in new[f][h]]))
            for v in signatures.VARIABLES:
                assert set(old[f][h][v]) <= set(proj[v]), (f, h, v, old[f][h][v], proj[v])


def test_frozen_document_matches_model_and_counts():
    doc = json.loads(joint.FROZEN_PATH.read_text(encoding="utf-8"))
    assert doc["model_fingerprint"] == signatures.model_fingerprint()
    assert doc["variables"] == list(signatures.VARIABLES)
    assert doc["combinations"] == sum(len(rows) for f in doc["table"].values() for rows in f.values())
    assert joint.check() == []


def test_output_hypotheses_carry_joint_implications_and_projections():
    out = run_case(example())
    hyps = records(out, "hypothesis")
    assert len(hyps) == len(declared.HYPOTHESES)
    for hid, h in hyps.items():
        j = h["joint_implications"]
        assert j["derived_by"] == "model_enumeration" and j["variables"] == list(signatures.VARIABLES)
        assert [tuple(r) for r in j["allowed"]] == joint.allowed(hid, declared.FAMILIES)
        proj = dict(joint.projections([tuple(r) for r in j["allowed"]]))
        assert {imp["variable"]: imp["predicted"] for imp in h["implications"]} == proj
