"""W7, T-W7-5, шаг 1: ожидания для сквозного сценария через интерфейс (страницы сервера). Пишутся ДО обращения к серверу.

Не импортирует mc_mvp, mc_demo и пакеты mc_*. Числа ожиданий — мой пересчёт из сырого файла (и из файлов evidence для страницы
«Качество и границы»); значения функций продукта в ожидания не попадают. Результат — evidence/w7/mvp/expectations5/*.json и манифест.

Сценарий специалиста: каталог -> скрининг пары (три пары, разные окна, одно окно короткое: отказ по нехватке данных) ->
расследование той же пары и того же конца окна -> проверка утверждения (пять утверждений) -> «Качество и границы».
Окна расследования допускают длину 3, 6, 12, 24 месяца; скрининг требует не менее 36 пригодных месяцев, поэтому «то же окно»
у верного скрининга — тот же конец окна; у короткого (24 месяца) окно совпадает полностью.
"""
from __future__ import annotations

import importlib.util
import json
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
X2 = _sib("expect2")
X3 = _sib("expect3")
EXP5 = L.EVID / "expectations5"
RULES_VERSION = "w7-expect-5"

UNITS = lambda n: "сум/л" if "(1 литр)" in n else ("сум/10 шт" if "(10 штук)" in n else "сум/кг")  # noqa: E731


def jnum(f: Fraction):
    return {"fraction": f"{f.numerator}/{f.denominator}", "float": float(f)}


def catalog_rows(data):
    rows = {}
    months = list(L.month_range("2021-01", "2026-10"))
    for name, d in data.items():
        have = [m for m in months if d["vals"].get(m) is not None]
        inside = [m for m in L.month_range(have[0], have[-1]) if d["vals"].get(m) is None] if have else []
        rows[name] = {"unit": UNITS(name), "first": have[0] if have else None, "last": have[-1] if have else None, "n_obs": len(have),
                      "missing_inside": len(inside)}
    return rows


def span_months(a, b):
    return len(list(L.month_range(a, b)))


