"""Общие средства тестов PROOF ENGINE: входная фикстура W4 и её варианты."""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from mc_contracts import SCHEMA_VERSION
from mc_contracts.hashing import content_hash
from mc_proof.engine import verify_document

ROOT = Path(__file__).resolve().parents[2]
W4_IN = ROOT / "fixtures" / "streams" / "w4.in.json"
W4_OUT = ROOT / "fixtures" / "streams" / "w4.out.json"
SEP, OCT, CLAIM = "obs_price_a_sep", "obs_price_a_oct", "clm_price_rise"
SEP_PERIOD = {"start": "2026-09-01", "end": "2026-09-30"}
OCT_PERIOD = {"start": "2026-10-01", "end": "2026-10-31"}
AUG_PERIOD = {"start": "2026-08-01", "end": "2026-08-31"}
# Область утверждения фикстуры: «цена товара X в регионе A в октябре выросла на 25% к сентябрю».
SCOPE = {"variable": "retail_price", "product": "товар X (синтетика)", "regions": ["region_a"],
         "period": OCT_PERIOD, "base_period": SEP_PERIOD}


def reseal(record: dict) -> dict:
    record.pop("content_hash", None)
    record["content_hash"] = content_hash(record)
    return record


def w4_in() -> dict:
    """Входная фикстура W4. Если в ней нет области утверждения, добавляется область из текста утверждения."""
    doc = json.loads(W4_IN.read_text(encoding="utf-8"))
    doc["schema_version"] = SCHEMA_VERSION
    claim = next(r for r in doc["records"] if r["id"] == CLAIM)
    if claim["formal"].get("scope") is None:
        claim["formal"]["scope"] = deepcopy(SCOPE)
        reseal(claim)
    return doc


def variant(mutate=None) -> dict:
    """Копия входной фикстуры W4 после правки записей; хеши пересчитываются.

    mutate получает словарь записей по идентификатору и сам документ; может менять записи и список records.
    """
    doc = deepcopy(w4_in())
    if mutate is not None:
        mutate({r["id"]: r for r in doc["records"]}, doc)
    for r in doc["records"]:
        reseal(r)
    return doc


class Run:
    """Результат проверки документа: выход и удобный доступ к записям по утверждению."""

    def __init__(self, doc: dict, claim_id: str = CLAIM, **kw):
        self.out, self.report = verify_document(doc, **kw)
        self.records = {r["id"]: r for r in self.out["records"]}
        self.claim = self.records[claim_id]
        verdicts = [r for r in self.out["records"] if r["type"] == "verdict" and r["subject"]["id"] == claim_id]
        self.verdict = verdicts[0] if verdicts else None
        self.calcs = [r for r in self.out["records"] if r["type"] == "calculation"]
        self.evidence = [r for r in self.out["records"] if r["type"] == "evidence"]

    @property
    def status(self) -> str:
        return self.verdict["status"]

    def axis(self, name: str) -> str:
        return self.verdict["axes"][name]["result"]

    def note(self, name: str) -> str:
        return self.verdict["axes"][name]["note"]


def hypothesis_record(hid: str = "hyp_cost") -> dict:
    """Запись гипотезы: передача потока обязана содержать всё, на что ссылается (валидатор 0.2.1, Q8)."""
    return reseal({
        "type": "hypothesis", "id": hid, "label": "Только рост издержек",
        "description": "Цена выросла из-за роста издержек при неизменном поведении продавцов.",
        "mechanism": ["cost"], "model_family_ids": ["fam_linear_conduct"],
        "implications": [{"variable": "wholesale_cost", "predicted": ["up"], "derived_by": "expert_declared"}],
        "state": "open", "eliminated_by": None,
    })


def obs_copy(source: dict, new_id: str, **over) -> dict:
    """Копия наблюдения с другим идентификатором и правками полей."""
    record = deepcopy(source)
    record["id"] = new_id
    record.update(over)
    return reseal(record)


def moved(record: dict, period: dict, available_at: str) -> None:
    """Переносит наблюдение фикстуры в другой период вместе с моментом доступности (объявленный лаг 10 дней)."""
    record["observed_period"] = dict(period)
    record["available_at"] = available_at
