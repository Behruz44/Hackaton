"""W7, T-W7-2, шаг 1: ожидания для F3 (скрининг), F8 (справки) и каталога 17 пар. Пишутся ДО вызова проверяемых функций.

Не импортирует mc_mvp и пакеты mc_*. Результат — evidence/w7/mvp/expectations2/*.json и манифест с sha256.
"""
from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
from fractions import Fraction
from pathlib import Path


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _sib("w7lib")
EXP2 = L.EVID / "expectations2"
RULES_VERSION = "w7-expect-2"

DECLARED = "mc_model/real_pairs.json"
ECON_PAIRS = "mc_mvp/econ/pairs.json"
CONFIG = "mc_screen/declared.json"
W9 = "handoffs/w9/signals_1329.json"
W1_INPUT = "handoffs/w1/screen_input_1329.json"
NOTES = "mc_mvp/econ/notes.json"
SOURCES = "mc_mvp/econ/sources.json"
FORBIDDEN_RU = ["сговор", "картел", "нарушени", "незаконн", "противоправн", "злоупотреблен", "монопольно высок", "недобросовестн",
                "виновн", "преступ"]
FORBIDDEN_UZ = ["til biriktir", "kelishib", "qonunbuzar", "qonunga xilof", "monopol", "kartel", "buzil", "buzish", "aybdor", "jinoyat"]
NEG_RU = re.compile(r"\bне\b|\bнет\b|\bбез\b|\bни\b|не\s", re.I)
NEG_UZ = re.compile(r"\b(emas|yo[ʻ'’‘]q|bo[ʻ'’‘]lmaydi|emasdir|dalil emas|topilmadi)\b", re.I)


def dump(path: Path, obj) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(data)
    return L.sha256_bytes(data)


def rj(rel):
    return json.loads((L.REPO / rel).read_text(encoding="utf-8"))


def canonical(o) -> bytes:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


# ----------------------------------------------------------------------------- вход ядра из сырого файла

def series_grid(data):
    months = list(L.month_range("2021-01", "2026-10"))        # сетка: от первого до последнего месяца наблюдений набора
    def num(x):          # как в передаче W1: целое значение записано без «.0» (JSON-хеш различает 4348 и 4348.0)
        f = float(x)
        return int(f) if f == int(f) else f
    return months, {n: [None if d["vals"].get(m) is None else num(d["vals"][m]) for m in months] for n, d in data.items()}


def build_doc(family, data, start, end, raw_sha):
    """Мой вход mc_screen.input/0.1: семья пар на окне [start, end]; значения из сырого файла, 0 -> null."""
    months, grid = series_grid(data)
    i, j = months.index(start), months.index(end) + 1
    pairs = []
    for p in family:
        pairs.append({"pair_id": p["id"], "output_name": p["product"], "input_name": p["input"], "months": months[i:j],
                      "output_price": grid[p["product"]][i:j], "input_price": grid[p["input"]][i:j]})
    return {"schema": "mc_screen.input/0.1", "synthetic": False,
            "source": {"name": "siat.stat.uz, набор 1329", "ref": "https://api.siat.stat.uz/media/uploads/sdmx/sdmx_data_1329.json",
                       "sha256": "sha256:" + raw_sha, "viewed_before_declaration": True}, "pairs": pairs}


def my_stats(pair_doc, K, z, min_data):
    """SPEC раздел 5-6: пригодные месяцы, число месяцев роста/падения цены входа; причины нехватки данных."""
    lp = [None if v is None else math.log(v) for v in pair_doc["output_price"]]
    lc = [None if v is None else math.log(v) for v in pair_doc["input_price"]]
    N = len(lp)
    dp = [None] + [None if lp[t] is None or lp[t - 1] is None else lp[t] - lp[t - 1] for t in range(1, N)]
    dc = [None] + [None if lc[t] is None or lc[t - 1] is None else lc[t] - lc[t - 1] for t in range(1, N)]
    used = [t for t in range(K + 1, N) if dp[t] is not None and all(dc[t - k] is not None for k in range(K + 1))]
    up = sum(1 for t in used if dc[t] > z)
    down = sum(1 for t in used if dc[t] < -z)
    near = sum(1 for t in used if abs(abs(dc[t]) - z) < 1e-9)
    reasons = []
    if len(used) < min_data["rows"]:
        reasons.append("too_few_rows")
    if up < min_data["input_up"]:
        reasons.append("too_few_input_up")
    if down < min_data["input_down"]:
        reasons.append("too_few_input_down")
    return {"n_months": N, "n_used": len(used), "n_input_up": up, "n_input_down": down, "reasons": reasons,
            "first_used": pair_doc["months"][used[0]] if used else None, "last_used": pair_doc["months"][used[-1]] if used else None,
            "near_dead_zone": near}


def holm_rule_doc():
    return ("Холм (SPEC 9): m = размер семьи, включая пары без p; p по возрастанию (при равенстве — по позиции); для ранга j с нуля "
            "q_j = min(1, (m - j) * p_j), p_adj_j = max(q_0..q_j); без p -> null; статус: signal если p_adj <= alpha, no_signal иначе, "
            "insufficient_data если p_adj = null")


