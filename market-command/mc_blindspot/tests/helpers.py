"""Вспомогательные функции тестов BLINDSPOT."""
from __future__ import annotations

import json
from pathlib import Path

from mc_blindspot import protocol
from mc_blindspot.synthetic import det_bytes, det_hex, honest_protocol, make_ids
from mc_blindspot.verify_protocol import check_documents

ROOT = Path(__file__).resolve().parent.parent.parent
REF = "evidence/w5/protocol_check_unit_case.json"


def load(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def statuses(check: dict) -> dict:
    return {p["name"]: p["status"] for p in check["preconditions"]}


def verified_check(N0: int, n: int, k: int, alpha: float = 0.05, family_size: int = 1,
                   protocol_id: str = "unit_case") -> dict:
    """Проверка честного синтетического протокола с заданными N0, n, k."""
    ids = make_ids(N0)
    seed = det_hex("tests", protocol_id, N0, n, k)
    sample = protocol.draw(ids, seed, n)
    positives = frozenset(sorted(sample, key=lambda rid: det_bytes("tests", "positive", rid))[:k])
    check = check_documents(*honest_protocol(protocol_id, ids, seed, n, alpha, family_size, positives))
    assert check["all_verified"] and check["counts"] == {"N0": N0, "n": n, "k": k}
    return check


# ---------- независимая точная арифметика для ожидаемых значений ----------

def pmf(N: int, M: int, n: int, j: int):
    """P(K = j) для гипергеометрического распределения в рациональных числах; реестр расчётов не используется."""
    from fractions import Fraction
    from math import comb
    if not (0 <= j <= M and 0 <= n - j <= N - M):
        return Fraction(0)
    return Fraction(comb(M, j) * comb(N - M, n - j), comb(N, n))


def p_support(N: int, n: int, k: int, m_star: int):
    """P(K <= k | M = m* + 1)."""
    return sum(pmf(N, m_star + 1, n, j) for j in range(0, k + 1))


def p_refute(N: int, n: int, k: int, m_star: int):
    """P(K >= k | M = m*)."""
    return sum(pmf(N, m_star, n, j) for j in range(k, min(n, m_star) + 1))


def decision(N: int, n: int, k: int, m_star: int, level) -> str:
    """Статус прогона по правилу S1 в точной арифметике."""
    if p_support(N, n, k, m_star) <= level:
        return "supported_within_limits"
    if p_refute(N, n, k, m_star) <= level:
        return "refuted"
    return "insufficient_evidence"


def family_wrong_probability(N: int, m_star: int, M: int, runs: list[tuple]):
    """Вероятность неверного определённого вердикта процедуры из прогонов runs = [(n, уровень), ...] при M пропусках.

    Прямой перебор исходов каждого прогона: следующий прогон проводится только после отказа предыдущего,
    выборки независимы.
    """
    from fractions import Fraction
    wrong_status = "refuted" if M <= m_star else "supported_within_limits"
    total, reach = Fraction(0), Fraction(1)
    for n, level in runs:
        wrong = stay = Fraction(0)
        for k in range(0, min(n, M) + 1):
            p = pmf(N, M, n, k)
            if p == 0:
                continue
            status = decision(N, n, k, m_star, level)
            if status == wrong_status:
                wrong += p
            elif status == "insufficient_evidence":
                stay += p
        total += reach * wrong
        reach *= stay
    return total
