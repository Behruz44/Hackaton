"""Детерминированные синтетические данные BLINDSPOT: списки, честные протоколы, входы потока.

Используется демонстрацией, тестами и отрицательными контролями. Случайности нет: все «случайные»
величины выводятся из sha256 от фиксированного зерна и меток, поэтому результат не зависит от
версии интерпретатора и повторяется побайтно.
"""
from __future__ import annotations

import hashlib

from mc_contracts import SCHEMA_VERSION
from mc_contracts.hashing import content_hash, sha256_hex

from . import protocol

ACTORS = {"frame": "frame_owner (синтетика)", "seed": "seed_provider (синтетика)", "auditor": "auditor (синтетика)"}
PRODUCT = "товар X (синтетика)"
REGION = "region_a"
PERIOD = {"start": "2026-10-01", "end": "2026-10-31"}
AVAILABLE_AT = "2026-11-13T09:00:00Z"
OBS_IDS = {"N0": "obs_audit_frame_n0", "T1": "obs_flagged_positive_t1",
           "n": "obs_audit_sample_n", "k": "obs_audit_positive_k"}
OBS_VARIABLES = {"N0": "unflagged_records", "T1": "flagged_reference_positive",
                 "n": "audit_sample_size", "k": "audit_reference_positive"}


def det_bytes(*parts) -> bytes:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).digest()


def det_hex(*parts) -> str:
    return det_bytes(*parts).hex()


def det_uniform(*parts) -> float:
    """Число из [0, 1), определённое метками."""
    return int.from_bytes(det_bytes(*parts)[:8], "big") / 2 ** 64


def det_int(lo: int, hi: int, *parts) -> int:
    """Целое из [lo, hi], определённое метками."""
    return lo + int.from_bytes(det_bytes(*parts), "big") % (hi - lo + 1)


def make_ids(size: int, prefix: str = "rec") -> list[str]:
    return [f"{prefix}_{i:05d}" for i in range(1, size + 1)]


def log_from(protocol_id: str, steps: list[tuple], day: str = "2026-11-10") -> dict:
    """Журнал из шагов (событие, роль, данные); время растёт на час с каждым шагом, начиная с 08:00 дня day."""
    log = protocol.new_log(protocol_id, synthetic=True)
    for i, (event, role, data) in enumerate(steps):
        protocol.append_event(log, f"{day}T{8 + i:02d}:00:00Z", ACTORS[role], event, data)
    return log


def labelled(sample: list[str], positives=frozenset()) -> list[dict]:
    return [{"id": rid, "reference_positive": rid in positives} for rid in sample]


def honest_protocol(protocol_id: str, ids: list[str], seed: str, n: int, alpha: float = 0.05,
                    family_size: int = 1, positives=frozenset(), day: str = "2026-11-10") -> tuple[dict, dict, dict]:
    """Протокол без нарушений: фиксация списка, фиксация объёма и уровня, зерно, один просмотр."""
    frame = protocol.new_frame(protocol_id, ids, synthetic=True)
    fh = protocol.frame_hash(ids)
    records = labelled(protocol.draw(ids, seed, n), positives)
    log = log_from(protocol_id, [
        ("frame_committed", "frame", {"frame_hash": fh, "frame_size": len(ids)}),
        ("design_fixed", "auditor", {"n": n, "alpha": alpha, "family_size": family_size}),
        ("seed_received", "seed", {"seed": seed, "frame_hash_seen": fh}),
        ("results_viewed", "auditor", {"checked": n, "results_hash": protocol.results_hash(records)}),
    ], day)
    return frame, log, protocol.new_results(protocol_id, records, synthetic=True)


def _seal(record: dict) -> dict:
    record["content_hash"] = content_hash(record)
    return record


def observation(oid: str, variable: str, value: int, label: str, available_at: str = AVAILABLE_AT) -> dict:
    locator = f"synthetic/{label}/{oid}"
    return _seal({
        "type": "observation", "id": oid, "variable": variable,
        "entity": {"product": PRODUCT, "region": REGION},
        "value": value, "category": None, "unit": "записей", "observed_period": dict(PERIOD),
        "source": {"name": "mc_blindspot_synthetic", "ref": locator, "license": None},
        "published_at": None, "retrieved_at": available_at, "available_at": available_at,
        "availability_basis": "retrieved_at", "declared_lag_days": None,
        "revision": 0, "supersedes": None, "method": "audit_sample",
        "raw_ref": {"sha256": "sha256:" + sha256_hex(f"{locator}={value}".encode("utf-8")), "locator": locator},
        "uncertainty": None, "epistemic_status": "observed", "synthetic": True,
    })


def claim(cid: str, tau: float) -> dict:
    return _seal({
        "type": "claim", "id": cid, "text": f"Доля пропусков детектора не превышает {tau}.",
        "claim_type": "detector_performance", "quantitative": True,
        "formal": {"metric": "fnr", "population": "синтетическая совокупность записей", "unit": "доля",
                   "operator": "le", "value": tau, "interval": None, "tolerance": 0.0},
        "calculation_id": None, "evidence_ids": [], "hypothesis_ids": [], "epistemic_status": "unverified",
        "stated_by": {"kind": "external", "name": "вымышленный поставщик детектора"},
        "stated_at": "2026-11-12T08:00:00Z", "readings": [],
    })


def make_input(N0: int, T1: int, n: int, k: int, taus=(0.2,), label: str = "case") -> dict:
    """Синтетический вход потока W5: четыре наблюдения аудита и по утверждению на каждый порог."""
    counts = {"N0": N0, "T1": T1, "n": n, "k": k}
    records = [observation(OBS_IDS[key], OBS_VARIABLES[key], counts[key], label) for key in ("N0", "T1", "n", "k")]
    for i, tau in enumerate(taus, 1):
        records.append(claim("clm_detector_fnr" if len(taus) == 1 else f"clm_detector_fnr_{i}", tau))
    return {"schema_version": SCHEMA_VERSION, "stream": "w5", "direction": "in",
            "note": "синтетический вход BLINDSPOT: результаты аудита и заявление о качестве детектора",
            "records": records}


def next_run_input(first_input: dict, n: int, k: int, run: int = 2, label: str = "case",
                   available_at: str = "2026-11-16T09:00:00Z") -> dict:
    """Вход повторной проверки: та же совокупность (те же записи N0 и T1 и те же утверждения), новая выборка.

    Наблюдения новой выборки получают собственные идентификаторы с суффиксом _run<номер>.
    """
    by_variable = {r["variable"]: r for r in first_input["records"] if r["type"] == "observation"}
    records = [dict(by_variable[OBS_VARIABLES[key]]) for key in ("N0", "T1")]
    for key, value in (("n", n), ("k", k)):
        records.append(observation(f"{OBS_IDS[key]}_run{run}", OBS_VARIABLES[key], value, label, available_at))
    records += [dict(r) for r in first_input["records"] if r["type"] == "claim"]
    return {"schema_version": SCHEMA_VERSION, "stream": "w5", "direction": "in",
            "note": f"синтетический вход BLINDSPOT: повторная проверка, прогон {run}, новая выборка той же совокупности",
            "records": records}