# ----------------------------------------------------------------------------- F3

WINDOWS = [("2021-01", "2026-10"), ("2022-01", "2026-10"), ("2023-01", "2025-12"), ("2021-06", "2024-05"), ("2025-01", "2026-10"),
           ("2021-01", "2023-12")]


def build_f3(data):
    cfg = rj(CONFIG)
    dec = rj(DECLARED)["pairs"]
    econ = rj(ECON_PAIRS)["pairs"]
    raw_sha = L.sha256_file(L.RAW)
    K, z, md = cfg["lag_k"], cfg["dead_zone"], cfg["min_data"]
    runs = []
    for (s, e) in WINDOWS:
        for sel in dec:
            fam = dec
            runs.append(("declared", s, e, sel, fam))
    for sel in econ:                                    # пары экономиста — на полном окне, восьмые в семье
        runs.append(("econ", "2021-01", "2026-10", {"id": sel["id"], "product": sel["product"], "input": sel["input"]}, dec + [
            {"id": sel["id"], "product": sel["product"], "input": sel["input"]}]))
    out = []
    for kind, s, e, sel, fam in runs:
        doc = build_doc(fam, data, s, e, raw_sha)
        pos = [p["id"] for p in fam].index(sel["id"])
        st = my_stats(doc["pairs"][pos], K, z, md)
        out.append({"kind": kind, "start": s, "end": e, "pair_id": sel["id"], "product": sel["product"], "input": sel["input"],
                    "family_ids": [p["id"] for p in fam], "family_size": len(fam), "input_sha256": "sha256:" + L.sha256_bytes(canonical(doc)),
                    "stats": st,
                    "member_stats": {p["pair_id"]: my_stats(p, K, z, md) for p in doc["pairs"]}})
    w9 = rj(W9)
    return {"config": {"lag_k": K, "dead_zone": z, "min_data": md, "alpha": cfg["family"]["alpha"], "method": cfg["family"]["method"]},
            "runs": out, "holm_rule": holm_rule_doc(), "raw_sha256": raw_sha,
            "w9_recorded": {"input_sha256": w9["input_sha256"], "content_hash": w9["content_hash"], "family": w9["family"],
                            "signals": [{"pair_id": s["pair_id"], "status": s["status"], "p_value": s["p_value"], "p_adjusted": s["p_adjusted"],
                                         "cpt_up": s["cpt_up"], "cpt_down": s["cpt_down"], "asymmetry": s["asymmetry"],
                                         "n_months_used": s["n_months_used"], "n_input_up": s["n_input_up"], "n_input_down": s["n_input_down"],
                                         "lag_k": s["lag_k"]} for s in w9["signals"]]},
            "w1_input_sha256": "sha256:" + L.sha256_file(L.REPO / W1_INPUT),
            "w1_input_canonical_sha256": "sha256:" + L.sha256_bytes(canonical(rj(W1_INPUT))),
            "refusals": [
                {"id": "unknown_input", "args": ["нет_такого", "bread_first", "2021-01", "2026-10"], "code": "unknown_series"},
                {"id": "unknown_output", "args": ["flour_first", "нет_такого", "2021-01", "2026-10"], "code": "unknown_series"},
                {"id": "same_series", "args": ["flour_first", "flour_first", "2021-01", "2026-10"], "code": "same_series"},
                {"id": "reversed", "args": ["flour_first", "bread_first", "2026-10", "2021-01"], "code": "window_reversed"},
                {"id": "bad_month", "args": ["flour_first", "bread_first", "2021-13", "2026-10"], "code": "bad_month"},
                {"id": "bad_month_text", "args": ["flour_first", "bread_first", "январь 2021", "2026-10"], "code": "bad_month"},
                {"id": "before_snapshot", "args": ["flour_first", "bread_first", "2020-06", "2026-10"], "code": "window_outside_snapshot"},
                {"id": "after_snapshot", "args": ["flour_first", "bread_first", "2021-01", "2026-12"], "code": "window_outside_snapshot"},
                {"id": "pair_not_admissible", "args": ["bread_first", "flour_first", "2021-01", "2026-10"], "code": "pair_not_admissible"},
                {"id": "not_text", "args": [None, "bread_first", "2021-01", "2026-10"], "code": "bad_argument"},
                {"id": "too_short", "args": ["flour_first", "bread_first", "2021-01", "2021-12"], "code": "insufficient_data"},
            ]}


# ----------------------------------------------------------------------------- каталог 17 пар

