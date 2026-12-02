"""Переборный эталон правил 0.3.0 (D1–D8, R1–R7, RP) для сверки ядра на малых делах.

Написан по тексту спецификации (mc_contracts/README.md, раздел «Вывод статуса по вопросу», редакция 0.3.0)
нарочно просто и без кода mc_core.rules: перебираются все подмножества открытых измерений и все профили, минимальность
проверяется прямым сравнением со всеми достаточными подмножествами. Эталон читает только выходную передачу ядра
(записи гипотез, измерений, бюджет) и выводит из неё, каким обязан быть вердикт.
"""
from __future__ import annotations

from itertools import combinations, product


def _hypothesis_rows(h: dict) -> tuple[list, list]:
    variables = [imp["variable"] for imp in h["implications"]]
    joint = h.get("joint_implications")
    if joint is None:
        return variables, [dict(zip(variables, row)) for row in product(*(imp["predicted"] for imp in h["implications"]))]
    return variables, [dict(zip(joint["variables"], row)) for row in joint["allowed"]]


def _consistent(variables, rows, evidence: dict) -> bool:
    return any(all(row[v] in evidence[v] for v in variables if v in evidence) for row in rows)


def expected(out: dict) -> dict:
    """Что обязано следовать из записей выхода: C, M*, информативные, K, правило, статус, условие, список."""
    question = out["case"]["questions"][0]
    answer = {h: a["label"] for a in question["answers"] for h in a["hypothesis_ids"]}
    hyps = {r["id"]: r for r in out["records"] if r["type"] == "hypothesis" and r["id"] in answer}
    msrs = {r["id"]: r for r in out["records"] if r["type"] == "measurement" and r["resolution"]["type"] == "sign"}
    rows = {h: _hypothesis_rows(rec) for h, rec in hyps.items()}

    evidence, open_ = {}, {}
    for mid, m in msrs.items():
        proxy = m.get("indicator") == "proxy"
        if m["status"] != "executed":
            open_[mid] = (m["variable"], list(m["resolution"]["outcomes"]), "unexecuted")
        elif proxy:
            open_[mid] = (m["variable"], list(m["resolution"]["outcomes"]), "proxy")
        else:
            labels = list(m["outcome"]["labels"])
            evidence[m["variable"]] = set(labels)
            if len(labels) > 1:
                open_[mid] = (m["variable"], labels, "noisy")
    alive = sorted(h for h in hyps if _consistent(*rows[h], evidence))

    def survivors(profile: dict) -> list:
        ev = dict(evidence)
        for mid, label in profile.items():
            ev[open_[mid][0]] = {label}
        return [h for h in alive if _consistent(*rows[h], ev)]

    order = sorted(open_)
    sufficient = []
    for size in range(len(order) + 1):
        for subset in combinations(order, size):
            for labels in product(*(open_[m][1] for m in subset)):
                left = survivors(dict(zip(subset, labels)))
                if left and len({answer[h] for h in left}) == 1:
                    sufficient.append(frozenset(subset))
                    break
    minimal = [s for s in sufficient if not any(t < s for t in sufficient)]
    m_star = sorted(set().union(*minimal)) if minimal else []

    informative = []
    for mid in order:
        admitted = {h: frozenset(o for o in open_[mid][1] if h in survivors({mid: o})) for h in alive}
        if any(answer[a] != answer[b] and admitted[a] != admitted[b] for a in alive for b in alive):
            informative.append(mid)

    budget = out["case"].get("budget")
    left = float("inf") if budget is None else \
        budget["amount"] - sum(m["cost"]["amount"] for m in msrs.values() if m["status"] == "executed")
    k = sorted(mid for mid, (_, _, kind) in open_.items() if kind == "unexecuted"
               and msrs[mid]["availability"] == "available_public" and msrs[mid]["cost"]["amount"] <= left
               and (mid in informative or mid in m_star))

    res = {"alive": alive, "m_star": m_star, "minimal": sorted(sorted(s) for s in minimal),
           "informative": informative, "K": k, "list": None, "answer": None}
    classes = {answer[h] for h in alive}
    if not alive:
        return dict(res, rule="R1", status="model_rejected", stop="model_rejected")
    if len(classes) == 1:
        return dict(res, rule="R2", status="resolved_within_limits", stop="protocol_complete", answer=classes.pop())
    if k:
        return dict(res, rule="R3", status=None, stop=None)
    kinds = {mid: open_[mid][2] for mid in m_star}
    if not m_star:
        return dict(res, rule="R7", status="non_identifiable", stop="non_identifiable", list=[])
    if any(kind == "unexecuted" and msrs[mid]["availability"] == "available_public" for mid, kind in kinds.items()):
        return dict(res, rule="R4", status="insufficient_evidence", stop="budget_exhausted", list=m_star)
    if "noisy" in kinds.values():
        return dict(res, rule="R5", status="insufficient_evidence", stop="noise_limited", list=m_star)
    if "proxy" in kinds.values():
        return dict(res, rule="RP", status="insufficient_evidence", stop="proxy_limited", list=m_star)
    return dict(res, rule="R6", status="non_identifiable", stop="data_unavailable", list=m_star)


def observed(out: dict) -> dict:
    """Что ядро записало: статус, условие, ответ, список измерений вердикта, неисключённые гипотезы."""
    qid = out["case"]["questions"][0]["id"]
    v = next(r for r in out["records"] if r["type"] == "verdict" and r["subject"] == {"type": "question", "id": qid})
    if v["status"] == "insufficient_evidence":
        listed = sorted(v["what_would_suffice"]["measurement_ids"])
    elif v["status"] == "non_identifiable":
        listed = sorted(v["measurements_that_would_identify"])
    else:
        listed = None
    answer = {h for a in out["case"]["questions"][0]["answers"] for h in a["hypothesis_ids"]}
    alive = sorted(r["id"] for r in out["records"]
                   if r["type"] == "hypothesis" and r["id"] in answer and r["state"] != "eliminated")
    return {"status": v["status"], "stop": out["stop_condition"], "answer": v["answer"], "list": listed, "alive": alive}
