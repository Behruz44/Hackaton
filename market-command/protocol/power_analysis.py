"""Обоснование порогов PASS/FAIL: объёмы испытаний, мощность, зависимость сценариев, доля определённых вердиктов.

    python protocol/power_analysis.py        -> protocol/power_analysis.json

Все числа — точные биномиальные расчёты для независимых сценариев. Правило PASS:
односторонняя верхняя граница Клоппера–Пирсона уровня 95% не выше порога.
Скрипт ничего не утверждает о системе: он показывает, что способен и чего не
способен показать эксперимент заданного размера.
"""
from __future__ import annotations

import json
from math import ceil, exp, lgamma, log, log1p
from pathlib import Path

ALPHA = 0.05


def binom_cdf(x: int, n: int, p: float) -> float:
    """P(X <= x) через логарифмы слагаемых: устойчиво при больших n."""
    if x < 0:
        return 0.0
    if x >= n or p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 0.0
    lp, lq = log(p), log1p(-p)
    return min(1.0, sum(exp(lgamma(n + 1) - lgamma(j + 1) - lgamma(n - j + 1) + j * lp + (n - j) * lq)
                        for j in range(x + 1)))


def cp_upper(x: int, n: int, alpha: float = ALPHA) -> float:
    if x >= n:
        return 1.0
    lo, hi = x / n, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if binom_cdf(x, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def c_max(n: int, tau: float) -> int | None:
    """Наибольшее число неверных, при котором критерий ещё выполнен; None — критерий невыполним при таком n."""
    c = None
    for x in range(n + 1):
        if cp_upper(x, n) <= tau:
            c = x
        else:
            break
    return c


def operating_characteristic(tau: float, sizes: list[int], rates: list[float]) -> list[dict]:
    rows = []
    for n in sizes:
        c = c_max(n, tau)
        rows.append({
            "n_determinate": n, "max_wrong_for_pass": c,
            "prob_pass_given_true_rate": {f"{p:.4f}": (round(binom_cdf(c, n, p), 4) if c is not None else 0.0) for p in rates},
        })
    return rows


def scenarios_needed(n_det: int, coverages: list[float]) -> dict:
    return {f"{g:.2f}": ceil(n_det / g) for g in coverages}


def effective_n(n: int, cluster_sizes: list[int], rhos: list[float]) -> list[dict]:
    return [{"cluster_size": m, "intra_cluster_correlation": r, "effective_n": round(n / (1 + (m - 1) * r))}
            for m in cluster_sizes for r in rhos]


def detect_excess(alpha0: float, runs: list[int], rates: list[float]) -> list[dict]:
    """Мощность одностороннего точного теста H0: доля <= alpha0 по R независимым реализациям."""
    rows = []
    for r in runs:
        k = next(k for k in range(r + 2) if 1 - binom_cdf(k - 1, r, alpha0) <= ALPHA)
        rows.append({"realizations": r, "reject_if_wrong_at_least": k,
                     "power_given_true_rate": {f"{p:.2f}": round(1 - binom_cdf(k - 1, r, p), 4) for p in rates}})
    return rows


def main() -> None:
    out = {
        "rule": "PASS, если односторонняя верхняя граница Клоппера–Пирсона (95%) для доли не выше порога",
        "assumption": "сценарии независимы и взяты из заранее объявленного распределения; единица — один вопрос в одном независимо сгенерированном мире",
        "in_family_wrong_determinate_tau_1pct": operating_characteristic(
            0.01, [299, 500, 1000, 2000, 3000], [0.0005, 0.001, 0.002, 0.003, 0.005, 0.01, 0.02]),
        "out_of_family_missed_alarm_tau_10pct": operating_characteristic(
            0.10, [29, 50, 100, 200, 400, 800], [0.01, 0.02, 0.03, 0.05, 0.07, 0.10, 0.15, 0.30]),
        "proof_engine_defect_class_tau_5pct": operating_characteristic(
            0.05, [59, 100, 200, 400], [0.001, 0.005, 0.01, 0.02, 0.05]),
        "unnecessary_refusal_tau_10pct": operating_characteristic(
            0.10, [100, 200, 500, 1000], [0.02, 0.05, 0.07, 0.10]),
        "scenarios_needed_for_determinate_count_by_coverage": {
            "1000": scenarios_needed(1000, [0.10, 0.15, 0.25, 0.40, 0.60]),
            "400": scenarios_needed(400, [0.10, 0.15, 0.25, 0.40, 0.60]),
        },
        "dependence_effective_sample_size_for_n_1000": effective_n(1000, [1, 4, 10], [0.0, 0.1, 0.3, 0.6]),
        "negative_control_detect_rate_above_5pct": detect_excess(0.05, [100, 200, 500, 1000], [0.08, 0.10, 0.15, 0.20]),
    }
    path = Path(__file__).with_name("power_analysis.json")
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def show(title, rows):
        print(title)
        for r in rows:
            probs = "  ".join(f"{k}:{v:.2f}" for k, v in r["prob_pass_given_true_rate"].items())
            print(f"  N={r['n_determinate']:>5}  c_max={r['max_wrong_for_pass']}  P(PASS): {probs}")

    show("Внутри семейств, порог 1%", out["in_family_wrong_determinate_tau_1pct"])
    show("Вне семейств, порог 10%", out["out_of_family_missed_alarm_tau_10pct"])
    show("PROOF ENGINE, класс дефектов, порог 5%", out["proof_engine_defect_class_tau_5pct"])
    show("Лишние отказы, порог 10%", out["unnecessary_refusal_tau_10pct"])
    print("Сценариев для 1000 определённых вердиктов по доле определённых:", out["scenarios_needed_for_determinate_count_by_coverage"]["1000"])
    print("Эффективный объём при N=1000:", [(r["cluster_size"], r["intra_cluster_correlation"], r["effective_n"]) for r in out["dependence_effective_sample_size_for_n_1000"]])
    for r in out["negative_control_detect_rate_above_5pct"]:
        print("Отрицательный контроль:", r)


if __name__ == "__main__":
    main()
