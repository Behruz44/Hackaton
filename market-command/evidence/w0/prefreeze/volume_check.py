"""W0, предзаморозочный аудит: охват разрешимых и объёмы закрытой оценки по открытым долям.

    cd <корень репозитория>
    python evidence/w0/prefreeze/volume_check.py --out evidence/w0/prefreeze/volume_check.json

Читает только открытые файлы: evidence/w2/open_large_core_0_4_0.json (оценка ядра 0.4.0 на открытом большом
наборе), protocol/passfail_draft.json (пороги и объёмы), mc_devsim/generate.py (доля шума 0 открытого устройства).
Закрытый комплект не открывается. Доля шума 0 закрытого набора неизвестна: принята равной открытой (0.40) — это
допущение, оно записано в выходе. Нижняя граница доли — 1 − clopper_pearson_upper(n − x, n) (та же функция реестра).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from mc_contracts import calc  # noqa: E402
from mc_devsim import generate  # noqa: E402

A = 0.05


def up(x: int, n: int) -> float:
    return calc.compute("clopper_pearson_upper", calc.VERSION, [x, n], {"alpha": A})


def lo(x: int, n: int) -> float:
    return 1.0 - up(n - x, n)


def frac(x: int, n: int) -> dict:
    return {"numerator": x, "denominator": n, "upper_95": up(x, n) if n else None}


def max_pass(n: int, threshold: float) -> int | None:
    """Наибольшее число событий x, при котором верхняя граница x из n не выше порога (PASS), иначе None."""
    best = None
    for x in range(n + 1):
        if up(x, n) <= threshold:
            best = x
        else:
            break
    return best


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    ev = json.loads((ROOT / "evidence/w2/open_large_core_0_4_0.json").read_text(encoding="utf-8"))
    pf = json.loads((ROOT / "protocol/passfail_draft.json").read_text(encoding="utf-8"))
    crit = {c["id"]: c for c in pf["criteria"]}
    rep = ev["report"]
    noise0_share = dict(generate.NOISE_LEVELS)[0]

    def cell(key):
        g = rep[key]
        return {"scenarios": g["scenarios"], "resolvable": g["oracle_resolvable"],
                "unnecessary_refusal": frac(g["counts"]["unnecessary_refusal"], g["oracle_resolvable"]),
                "correct_determinate": g["counts"]["correct_determinate"],
                "by_stop_condition_of_refusals": g["refusals"]["by_stop_condition"]}

    coverage = {k: cell(k) for k in ("overall", "stratum=in_family", "stratum=in_family|noise=0", "stratum=in_family|noise=1",
                                     "stratum=in_family|noise=2", "noise=0", "noise=1", "noise=2",
                                     "stratum=out_of_model|noise=0", "stratum=out_of_model|noise=1", "stratum=out_of_model|noise=2")}
    f0 = rep["stratum=in_family|noise=0"]
    x, n = f0["oracle_resolvable"], f0["scenarios"]
    share = {"resolvable": x, "scenarios": n, "point": x / n, "upper_95": up(x, n), "lower_95": lo(x, n)}
    n_in = crit["core_in_family_wrong"]["design"]["scenarios"]
    need = crit["core_coverage_of_resolvable"]["design"]["resolvable_scenarios_at_zero_noise"]
    thr = crit["core_coverage_of_resolvable"]["threshold_upper_bound"]
    zero = n_in * noise0_share
    exp = {k: zero * share[k] for k in ("point", "upper_95", "lower_95")}
    needed_zero = {k: math.ceil(need / share[k]) for k in ("point", "upper_95", "lower_95")}
    needed_in = {k: math.ceil(v / noise0_share) for k, v in needed_zero.items()}

    det = rep["stratum=in_family"]
    det_n = det["counts"]["correct_determinate"] + det["counts"]["wrong_determinate"]
    det_share = det_n / det["scenarios"]
    exp_det = n_in * det_share
    oom = rep["stratum=out_of_model"]
    oom_det = oom["counts"]["correct_determinate"] + oom["counts"]["wrong_determinate"] + oom["counts"]["missed_alarm"]
    n_oom = crit["core_out_of_family_missed_alarm"]["design"]["scenarios"]
    exp_oom = n_oom * oom_det / oom["scenarios"]

    out = {
        "tool": "evidence/w0/prefreeze/volume_check.py",
        "source": {"evaluation": "evidence/w2/open_large_core_0_4_0.json", "protocol": "protocol/passfail_draft.json (draft)",
                   "noise0_share": f"mc_devsim/generate.py NOISE_LEVELS: {noise0_share}"},
        "core_coverage_of_resolvable": {
            "definition_recorded": crit["core_coverage_of_resolvable"]["metric"],
            "open_value_by_definition": frac(f0["counts"]["unnecessary_refusal"], x),
            "open_overall_all_strata_all_noise": frac(rep["overall"]["counts"]["unnecessary_refusal"], rep["overall"]["oracle_resolvable"]),
            "unnecessary_refusals_by_noise_all_strata": {lvl: frac(rep[f"noise={lvl}"]["counts"]["unnecessary_refusal"],
                                                                   rep[f"noise={lvl}"]["oracle_resolvable"]) for lvl in (0, 1, 2)},
            "threshold_upper_bound": thr,
            "by_cell": coverage,
            "zero_noise_in_family_resolvable_share": share,
            "closed_design": {"in_family_scenarios": n_in, "assumed_noise0_share": noise0_share,
                              "zero_noise_in_family_scenarios": zero, "resolvable_needed": need,
                              "expected_resolvable": exp, "enough": exp["upper_95"] >= need,
                              "zero_noise_in_family_needed_for_500": needed_zero,
                              "in_family_needed_for_500_at_assumed_share": needed_in},
            "pass_allowance": {f"n={k}": {"max_unnecessary_refusals_for_PASS": max_pass(k, thr)}
                               for k in (37, round(exp["lower_95"]), round(exp["point"]), round(exp["upper_95"]), need)},
        },
        "core_in_family_wrong": {
            "open_determinate_in_family": frac(det["counts"]["wrong_determinate"], det_n),
            "determinate_share_in_family": {"numerator": det_n, "denominator": det["scenarios"]},
            "expected_determinate_at_design": exp_det,
            "threshold_upper_bound": crit["core_in_family_wrong"]["threshold_upper_bound"],
            "max_wrong_for_PASS_at_expected": max_pass(round(exp_det), crit["core_in_family_wrong"]["threshold_upper_bound"]),
            "design_text_in_protocol": crit["core_in_family_wrong"]["design"],
        },
        "core_out_of_family_missed_alarm": {
            "open_out_of_model_determinate": {"numerator": oom_det, "denominator": oom["scenarios"]},
            "expected_determinate_at_design_if_open_share": exp_oom,
            "max_missed_for_PASS_at_expected": max_pass(round(exp_oom), crit["core_out_of_family_missed_alarm"]["threshold_upper_bound"]),
            "caveat": "закрытые семейства другие; открытый слой out_of_model — только величины шоков и параметры вне областей, "
                      "поэтому это не прогноз закрытой оценки, а порядок величины знаменателя",
        },
    }
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    c = out["core_coverage_of_resolvable"]
    print("по определению", c["open_value_by_definition"], "всего", c["open_overall_all_strata_all_noise"])
    print("доля", share, "ожидается", exp, "нужно in_family", needed_in, "PASS", c["pass_allowance"])
    print("in_family определённых", det_n, "/", det["scenarios"], "ожидается", exp_det, "PASS при неверных ≤", out["core_in_family_wrong"]["max_wrong_for_PASS_at_expected"])
    print("вне модели определённых", oom_det, "ожидается", exp_oom, "PASS при пропусках ≤", out["core_out_of_family_missed_alarm"]["max_missed_for_PASS_at_expected"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
