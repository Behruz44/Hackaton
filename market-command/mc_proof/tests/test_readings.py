"""Неоднозначное утверждение: два и более прочтения дают depends_on_reading, прочтение не выбирается."""
from __future__ import annotations

from copy import deepcopy

import pytest

from mc_contracts.validate import validate
from mc_proof import axes as ax
from mc_proof.tests.helpers import CLAIM, Run, variant

READINGS = [
    {"id": "r_month_to_month", "text": "октябрь к сентябрю того же года"},
    {"id": "r_year_to_year", "text": "октябрь к октябрю прошлого года"},
    {"id": "r_since_january", "text": "октябрь к январю того же года"},
]


def with_readings(n):
    def mutate(recs, doc):
        recs[CLAIM]["readings"] = deepcopy(READINGS[:n])
    return mutate


@pytest.mark.parametrize("n", [2, 3])
def test_two_or_more_readings_give_depends_on_reading(n):
    doc = variant(with_readings(n))
    before = deepcopy(next(r for r in doc["records"] if r["id"] == CLAIM))
    run = Run(doc)
    assert run.status == "depends_on_reading"                                    # ST-1
    assert run.calcs == [] and run.evidence == []                                # ни одно прочтение не пересчитано
    assert run.claim == before                                                   # утверждение не тронуто
    for axis in ax.AXES:                                                         # RD-1
        assert run.axis(axis) == "not_assessed" and "[RD-1]" in run.note(axis)
    assert run.verdict["what_would_suffice"] is None and run.verdict["blocking_reason"] is None
    assert run.verdict["error_control"]["method"] == "none" and run.verdict["data_basis"] == "none"
    listed = run.verdict["limits"][0]
    assert all(r["id"] in listed and r["text"] in listed for r in READINGS[:n])
    assert validate(run.out) == []


def test_matching_number_does_not_override_ambiguity():
    """Число 25% сходится с наблюдениями, но при двух прочтениях поддержки нет."""
    assert Run(variant()).status == "supported_within_limits"
    assert Run(variant(with_readings(2))).status == "depends_on_reading"


def test_single_reading_is_not_an_ambiguity():
    run = Run(variant(with_readings(1)))
    assert run.status == "supported_within_limits" and run.calcs


def test_ambiguous_claim_without_formal_record_also_depends_on_reading():
    def mutate(recs, doc):
        recs[CLAIM].update(quantitative=False, formal=None, readings=deepcopy(READINGS[:2]))
    run = Run(variant(mutate))
    assert run.status == "depends_on_reading" and validate(run.out) == []


def test_refutable_number_is_not_refuted_while_readings_are_open():
    def mutate(recs, doc):
        recs[CLAIM]["formal"]["value"] = 30.0
        recs[CLAIM]["readings"] = deepcopy(READINGS[:2])
    assert Run(variant(mutate)).status == "depends_on_reading"