def build():
    meta, data, order = L.load_raw()
    cfg = X2.rj(X2.CONFIG)
    dec = X2.rj(X2.DECLARED)["pairs"]
    econ = X2.rj(X2.ECON_PAIRS)["pairs"]
    allp = {p["id"]: p for p in dec + econ}
    raw_sha = L.sha256_file(L.RAW)
    K, z, md = cfg["lag_k"], cfg["dead_zone"], cfg["min_data"]
    w9 = X2.rj(X2.W9)
    w9s = {s["pair_id"]: s for s in w9["signals"]}

    screens = []
    for label, pid, s, e in (("S1_bread_full", "bread_flour1", "2021-01", "2026-10"), ("S2_poultry_48m", "poultry_feed", "2022-01", "2025-12"),
                             ("S3_econ_feed_corn_full", "feed_corn", "2021-01", "2026-10"), ("S4_bread_short_24m", "bread_flour1", "2024-10", "2026-10")):
        sel = allp[pid]
        fam = dec if any(p["id"] == pid for p in dec) else dec + [sel]
        doc = X2.build_doc(fam, data, s, e, raw_sha)
        pos = [p["id"] for p in fam].index(pid)
        st = X2.my_stats(doc["pairs"][pos], K, z, md)
        full = (s, e) == ("2021-01", "2026-10") and any(p["id"] == pid for p in dec)
        rec = None
        if full:
            r = w9s[pid]
            rec = {k: r[k] for k in ("status", "p_value", "p_adjusted", "cpt_up", "cpt_down", "asymmetry", "n_months_used", "n_input_up", "n_input_down", "lag_k")}
        screens.append({"label": label, "pair_id": pid, "input": sel["input"], "output": sel["product"], "start": s, "end": e,
                        "n_months": span_months(s, e), "family_ids": [p["id"] for p in fam], "family_size": len(fam),
                        "stats": st, "insufficient": bool(st["reasons"]), "w9_recorded_full_window": rec,
                        "config": {"lag_k": K, "dead_zone": z, "min_data": md, "bootstrap": cfg["bootstrap"], "alpha": cfg["family"]["alpha"]}})
    invs = []
    for label, pid, ln, end in (("I1_bread_12m_end_2026-10", "bread_flour1", 12, "2026-10"), ("I2_poultry_24m_end_2025-12", "poultry_feed", 24, "2025-12"),
                                ("I3_corn_6m_end_2026-10", "feed_corn", 6, "2026-10"), ("I4_bread_24m_same_window_as_S4", "bread_flour1", 24, "2026-10")):
        sel = allp[pid]
        start = X3.shift(end, ln)
        e = X3.expected_window(data, {"product": sel["product"], "input": sel["input"]}, start, end)
        invs.append({"label": label, "pair_id": pid, "len": ln, "end": end, "start": start, "product": sel["product"], "input": sel["input"],
                     "expected": X3.ser_window(e), "plan": {"budget": 7, "spent": 2, "remaining": 5, "dead_zone": 1, "noise_halfwidth": 1},
                     "same_window_as_screen": "S4_bread_short_24m" if label.startswith("I4") else None})
    # утверждения: период A — первый месяц, B — второй (A к B), изменение = (A - B) / B * 100
    def pct(name, a, b):
        va, vb = data[name]["vals"].get(a), data[name]["vals"].get(b)
        return None if va is None or vb is None else (va - vb) / vb * 100

    claims = []

    def add(label, name, a, b, direction, mag, qual, tol, ex=None):
        x = pct(name, a, b)
        if x is None:
            exp = {"verdict": "non_identifiable", "recomputed": None}
        else:
            signed = x if direction == "up" else -x
            if qual == "about":
                ok = abs(signed - mag) <= tol
            elif qual == "at_least":
                ok = signed >= mag
            else:
                ok = signed <= mag
            exp = {"verdict": "supported" if ok else "refuted", "recomputed": jnum(x), "signed_change": float(signed)}
        claims.append({"label": label, "example": ex, "form": {"product": name, "period_a": a, "period_b": b, "direction": direction, "magnitude": mag,
                                                               "unit": "percent", "qualifier": qual, "tolerance": tol}, "expected": exp})
    add("K1_bread_example", "Хлеб пшеничный из муки 1-го сорта", "2026-10", "2026-09", "up", 0.15, "about", 0.01, "supported")
    add("K2_potato_example", "Картофель", "2026-10", "2026-09", "up", 10, "at_least", 0, "refuted")
    add("K3_watermelon_gap_example", "Арбуз", "2026-03", "2026-02", "down", 4, "about", 0.05, "non_identifiable")
    xf = pct("Мука пшеничная первого сорта", "2025-10", "2024-10")
    add("K4_flour_year_about", "Мука пшеничная первого сорта", "2025-10", "2024-10", "up", round(float(xf), 1), "about", 0.5)
    xe = pct("Яйца (10 штук)", "2026-06", "2026-05")
    add("K5_eggs_wrong_threshold", "Яйца (10 штук)", "2026-06", "2026-05", "down" if xe < 0 else "up", round(abs(float(xe)) + 20, 1), "at_least", 0)
    xb = pct("Говядина", "2026-10", "2026-09")
    add("K6_beef_at_most", "Говядина", "2026-10", "2026-09", "up", round(abs(float(xb)) + 15, 1), "at_most", 0)
    hostile_urls = [
        "/view/workbench?w.fn=<script>alert(1)</script>", "/view/workbench?w.pair=%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E",
        "/view/workbench?w.fn=inv&w.end=%22%3E%3Csvg%2Fonload%3Dalert(1)%3E", "/view/workbench?w.fn=claim&w.c.product=%3Cscript%3Ealert(1)%3C%2Fscript%3E",
        "/view/workbench?w.fn=claim&w.c.magnitude=%3Cb%3E5", "/view/workbench?w.fn=screen&w.in=%27%3E%3Cscript%3E&w.out=bread_first",
        "/view/workbench?w.fn=inv&w.volume=1&w.volume0=%3Cscript%3E&w.volume1=1", "/view/nonexistent", "/origin?set=%3Cscript%3E&id=x",
        "/view/workbench?" + "a" * 5000]
    return {"rules_version": RULES_VERSION, "catalog": catalog_rows(data), "catalog_size": len(data), "screens": screens, "invs": invs,
            "claims": claims, "hostile_urls": hostile_urls,
            "limits": {"files": {"d": "evidence/w2/final_decision_1_0.json", "r": "evidence/w2/final_report_1_0.json", "q": "evidence/w2/open_large_core_0_4_0.json"},
                       "rule": "каждое число страницы с источником json:<ключ>:<путь> равно значению по этому пути в файле evidence (мой разбор файла); доли: value = numerator / denominator"},
            "rules": {
                "P1_catalog": "42 ряда; для каждого: единица, первый и последний месяц с ценой, число наблюдений, пропуски внутри = мой пересчёт из сырого файла (ведущие и хвостовые нули не пропуски)",
                "P2_screen": "n_months окна, пригодные месяцы, месяцы роста и падения цены входа = мой пересчёт (K=3, мёртвая зона 0.005); lag_k, минимумы данных, повторы бутстрепа = объявленная конфигурация mc_screen/declared.json; "
                             "при нехватке данных p на странице нет; размер семьи 7 (8 у пары экономиста); арифметика Холма по показанным p (m включает пары без p); на полном окне у 7 объявленных пар p, p с Холмом, CPT, асимметрия = записи W9 (не пересчитано мной)",
                "P3_inv": "цены t0/t1 товара и входа = сырой файл; изменение в процентах = (v1-v0)/v0*100; исходы по правилу d = e = 1 п.п. (как в T-W7-3); бюджет 7, потрачено 2, остаток 5; окно I4 совпадает с S4",
                "P4_claim": "число пересчёта на странице = мой процент (A к B); вердикт страницы (текст) = мой по правилу: about |signed - m| <= tol; at_least signed >= m; at_most signed <= m; нет данных -> нет числа пересчёта и вердикт «определённый вердикт невозможен»",
                "P5_limits": "числа страницы «Качество и границы» = файлы evidence; арифметика долей",
                "P6_hostile": "враждебный адрес даёт 400 или 404; в ответе нет сырых тегов script/img/svg и нет эха значения параметра",
                "P7_server": "сервер поднят на свободном порту с --no-journal --quiet и остановлен скриптом"},
            "display": "число на странице = float(мой пересчёт) с допуском половина последнего показанного знака; запятая — десятичный знак, «≈» — округление, «−» — минус"}


def main():
    EXP5.mkdir(parents=True, exist_ok=True)
    doc = build()
    p = EXP5 / "e2e.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = {"rules_version": RULES_VERSION, "raw_sha256": L.sha256_file(L.RAW), "files": {"e2e.json": L.sha256_file(p)},
           "mc_modules_loaded": sorted(m for m in sys.modules if m.startswith("mc_"))}
    (EXP5 / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("рядов:", doc["catalog_size"], "скринингов:", len(doc["screens"]), "расследований:", len(doc["invs"]), "утверждений:", len(doc["claims"]), "адресов:", len(doc["hostile_urls"]))
    print("verdicts:", [(c["label"], c["expected"]["verdict"]) for c in doc["claims"]])
    print("screen insufficient:", [(s["label"], s["insufficient"], s["stats"]["reasons"]) for s in doc["screens"]])
    print("mc_* загружено:", man["mc_modules_loaded"]); print(json.dumps(man["files"], indent=1))


if __name__ == "__main__":
    main()
