"""Объёмы финальных наборов по мощности (протокол 1.0.0, W7 P5) и сводка устройства финальной оценки.

    python -m mc_devsim.final_design --open-report evidence/w2/open_large_core_0_4_0.json \\
        --pilot-hidden evidence/w2/pilot_out_of_family.json [--oracle-sample 12000 --oracle-seed 20261201] \\
        [--joint-check <отчёт mc_devsim.joint_check>] [--timing <файл>] --out evidence/w2/final_design.json

Доли определённых ответов берутся из открытого прогона ядра 0.4.0 (не из закрытых результатов), доля разрешимых
по оракулу — из открытой выборки генератора с объявленным зерном (ядро для неё не нужно). Правило PASS — граница
clopper_pearson_upper реестра не выше порога; c_max(n) — наибольшее число событий, при котором граница ещё не выше
порога (считается функцией реестра, W7 P18). Мощность учитывает случайность знаменателя: сумма по n биномиальных
вероятностей знаменателя, умноженных на P(X ≤ c_max(n)). Объёмы выбираются ДО генерации и потом не меняются.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from math import exp, lgamma, log, log1p, sqrt
from pathlib import Path

from mc_contracts import calc

from .generate import quotas

ALPHA = 0.05
# Ячейки набора F1 финальной оценки (DESIGN.md, «Финальная оценка 1.0.0»): доли devsim-0.4.0 без открытых
# ячеек out_of_model; первая ячейка получает остаток округления.
F1_CELLS = (("in_family:with_down", 0.30 / 0.85), ("in_family:up_only", 0.20 / 0.85), ("in_family:none", 0.10 / 0.85),
            ("in_family:real_profile", 0.10 / 0.85), ("contradiction:planted", 0.15 / 0.85))
NOISE_LEVELS = ((0, 0.40), (1, 0.30), (2, 0.30))
HIDDEN_FAMILIES = ("hf_capacity", "hf_sticky", "hf_omitted_cost", "hf_aggregate", "hf_exp_demand")
TARGETS = {
    "core_in_family_wrong": {"threshold": 0.01, "true_rate": 0.003, "power": 0.8},
    "core_in_family_false_alarm": {"threshold": 0.01, "true_rate": 0.003},
    "core_out_of_family_missed_alarm": {"threshold": 0.10, "true_rate": 0.05, "power": 0.8},
    "core_coverage_of_resolvable": {"threshold": 0.10, "true_rate": 0.05, "power": 0.8, "min_resolvable": 500,
                                    "prob_at_least_min": 0.99},
}


def cp_upper(x: int, n: int) -> float:
    if n == 0:
        return 1.0
    return calc.compute("clopper_pearson_upper", calc.VERSION, [x, n], {"alpha": ALPHA})


def cp_lower(x: int, n: int) -> float:
    """Нижняя граница 95%: 1 − верхняя граница для дополнения."""
    return 1.0 - cp_upper(n - x, n)


_CMAX: dict = {}


def c_max(n: int, tau: float) -> int:
    """Наибольшее x с cp_upper(x, n) ≤ tau; −1 — PASS при таком n невозможен. При фиксированном x граница
    убывает по n, поэтому c_max не убывает по n: поиск начинается с известного значения для меньшего n."""
    if (n, tau) in _CMAX:
        return _CMAX[(n, tau)]
    x = max((v for (m, t), v in _CMAX.items() if t == tau and m < n), default=-1) if n > 0 else -1
    while n > 0 and x + 1 <= n and cp_upper(x + 1, n) <= tau:
        x += 1
    _CMAX[(n, tau)] = x
    return x


def log_pmf(k: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 0.0 if k == 0 else float("-inf")
    if p >= 1.0:
        return 0.0 if k == n else float("-inf")
    return lgamma(n + 1) - lgamma(k + 1) - lgamma(n - k + 1) + k * log(p) + (n - k) * log1p(-p)


def cdf(c: int, n: int, p: float) -> float:
    if c < 0:
        return 0.0
    if c >= n:
        return 1.0
    return min(1.0, sum(exp(log_pmf(j, n, p)) for j in range(c + 1)))


def k_range(n: int, p: float, width: float = 8.0) -> range:
    m, sd = n * p, sqrt(max(n * p * (1 - p), 1e-12))
    return range(max(0, int(m - width * sd) - 1), min(n, int(m + width * sd) + 2) + 1)


def power(n_scen: int, det_share: float, tau: float, true_rate: float) -> float:
    """P(PASS): знаменатель ~ Bin(n_scen, det_share), число событий ~ Bin(знаменатель, true_rate)."""
    return sum(exp(log_pmf(k, n_scen, det_share)) * cdf(c_max(k, tau), k, true_rate)
               for k in k_range(n_scen, det_share))


def prob_at_least(m: int, n_scen: int, share: float) -> float:
    return 1.0 - cdf(m - 1, n_scen, share)


def smallest_n(fn, target: float, lo: int, hi: int, step: int = 100) -> int:
    """Наименьшее n (с шагом step), при котором fn(n) ≥ target и ещё для двух следующих шагов (защита от пилы
    дискретного c_max)."""
    n = lo
    while n <= hi:
        if all(fn(n + j * step) >= target for j in range(3)):
            return n
        n += step
    raise SystemExit(f"цель {target} не достигнута до {hi}")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def open_shares(rep: dict) -> dict:
    s = rep["report_strict"]
    inf, oom, inf0 = s["stratum=in_family"], s["stratum=out_of_model"], s["stratum=in_family|noise=0"]
    return {
        "in_family_determinate": {"numerator": inf["coverage"]["numerator"], "denominator": inf["coverage"]["denominator"]},
        "out_of_model_determinate": {"numerator": oom["coverage"]["numerator"], "denominator": oom["coverage"]["denominator"]},
        "in_family_noise0_resolvable": {"numerator": inf0["oracle_resolvable"], "denominator": inf0["scenarios"]},
    }


def oracle_sample(n: int, seed: int) -> dict:
    """Доля разрешимых по оракулу среди сценариев слоя in_family при шуме 0 в пропорциях ячеек F1 (только
    генератор, без ядра; зерно открытое и не совпадает с финальным)."""
    from .generate import generate_one
    cells = [(c, s) for c, s in F1_CELLS if c.startswith("in_family")]
    tot = sum(s for _, s in cells)
    plan = quotas(n, [(c, s / tot) for c, s in cells])
    by = {}
    for i, cell in enumerate(plan):
        _, t = generate_one(seed, i, cell, 0)
        b = by.setdefault(cell, [0, 0])
        b[0] += bool(t["oracle"]["resolvable"])
        b[1] += 1
    res = sum(v[0] for v in by.values())
    return {"seed": seed, "scenarios": n, "resolvable": res,
            "share": res / n, "upper_95": cp_upper(res, n), "lower_95": cp_lower(res, n),
            "by_cell": {k: {"resolvable": v[0], "scenarios": v[1]} for k, v in sorted(by.items())}}


def f1_counts(n1: int) -> dict:
    cells = quotas(n1, F1_CELLS)
    out = {}
    for c, _ in F1_CELLS:
        k = cells.count(c)
        lv = quotas(k, NOISE_LEVELS)
        out[c] = {"scenarios": k, "noise": {str(l): lv.count(l) for l, _ in NOISE_LEVELS}}
    return out


def f2_counts(n2: int) -> dict:
    fams = quotas(n2, [(f, 0.2) for f in HIDDEN_FAMILIES])
    out = {}
    for f in HIDDEN_FAMILIES:
        k = fams.count(f)
        lv = quotas(k, NOISE_LEVELS)
        out[f] = {"scenarios": k, "noise": {str(l): lv.count(l) for l, _ in NOISE_LEVELS}}
    return out


def design(open_rep: Path, pilot: Path, n_sample: int, sample_seed: int, f1_share: str = "point") -> dict:
    """f1_share: доля определённых in_family для объёма F1 — point (точечная 0.4.0) или lower95 (нижняя
    95%-граница Клоппера–Пирсона; запас по решению W0 28.11, A7). Мощность сообщается при точечной доле."""
    rep = json.loads(open_rep.read_text(encoding="utf-8"))
    sh = open_shares(rep)
    pil = json.loads(pilot.read_text(encoding="utf-8"))["modes"]["base"]["coverage"]
    d_inf = sh["in_family_determinate"]["numerator"] / sh["in_family_determinate"]["denominator"]
    d_oom = sh["out_of_model_determinate"]["numerator"] / sh["out_of_model_determinate"]["denominator"]
    d_hid = pil["numerator"] / pil["denominator"]            # пилот hidden-0.3.0, режим base: 20 из 1000
    samp = oracle_sample(n_sample, sample_seed)
    r0 = samp["share"]

    T1, TC, TO, TF = (TARGETS[k] for k in ("core_in_family_wrong", "core_coverage_of_resolvable",
                                           "core_out_of_family_missed_alarm", "core_in_family_false_alarm"))
    # 1. внутри семейств: мощность ≥ 0,8 при 0,3%
    d_vol = d_inf if f1_share == "point" else cp_lower(sh["in_family_determinate"]["numerator"],
                                                        sh["in_family_determinate"]["denominator"])
    n_inf_wrong = smallest_n(lambda n: power(n, d_vol, T1["threshold"], T1["true_rate"]), T1["power"], 20000, 60000)
    # 2. покрытие разрешимых при шуме 0: P(разрешимых ≥ 500) ≥ 0,99 и мощность ≥ 0,8 при 5%
    noise0 = dict(NOISE_LEVELS)[0]

    def res_ok(n_inf):
        n0 = round(n_inf * noise0)
        return min(prob_at_least(TC["min_resolvable"], n0, r0) / TC["prob_at_least_min"],
                   power(n0, r0, TC["threshold"], TC["true_rate"]) / TC["power"])
    n_inf_cov = smallest_n(res_ok, 1.0, 20000, 80000)
    n_inf = max(n_inf_wrong, n_inf_cov)
    # набор F1: наименьшее N1 (шаг 100), у которого квота слоя in_family не меньше n_inf
    n1 = n_inf
    while sum(v["scenarios"] for c, v in f1_counts(n1).items() if c.startswith("in_family")) < n_inf:
        n1 += 100
    c1 = f1_counts(n1)
    n_inf_real = sum(v["scenarios"] for c, v in c1.items() if c.startswith("in_family"))
    n0_real = sum(v["noise"]["0"] for c, v in c1.items() if c.startswith("in_family"))
    # 3. вне семейств (скрытые семейства): мощность ≥ 0,8 при 5%, доля определённых пилота (консервативно)
    n2 = smallest_n(lambda n: power(n, d_hid, TO["threshold"], TO["true_rate"]), TO["power"], 3000, 40000)
    c2 = f2_counts(n2)

    p_wrong = power(n_inf_real, d_inf, T1["threshold"], T1["true_rate"])
    # ложные тревоги: знаменатель — все сценарии слоя in_family (фиксирован квотой)
    p_fa = cdf(c_max(n_inf_real, TF["threshold"]), n_inf_real, TF["true_rate"])
    p_cov = power(n0_real, r0, TC["threshold"], TC["true_rate"])
    p_oof = power(n2, d_hid, TO["threshold"], TO["true_rate"])
    joint = p_wrong * p_fa * p_cov * p_oof
    lo_inf = cp_lower(sh["in_family_determinate"]["numerator"], sh["in_family_determinate"]["denominator"])
    sens = {
        "in_family_wrong_at_lower_95_determinate_share": {"determinate_share": lo_inf,
                                                           "power": power(n_inf_real, lo_inf, T1["threshold"], T1["true_rate"])},
        "in_family_wrong_power_by_true_rate": {f"{r}": power(n_inf_real, d_inf, T1["threshold"], r)
                                               for r in (0.001, 0.002, 0.003, 0.005, 0.01)},
        "out_of_family_at_open_0_4_0_share": {"determinate_share": d_oom, "power": power(n2, d_oom, TO["threshold"], TO["true_rate"])},
        "out_of_family_power_by_true_rate": {f"{r}": power(n2, d_hid, TO["threshold"], r) for r in (0.02, 0.05, 0.07, 0.10, 0.20)},
        "coverage_power_by_true_rate": {f"{r}": power(n0_real, r0, TC["threshold"], r) for r in (0.02, 0.05, 0.07, 0.10)},
        "coverage_resolvable_at_lower_95_share": {"share": samp["lower_95"],
                                                  "prob_at_least_500": prob_at_least(500, n0_real, samp["lower_95"])},
    }
    return {
        "inputs": {"open_report": {"file": open_rep.as_posix(), "sha256": sha256_file(open_rep)},
                   "pilot_hidden": {"file": pilot.as_posix(), "sha256": sha256_file(pilot),
                                    "used": "только доля определённых ответов режима base (20 из 1000) для объёма"},
                   "open_shares_core_0_4_0": sh, "oracle_sample": samp},
        "targets": TARGETS,
        "rule": "PASS: clopper_pearson_upper реестра (alpha 0,05) ≤ порога; c_max(n) по функции реестра",
        "volumes": {
            "F1_in_family_set": {"scenarios": n1, "in_family": n_inf_real, "in_family_noise0": n0_real,
                                 "contradiction": c1["contradiction:planted"]["scenarios"], "cells": c1,
                                 "n_in_family_needed_for_wrong": n_inf_wrong, "n_in_family_needed_for_coverage": n_inf_cov,
                                 "volume_rule": f1_share, "determinate_share_for_volume": d_vol},
            "F2_hidden_families_set": {"scenarios": n2, "families": c2},
            "total": n1 + n2,
        },
        "expected": {
            "in_family_determinate": n_inf_real * d_inf,
            "in_family_noise0_resolvable": n0_real * r0,
            "prob_in_family_noise0_resolvable_at_least_500": prob_at_least(500, n0_real, r0),
            "hidden_determinate": n2 * d_hid,
            "prob_hidden_determinate_below_29": cdf(28, n2, d_hid),
            "c_max_at_expected": {"in_family_wrong": c_max(round(n_inf_real * d_inf), T1["threshold"]),
                                  "coverage": c_max(round(n0_real * r0), TC["threshold"]),
                                  "out_of_family": c_max(round(n2 * d_hid), TO["threshold"]),
                                  "false_alarm": c_max(n_inf_real, TF["threshold"])},
        },
        "power": {"core_in_family_wrong": p_wrong, "core_in_family_false_alarm": p_fa,
                  "core_coverage_of_resolvable": p_cov, "core_out_of_family_missed_alarm": p_oof,
                  "joint_statistical_criteria_independence_approx": joint,
                  "note": ("Мощность каждого критерия при истинных долях targets.true_rate; общая — произведение (критерии "
                           "считаются на почти непересекающихся частях данных; приближение). Обязательные критерии "
                           "(ноль нарушений) и core_cost (детерминированное сравнение) сюда не входят: при структурном "
                           "превышении стоимости на открытых данных (W7 P7) итог правила «все критерии» почти наверняка FAIL.")},
        "sensitivity": sens,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--open-report", required=True)
    ap.add_argument("--pilot-hidden", required=True)
    ap.add_argument("--oracle-sample", type=int, default=12000)
    ap.add_argument("--oracle-seed", type=int, default=20261201)
    ap.add_argument("--f1-share", choices=("point", "lower95"), default="point")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    doc = design(Path(a.open_report), Path(a.pilot_hidden), a.oracle_sample, a.oracle_seed, a.f1_share)
    Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    v = doc["volumes"]
    print(f"F1 {v['F1_in_family_set']['scenarios']} (in_family {v['F1_in_family_set']['in_family']}), "
          f"F2 {v['F2_hidden_families_set']['scenarios']}, всего {v['total']}; мощность {doc['power']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
