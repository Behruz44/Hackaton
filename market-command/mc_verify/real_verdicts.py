"""python -m mc_verify.real_verdicts → evidence/w7/real_verdicts_check.json

Проверка реальных вердиктов ядра W3 (модель 0.3.0, валидатор 0.2.5): два файла handoffs_real/w3/real_*.json и выборка
40 окон real_windows/ (входы и выходы). Для каждого выхода:
- правила: mc_verify и чёрный ящик;
- данные: наблюдения входа против наблюдений W1 (real_index/siat_1329_observations.json) по идентификатору в source.ref,
  товар и вход пары по real_pairs.json, месяцы t0 = t1 − 12; изменения цены и «издержек» пересчитаны своей арифметикой
  (Decimal), исходы — своим outcome_set_sign с порогами записи;
- вывод: статус и списки по своему выводу R1–R7 (checker.derive_question);
- текст: дошли ли до вердикта допущения (показатель-заместитель, объявленный шум) и предел «причин … не устанавливает»;
  нет ли обещаний «определит» при недостижимом ответе; названы ли при data_unavailable именно недоступные измерения;
- сверка со строками real_windows.json.
Плюс: маргинальная и совместная (по модели 0.3.0) достижимость для сочетаний исходов цены и издержек реальных окон (Q34).
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import random
import sys
from collections import Counter
from decimal import Decimal, getcontext
from pathlib import Path

from . import calc as C
from . import eval_recalc as E
from .checker import check_document

ROOT = Path(__file__).resolve().parent.parent
LIMIT_TEXT = "причин изменения цен и поведения конкретных продавцов не устанавливает"
PROMISE_WORDS = ("определит", "определило бы", "определили бы", "позволит установить", "установит")


def _rel(p):
    p = Path(p).resolve()
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return p.name


def _load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _shift(month, back):
    y, m = int(month[:4]), int(month[5:])
    k = y * 12 + m - 1 - back
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def pct(v1, v0):
    getcontext().prec = 50
    return (Decimal(repr(v1)) - Decimal(repr(v0))) / Decimal(repr(v0)) * 100


def check_one(out_doc, in_doc, w1_obs, pairs, row=None):
    recs = {r["id"]: r for r in out_doc["records"]}
    v = next(r for r in out_doc["records"] if r["type"] == "verdict" and r["subject"] == {"type": "question", "id": "q_conduct"})
    case_id = out_doc["case"]["id"]
    tag = case_id[len("case_real_"):]
    pair_id = next(p["id"] for p in pairs["pairs"] if tag.startswith(p["id"] + "_"))
    pair = next(p for p in pairs["pairs"] if p["id"] == pair_id)
    t1 = f"{tag[-6:-2]}-{tag[-2:]}"
    t0 = _shift(t1, pairs["window_months"])
    notes, problems = [], []
    # наблюдения
    for var, prod in (("retail_price", pair["product"]), ("upstream_cost", pair["input"])):
        for per, mon in (("t0", t0), ("t1", t1)):
            o = recs.get(f"obs_{var}_{per}")
            if o is None:
                problems.append(f"нет наблюдения obs_{var}_{per}")
                continue
            src_id = o["source"]["ref"].split("наблюдение W1 ")[-1].strip()
            w = w1_obs.get(src_id)
            if w is None:
                problems.append(f"{o['id']}: наблюдения W1 {src_id} нет")
                continue
            if w["value"] != o["value"] or w["unit"] != o["unit"] or w["observed_period"] != o["observed_period"]:
                problems.append(f"{o['id']}: значение, единица или период не совпадают с W1")
            if w["entity"]["product"] != prod:
                problems.append(f"{o['id']}: в W1 товар «{w['entity']['product']}», по паре ожидался «{prod}»")
            if o["observed_period"]["start"][:7] != mon:
                problems.append(f"{o['id']}: месяц {o['observed_period']['start'][:7]}, ожидался {mon}")
            if var == "upstream_cost" and o["entity"]["product"] != prod:
                notes.append(f"{o['id']}: entity.product = «{o['entity']['product']}», а значение — цена «{prod}»")
            if in_doc is not None:
                io = next((r for r in in_doc["records"] if r["id"] == o["id"]), None)
                if io != o:
                    problems.append(f"{o['id']}: наблюдение выхода отличается от входа")
    # изменения и исходы
    mine_change = {}
    for var, mid in (("retail_price", "msr_retail_price"), ("upstream_cost", "msr_upstream_cost")):
        o1, o0 = recs[f"obs_{var}_t1"], recs[f"obs_{var}_t0"]
        ch = pct(o1["value"], o0["value"])
        mine_change[mid] = ch
        calc = recs.get(f"calc_{var}_change")
        if calc is None or abs(Decimal(repr(calc["output"]["value"])) - ch) > Decimal("1e-9") * max(Decimal(1), abs(ch)):
            problems.append(f"{mid}: изменение {calc and calc['output']['value']} против пересчёта {ch}")
        m = recs[mid]
        mask = C.outcome_set_sign([float(ch)], {"dead_zone": m["resolution"]["dead_zone"], "noise_halfwidth": m["resolution"]["noise_halfwidth"]})
        labels = sorted(C.mask_to_labels(mask))
        if m["outcome"] is None or sorted(m["outcome"]["labels"]) != labels:
            problems.append(f"{mid}: исходы {m['outcome'] and m['outcome']['labels']} против пересчёта {labels}")
    # вывод
    ch = check_document(out_doc)
    der = ch.derive_question("q_conduct")
    if der["status"] != v["status"] or der["stop"] != out_doc.get("stop_condition"):
        problems.append(f"статус {v['status']}/{out_doc.get('stop_condition')} против вывода {der['status']}/{der['stop']} ({der['rule']})")
    # текст
    a_text = " ".join(v["assumptions"])
    l_text = " ".join(v["limits"])
    txt = " ".join([v["blocking_reason"] or "", (v["what_would_suffice"] or {}).get("description", ""), a_text, l_text]).lower()
    text = {
        "proxy_in_assumptions": "показатель-заместитель" in a_text,
        "noise_assumption_in_assumptions": "допущение" in a_text and "шум" in a_text,
        "limit_sentence": LIMIT_TEXT in l_text,
        "post_hoc_declaration_mentioned": any(w in (a_text + l_text + (v["blocking_reason"] or "")) for w in ("после первого просмотра", "после просмотра")),
        "proxy_in_verdict_limits": "заместитель" in l_text,
    }
    for k in ("proxy_in_assumptions", "noise_assumption_in_assumptions", "limit_sentence"):
        if not text[k]:
            problems.append(f"текст вердикта: нет {k}")
    if der["rule"] == "R7":
        promises = [w for w in PROMISE_WORDS if w in (v["blocking_reason"] or "").lower().replace("не определяют", "").replace("не определят", "")]
        if promises or v["measurements_that_would_identify"] or v["what_would_suffice"]:
            problems.append(f"при недостижимом ответе есть обещание или названы измерения: {promises}")
    if der["rule"] == "R6":
        named = set(v["measurements_that_would_identify"])
        bad = [m for m in named if recs[m]["availability"] == "available_public"]
        if bad or not named:
            problems.append(f"при data_unavailable названы открытые или ни одного: {sorted(named)}")
        if named != der["named"]:
            notes.append(f"названо {sorted(named)} из информативных недоступных {sorted(der['named'])} (Q37)")
    if t0 < "2022-01":
        notes.append(f"база окна {t0} — до 2022-01: по примечанию источника значения 2021 года рассчитаны, а не наблюдены; data_quality = {v['axes']['data_quality']['result']}")
    res = {"case": case_id, "pair": pair_id, "t0": t0, "t1": t1, "status": v["status"], "stop_condition": out_doc.get("stop_condition"),
           "rule_mc_verify": der["rule"], "price_change_pct": float(mine_change["msr_retail_price"]),
           "cost_change_pct": float(mine_change["msr_upstream_cost"]),
           "outcomes": {m: recs[m]["outcome"]["labels"] for m in ("msr_retail_price", "msr_upstream_cost")},
           "measurements_that_would_identify": v["measurements_that_would_identify"],
           "text": text, "problems": problems, "notes": notes}
    if row is not None:
        cmp = {}
        for k, mine in (("status", v["status"]), ("stop_condition", out_doc.get("stop_condition")),
                        ("would_identify", v["measurements_that_would_identify"]),
                        ("price_outcome", sorted(recs["msr_retail_price"]["outcome"]["labels"])),
                        ("cost_outcome", sorted(recs["msr_upstream_cost"]["outcome"]["labels"]))):
            theirs = row.get(k)
            if isinstance(theirs, list):
                theirs = sorted(theirs)
                mine = sorted(mine)
            cmp[k] = mine == theirs
        cmp["price_change_pct"] = abs(row["price_change_pct"] - float(mine_change["msr_retail_price"])) <= 1e-9 * max(1, abs(row["price_change_pct"]))
        cmp["cost_change_pct"] = abs(row["cost_change_pct"] - float(mine_change["msr_upstream_cost"])) <= 1e-9 * max(1, abs(row["cost_change_pct"]))
        alive = sorted(h for h, r in ch.hyps.items() if r["state"] != "eliminated")
        cmp["alive"] = alive == sorted(row.get("alive", []))
        cmp["output_sha256"] = row.get("output_sha256") is None or row["output_sha256"] == hashlib.sha256(json.dumps(out_doc).encode()).hexdigest() or None
        res["real_windows_row_match"] = cmp
        if not all(x for k, x in cmp.items() if k != "output_sha256"):
            problems.append(f"строка real_windows.json расходится: {[k for k, x in cmp.items() if x is False]}")
    return res


def joint_sets_030(points=6):
    E.use_model("0.3.0")
    joint = {h: set() for h in E.HYPOTHESES}
    for fam, rng in E.RANGES.items():
        names = list(rng)
        grid = list(itertools.product(*[E.linspace(*rng[n], points) for n in names]))
        for h, sh in E.HYPOTHESES.items():
            sg = list(itertools.product(*[E.linspace(*E.SHOCK_RANGES[s], points) for s in sh])) if sh else [()]
            for vals in grid:
                p0 = dict(zip(names, vals))
                try:
                    e0 = E.equilibrium(fam, p0)
                except ValueError:
                    continue
                for sv in sg:
                    try:
                        e1 = E.equilibrium(fam, E.shocked(fam, p0, dict(zip(sh, sv))))
                    except ValueError:
                        continue
                    per = [sorted(E.sign_with_doubt(C.FUNCTIONS[fn]([e1[var], e0[var]], {}), d)) for var, fn, d, _ in E.MEAS.values()]
                    joint[h].update(itertools.product(*per))
    return joint


def attain_price_cost(price, cost, marg, joint):
    """Достижимость по маргинальным множествам (README 0.2.5) и по совместным (модель) при исходах цены и издержек
    (множества при шуме — выбирается один исход из каждого)."""
    res = {}
    for kind in ("marginal", "joint"):
        ok = False
        for p, c in itertools.product(price, cost):
            for vol, mar in itertools.product(("up", "flat", "down"), repeat=2):
                full = {"msr_retail_price": p, "msr_upstream_cost": c, "msr_sales_volume": vol, "msr_margin_share": mar}
                if kind == "marginal":
                    alive = [h for h in E.HYPOTHESES if all(full[m] in marg[h][m] for m in E.MEAS)]
                else:
                    alive = [h for h in E.HYPOTHESES if tuple(full[m] for m in E.MEAS) in joint[h]]
                if alive and len({E.answer_of(h) for h in alive}) == 1:
                    ok = True
                    res[kind + "_example"] = {"volume": vol, "margin": mar, "survivors": sorted(alive)}
                    break
            if ok:
                break
        res[kind] = ok
    return res


CASE_CONSTRUCTION_REMARKS = [
    {"class": "High", "topic": "соответствие пар, окно, пороги и шум записаны после просмотра этих рядов",
     "finding": "real_pairs.json честно говорит об этом (honest_note). Следствие: прогон по 334 окнам — демонстрация применения метода, "
                "у него нет подтверждающей силы; проверка метода — только на закрытом наборе оценщика.",
     "must_say": "на экране и на защите: «пары и пороги выбраны после просмотра данных; это пример применения, а не проверка метода»"},
    {"class": "High", "topic": "окна перекрываются: 334 окна — не 334 независимых наблюдения",
     "finding": "Каждый месяц t сравнивается с t−12; соседние окна одной пары делят 11 из 12 месяцев, а пары с комбикормом делят один и тот же "
                "ряд входа (четыре пары). Числа вида «163 окна — цена и издержки выросли» нельзя подавать как статистику по рынку.",
     "must_say": "«окна перекрываются; это не выборка независимых случаев»"},
    {"class": "High", "topic": "вывод «вопрос неразрешим» (R7) на реальных окнах — по поштучным следствиям",
     "finding": "По совместным исходам модели 0.3.0 при исходах цены и издержек всех 185 окон с R7 объём и маржа вместе могли бы дать ответ "
                "(аналитически проверено для «цена up, издержки up»: «объём flat, маржа up» возможно только со сдвигом поведения). "
                "Отказ сам по себе верен — объёма и маржи нет в открытом наборе, — но причина отказа названа неверно.",
     "must_say": "«отказ — потому что нет данных об объёме и марже» (а не «вопрос неразрешим в принципе»), до схемы 0.3.0"},
    {"class": "Medium", "topic": "издержки — розничная цена входа, записанная на товар кейса",
     "finding": "upstream_cost — цена муки или комбикорма в магазинах, а не закупочная цена производителя; для мяса, птицы, яиц и молока "
                "комбикорм — одна из многих статей издержек, доля неизвестна. Наблюдение записано с entity.product = товар кейса.",
     "must_say": "«издержки = розничная цена одного входа; закупочные цены, энергия, труд, логистика не наблюдаются»"},
    {"class": "Medium", "topic": "шум 1 п.п. — допущение",
     "finding": "Источник не публикует ошибку средних цен. 67 окон со статусом noise_limited целиком определены этим допущением; при другой "
                "полуширине часть из них станет однозначной или наоборот.", "must_say": "«шум 1 п.п. — наше допущение, не данные источника»"},
    {"class": "Medium", "topic": "номинальные цены и порог 1 %",
     "finding": "Цены не очищены от общей инфляции; при годовом росте цен около 10 % «цена up, издержки up» — ожидаемый исход почти для любого "
                "товара. Порог 1 % отделяет рост от стабильности номинально, а не относительно общего уровня цен.",
     "must_say": "«изменения номинальные»"},
    {"class": "Medium", "topic": "база окна в 2021 году",
     "finding": "12 окон имеют базу до 2022-01, хотя по примечанию источника значения 2021 года расчётные; ось data_quality = pass.",
     "must_say": "исключить такие окна или назвать их отдельно"},
    {"class": "Low", "topic": "доступность объёма и маржи «по запросу» — объявление, а не проверенный факт",
     "finding": "Наличие правового основания и данных у органа система не оценивает (legal_note так и говорит)."},
    {"class": "Low", "topic": "средние цены по республике и только в магазинах",
     "finding": "Региональных различий и рынков нет; вывод о «продавцах» — об усреднённом магазинном сегменте."},
]
MUST_SAY = [
    "ни одно из 334 реальных окон не дало определённого ответа: все — отказы (185 «неразрешим», 82 «нет данных», 67 «шум»)",
    "пары, окно, пороги и шум выбраны после просмотра этих рядов: это пример применения, не проверка метода",
    "издержки — розничная цена прямого входа (мука, пшеница, комбикорм), не закупочная цена производителя",
    "шум 1 п.п. — допущение; цены номинальные; окна перекрываются и не являются независимыми случаями",
    "вердикт не устанавливает причин изменения цен и поведения конкретных продавцов",
    "«вопрос неразрешим» сказано по поштучным следствиям гипотез; по формулам модели объём и маржа вместе могли бы ответить — их нет в открытых данных",
]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m mc_verify.real_verdicts")
    ap.add_argument("--w3", default=str(ROOT / "handoffs_real" / "w3"))
    ap.add_argument("--windows", default=str(ROOT / "real_windows"))
    ap.add_argument("--w1-observations", default=str(ROOT / "real_index" / "siat_1329_observations.json"))
    ap.add_argument("--pairs", default=str(ROOT / "eval_open" / "model" / "real_pairs.json"))
    ap.add_argument("--out", default=str(ROOT / "evidence" / "w7" / "real_verdicts_check.json"))
    ap.add_argument("--no-blackbox", action="store_true")
    a = ap.parse_args(argv)
    for p in (a.w1_observations, a.pairs):
        if not Path(p).exists():
            print(f"нет файла {_rel(p)}", file=sys.stderr)
            return 2
    E.use_model("0.3.0")
    w1 = {r["id"]: r for r in _load(a.w1_observations)["records"] if r["type"] == "observation"}
    pairs = _load(a.pairs)
    rw_path = Path(a.windows) / "real_windows.json"
    rw = _load(rw_path) if rw_path.exists() else {"rows": []}
    rows_by_case = {r["case"]: r for r in rw["rows"]}
    files = sorted(Path(a.w3).glob("real_*.json")) + sorted((Path(a.windows) / "outputs").glob("*.json"))
    read = {_rel(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files + [Path(a.w1_observations), Path(a.pairs)] + ([rw_path] if rw_path.exists() else [])}
    results = []
    for p in files:
        out_doc = _load(p)
        in_p = Path(a.windows) / "inputs" / p.name
        in_doc = _load(in_p) if in_p.exists() else None
        if in_doc is not None:
            read[_rel(in_p)] = hashlib.sha256(in_p.read_bytes()).hexdigest()
        r = check_one(out_doc, in_doc, w1, pairs, rows_by_case.get(out_doc["case"]["id"][len("case_"):]))
        r["file"] = _rel(p)
        r["mc_verify_codes"] = sorted({f.code for f in check_document(out_doc).findings})
        if not a.no_blackbox:
            from .blackbox import run_validator_file
            r["validator_codes"] = sorted(run_validator_file(p)[1])
        results.append(r)
    # сводка real_windows.json: внутренняя согласованность и сверка выборки
    summ = {}
    if rw["rows"]:
        c = Counter((r["status"], r["stop_condition"]) for r in rw["rows"])
        summ["rows"] = len(rw["rows"])
        summ["by_status_from_rows"] = {f"{k[0]}/{k[1]}": v for k, v in c.items()}
        summ["by_status_declared"] = {f"{x['status']}/{x['stop_condition']}": x["windows"] for x in rw["by_status"]}
        summ["by_status_consistent"] = summ["by_status_from_rows"] == summ["by_status_declared"]
        bp = Counter((r["pair"], f"{r['status']}/{r['stop_condition']}") for r in rw["rows"])
        summ["by_pair_consistent"] = all(bp[(p, k)] == v for p, d in rw["by_pair"].items() for k, v in d.items()) and sum(bp.values()) == len(rw["rows"])
        summ["windows_declared"] = rw["windows"]
        summ["determinate_answers"] = sum(1 for r in rw["rows"] if r["answer"] is not None)
        summ["t0_before_2022"] = sum(1 for r in rw["rows"] if _shift(r["t1"], 12) < "2022-01")
        summ["price_or_cost_down"] = sum(1 for r in rw["rows"] if "down" in r["price_outcome"] or "down" in r["cost_outcome"])
        summ["sample_checked"] = sum(1 for r in results if "real_windows_row_match" in r)
        summ["sample_rows_matching"] = sum(1 for r in results if "real_windows_row_match" in r and all(x for k, x in r["real_windows_row_match"].items() if k != "output_sha256"))
        samp = [r for r in results if "real_windows_row_match" in r]
        summ["sample_by_status_mc_verify"] = dict(Counter(f"{r['status']}/{r['stop_condition']}" for r in samp))
        seed_ok = None
        try:
            ids = sorted(rows_by_case)
            rnd = random.Random(20261126)
            seed_ok = sorted(rnd.sample(ids, 40)) == sorted(r["case"] for r in samp)
        except ValueError:
            pass
        summ["sample_reproduced_by_seed_20261126_random_sample_sorted_case_ids"] = seed_ok
    # маргинальная и совместная достижимость для сочетаний цены и издержек реальных окон
    marg, _ = E.hypothesis_outcome_sets()
    joint = joint_sets_030()
    combos = Counter((tuple(sorted(r["price_outcome"])), tuple(sorted(r["cost_outcome"]))) for r in rw["rows"]) if rw["rows"] else Counter()
    att = []
    for (pr, co), n in combos.most_common():
        x = attain_price_cost(pr, co, marg, joint)
        att.append({"price": list(pr), "cost": list(co), "windows": n} | x)
    out = {
        "what": "Проверка реальных вердиктов ядра W3 (модель 0.3.0, валидатор 0.2.5)",
        "command": "python -m mc_verify.real_verdicts",
        "files_read_sha256": read,
        "checked": len(results),
        "with_problems": [r["file"] for r in results if r["problems"]],
        "rules_mismatch": [r["file"] for r in results if "validator_codes" in r and r["validator_codes"] != r["mc_verify_codes"]],
        "rules_violations_mc_verify": [r["file"] for r in results if r["mc_verify_codes"]],
        "real_windows_summary": summ,
        "attainability_marginal_vs_joint": {
            "note": "достижимость при исходах цены и издержек реальных окон: по маргинальным следствиям (как README 0.2.5 и ядро) "
                    "и по совместным исходам объявленной модели 0.3.0 (сетка 6 точек, только узлы valid()); модельная оценка",
            "combos": att,
            "windows_marginal_unattainable_joint_attainable": sum(x["windows"] for x in att if not x["marginal"] and x["joint"]),
            "windows_marginal_attainable_joint_unattainable": sum(x["windows"] for x in att if x["marginal"] and not x["joint"]),
        },
        "case_construction_remarks": CASE_CONSTRUCTION_REMARKS,
        "must_be_said_on_screen_and_at_defence": MUST_SAY,
        "received_ready": ["выходы и входы ядра W3 (реальные окна) и сводка real_windows.json", "real_pairs.json и real_case.py — спецификация построения случая (W0)",
                           "наблюдения W1 (проверены в итерации 5 против сырого файла)"],
        "recomputed_here": ["правила (mc_verify и чёрный ящик)", "наблюдения входа против W1 и товары по парам", "изменения цены и издержек (Decimal) и исходы",
                            "статус и списки по своему выводу R1–R7", "сводка real_windows.json по строкам; строки выборки — построчно",
                            "достижимость по совместным исходам модели 0.3.0 (сетка)"],
        "not_checked": ["294 окна вне выборки — только сводка по строкам real_windows.json, выходы не предъявлены",
                        "способ выбора 40 окон: зерно 20261126 названо, процедура не описана — моим random.sample не воспроизвелась",
                        "real_case.py не запускался (код W0); вход сверен с выходом по наблюдениям"],
        "results": results,
    }
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("checked", "with_problems", "rules_mismatch", "rules_violations_mc_verify")}, ensure_ascii=False))
    print(json.dumps(summ, ensure_ascii=False))
    print(json.dumps({k: v for k, v in out["attainability_marginal_vs_joint"].items() if k != "combos"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