def build_pairs17(data):
    dec = rj(DECLARED)["pairs"]
    econ = rj(ECON_PAIRS)
    rejected = [(r["product"], r["input"]) for r in econ["rejected"]]
    pairs = [{"id": p["id"], "product": p["product"], "input": p["input"], "origin": "mc_model/real_pairs.json"} for p in dec] + \
            [{"id": p["id"], "product": p["product"], "input": p["input"], "origin": ECON_PAIRS} for p in econ["pairs"]]
    from_units = lambda n: "сум/л" if "(1 литр)" in n else ("сум/10 шт" if "(10 штук)" in n else "сум/кг")  # noqa: E731
    out = []
    for p in pairs:
        both = p["product"] in data and p["input"] in data
        row = dict(p)
        row["both_in_raw"] = both
        if both:
            row["unit_product"], row["unit_input"] = from_units(p["product"]), from_units(p["input"])
            row["months_product"] = sum(v is not None for v in data[p["product"]]["vals"].values())
            row["months_input"] = sum(v is not None for v in data[p["input"]]["vals"].values())
        out.append(row)
    return {"pairs": out, "expected_total": 17, "n_declared": len(dec), "n_econ": len(econ["pairs"]), "rejected_not_in_catalog": rejected,
            "rule": ["всего 17 = 7 объявленных + 10 пар экономиста", "id уникальны", "оба ряда пары есть в сыром файле, ряды разные",
                     "origin: real_pairs.json у 7, econ/pairs.json у 10 (пара экономиста помечена источником)",
                     "ни одна пара из rejected не в каталоге", "единицы — по правилу из названия (как в T-W7-1)"]}


# ----------------------------------------------------------------------------- F8: утверждения

def collect_claims():
    notes, srcs, pairs = rj(NOTES), rj(SOURCES)["sources"], rj(ECON_PAIRS)
    seen, items = {}, []

    def add(where, ru, sources, kind):
        key = (ru, tuple(sources))
        if key in seen:
            seen[key]["where"].append(where)
            return
        it = {"id": f"C{len(items) + 1:03d}", "kind": kind, "ru": ru, "sources": list(sources), "where": [where]}
        seen[key] = it
        items.append(it)

    for b, cl in notes["blocks"].items():
        for c in cl:
            if c["sources"]:
                add(f"block:{b}", c["ru"], c["sources"], c["kind"])
    for pid, n in notes["notes"].items():
        for sec, spec in n["sections"].items():
            for c in spec["claims"]:
                if c["sources"]:
                    add(f"{pid}:{sec}", c["ru"], c["sources"], c["kind"])
    for p in pairs["pairs"]:
        add(f"{p['id']}:mechanism", p["mechanism_ru"], p["sources"], "mechanism")
        refs = re.findall(r"\((S[0-9]{2})\)", p["caveats_ru"])
        if refs:
            add(f"{p['id']}:caveats", p["caveats_ru"], list(dict.fromkeys(refs)), "caveat_with_ref")
    for r in pairs["rejected"]:
        if r.get("sources"):
            add("rejected", r["reason_ru"], r["sources"], "rejected_reason")
    by_src = {}
    for it in items:
        for s in it["sources"]:
            by_src.setdefault(s, []).append(it["id"])
    return {"claims": items, "by_source": by_src, "n_claims": len(items), "n_sources_used": len(by_src), "n_sources_registry": len(srcs),
            "sources_registry_ids": sorted(srcs),
            "unused_sources": sorted(set(srcs) - set(by_src)),
            "note": "Утверждение «по источнику» = запись kind fact (и механизмы/оговорки новых пар) с непустым списком sources; "
                    "проверка — по странице каждого источника из списка, WebFetch (пересказ)."}


def build_f8():
    return {"claims": collect_claims(),
            "forbidden_ru": FORBIDDEN_RU, "forbidden_uz": FORBIDDEN_UZ,
            "forbidden_rule": "вхождение запрещённого слова в текст справки (RU, UZ) выводится списком; отрицание/оговорка в том же предложении "
                              "(не, нет, без, emas, yo'q, topilmadi) — оговорка; иначе — утверждение, требующее разбора вручную; "
                              "источник S32 — текст закона: описание определения закона не утверждение о нарушении",
            "pair_ids_expected": [p["id"] for p in rj(DECLARED)["pairs"]] + [p["id"] for p in rj(ECON_PAIRS)["pairs"]],
            "sections_full": ["market", "transmission", "why_proxy", "direct_cost_data", "alt_explanations"]}


def main() -> int:
    _, data, _ = L.load_raw()
    files = {"f3.json": build_f3(data), "pairs17.json": build_pairs17(data), "f8.json": build_f8()}
    shas = {k: dump(EXP2 / k, v) for k, v in files.items()}
    forbidden = sorted(m for m in sys.modules if m == "mc_mvp" or m.startswith("mc_"))
    assert not forbidden, forbidden
    dump(EXP2 / "manifest.json", {"rules_version": RULES_VERSION, "raw_sha256": L.sha256_file(L.RAW), "files": shas, "mc_modules_loaded": forbidden})
    print(json.dumps(shas, indent=1))
    print("F3 прогонов:", len(files["f3.json"]["runs"]), "утверждений F8:", files["f8.json"]["claims"]["n_claims"],
          "источников используется/в реестре:", files["f8.json"]["claims"]["n_sources_used"], files["f8.json"]["claims"]["n_sources_registry"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
