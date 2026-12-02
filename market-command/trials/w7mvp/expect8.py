"""W7, T-W7-8, шаг 1: ожидания для дела F7 в интерфейсе (w.fn=case, выгрузки /case.html и /case.json) и ввода утверждения текстом (w.c.text).
Пишутся ДО кода T-UI-2 и T-UI-3 (до слияния) и до любого обращения к интерфейсу.

Не импортирует mc_mvp, mc_demo и пакеты mc_*. Числа — мой пересчёт из сырого файла и мои ожидания T-W7-4/T-W7-5 (expectations4, expectations5).
Имена параметров интерфейса, которых я ещё не видел (w.c.text и шаги дела), в ожиданиях не фиксируются: подставляются при прогоне по странице; изменения
этой привязки записываются приложением.
"""
from __future__ import annotations

import importlib.util
import json
import math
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
EXP8 = L.EVID / "expectations8"
RU_UP = "В октябре 2026 цены на {x} выросли {q} на {m}% по сравнению с сентябрем 2026."
RU_DOWN = "В октябре 2026 цены на {x} снизились {q} на {m}% по сравнению с сентябрем 2026."
UZ_UP = "2026-yil oktyabrda {x} narxi 2026-yil sentyabrga nisbatan {q}{m}% oshdi."
UZ_DOWN = "2026-yil oktyabrda {x} narxi 2026-yil sentyabrga nisbatan {q}{m}% kamaydi."
PRODUCTS = [("Картофель", "картофель", "kartoshka"), ("Лук репчатый", "лук", "piyoz"), ("Рис", "рис", "guruch"), ("Сахар песок", "сахар", "shakar"),
            ("Яйца (10 штук)", "яйца", "tuxum"), ("Говядина", "говядину", None), ("Помидоры", "помидоры", "pomidor"), ("Яблоки", "яблоки", "olma")]


def jnum(f: Fraction):
    return {"fraction": f"{f.numerator}/{f.denominator}", "float": float(f)}


def verdict(x: Fraction, direction, qual, m):
    signed = x if direction == "up" else -x
    ok = signed >= m if qual == "at_least" else signed <= m
    return "supported" if ok else "refuted"


def build():
    meta, data, order = L.load_raw()
    e5 = json.loads((L.EVID / "expectations5/e2e.json").read_text(encoding="utf-8"))
    s1 = next(s for s in e5["screens"] if s["label"] == "S1_bread_full")
    i1 = next(i for i in e5["invs"] if i["label"] == "I1_bread_12m_end_2026-10")
    k1 = next(k for k in e5["claims"] if k["label"] == "K1_bread_example")
    entered = {"volume": [1200.0, 1100.0], "margin": [0.2, 0.3]}
    chain = {
        "steps": [{"n": 1, "function": "F3", "page": "w.fn=screen, пара bread_flour1, окно 2021-01..2026-10", "expected": {k: s1[k] for k in ("n_months", "family_size", "stats", "w9_recorded_full_window", "pair_id", "start", "end")}},
                  {"n": 2, "function": "F4", "page": "w.fn=inv, пара bread_flour1, окно 12 месяцев, конец 2026-10, введены volume и margin", "expected": {
                      "window": {k: i1[k] for k in ("start", "end", "len", "pair_id")}, "prices": i1["expected"], "entered": entered,
                      "entered_changes": {"volume_pct": jnum(Fraction(1100 - 1200, 1200) * 100), "margin_abs": jnum(Fraction(3, 10) - Fraction(2, 10)),
                                          "rule": "процент = (v1 - v0) / v0 * 100; доля маржи — разность долей (как в D10 T-W7-4: объём -8.3333..., маржа 0.1)"}}},
                  {"n": 3, "function": "F5", "page": "w.fn=claim, пример K1: хлеб, октябрь к сентябрю 2026, +0.15% около", "expected": {"form": k1["form"], **k1["expected"]}}],
        "journal_order": ["F3", "F4", "F5"],
        "rules": {
            "E1_case_json": "выгрузка /case.json: ровно 3 шага в порядке F3, F4, F5; ключевые числа шагов = эти ожидания (число месяцев, пригодные, W9 p/p с Холмом для F3; цены t0/t1 и проценты товара и входа и введённые числа, entered_changes для F4; пересчёт 0.15484960818356716 и вердикт для F5)",
            "E2_hashes": "content_hash каждого шага в /case.json равен content_hash, который показан на странице этого шага (мой разбор страницы); один и тот же шаг не меняет хеш при повторном построении дела",
            "E3_html_json_equal": "числа и хеши в /case.html = в /case.json (по моему разбору разметки; R5 из T-W7-4: format(value, '.10g'))",
            "E4_html_rules": "R8 (нет script, iframe, object, embed, img, link, form, on*, внешних адресов), R9 (экранирование), R12 (строка о неправовой квалификации сверху и снизу), R10 (повторный запрос даёт те же байты)",
            "E5_provenance": "R7: sha256 входов-файлов репозитория в provenance = sha256 файлов на диске (мой подсчёт); сырой файл не берётся в дело",
            "E6_whitelist": "неизвестный параметр, шаг вне журнала, повтор шага, 0 шагов -> 400/404 без эха значения; адреса выгрузки только из журнала этого сервера",
            "E7_links": "на страницах F3, F4, F5, F6 есть ссылка «Добавить в дело»; с каталога есть переход в обзор; F4 -> «Проверить утверждение по этой паре» открывает форму F5 с товаром и периодами окна",
            "E8_entered_changes": "если ядро F4 отказывает (not_expressible), страница показывает введённые числа и изменения: объём -8.3333 %, маржа 0.1 (числа специалиста видны); если не отказывает — числа введённых данных видны в исходах",
            "E9_server": "сервер запускается со своим журналом (без --no-journal), порт свободный, останавливается скриптом, журнал во временный каталог"},
    }
    texts = []
    for ru_name, ru_w, uz_w in PRODUCTS:
        vals = data[ru_name]["vals"]
        a, b = vals.get("2026-10"), vals.get("2026-09")
        if a is None or b is None:
            continue
        x = (a - b) / b * 100
        direction = "up" if x >= 0 else "down"
        ax = abs(x)
        f = math.floor(ax)
        variants = [("at_least", max(1, f)), ("at_least", f + 2), ("at_most", f + 2)]
        for lang, up_t, dn_t, w in (("ru", RU_UP, RU_DOWN, ru_w), ("uz", UZ_UP, UZ_DOWN, uz_w)):
            if w is None:
                continue
            for qual, m in variants:
                if lang == "ru":
                    q = "не менее чем" if qual == "at_least" else "не более чем"
                    text = (up_t if direction == "up" else dn_t).format(x=w, q=q, m=m)
                else:
                    q = "kamida " if qual == "at_least" else "ko'pi bilan "
                    text = (up_t if direction == "up" else dn_t).format(x=w, q=q, m=m)
                texts.append({"id": f"{lang}-{w}-{qual}-{m}", "lang": lang, "text": text,
                              "fields": {"product": ru_name, "period_a": "2026-10", "period_b": "2026-09", "direction": direction, "magnitude": m, "unit": "percent", "qualifier": qual},
                              "expected": {"recomputed": jnum(x), "verdict": verdict(x, direction, qual, m)}})
            opp = "down" if direction == "up" else "up"
            m = 1
            text = (RU_UP if opp == "up" else RU_DOWN).format(x=w, q="не менее чем", m=m) if lang == "ru" else (UZ_UP if opp == "up" else UZ_DOWN).format(x=w, q="kamida ", m=m)
            texts.append({"id": f"{lang}-{w}-wrong_direction", "lang": lang, "text": text,
                          "fields": {"product": ru_name, "period_a": "2026-10", "period_b": "2026-09", "direction": opp, "magnitude": m, "unit": "percent", "qualifier": "at_least"},
                          "expected": {"recomputed": jnum(x), "verdict": verdict(x, opp, "at_least", m)}})
    special = [
        {"id": "ru-no-product", "text": "В октябре 2026 цены выросли на 3% по сравнению с сентябрем 2026.", "expect": {"product_in_fields": False, "verdict": None}},
        {"id": "ru-ambiguous-flour", "text": "В октябре 2026 мука подорожала на 3% по сравнению с сентябрем 2026.", "expect": {"product_in_fields": False, "verdict": None}},
        {"id": "ru-unknown-product", "text": "В октябре 2026 цены на авокадо выросли на 3% по сравнению с сентябрем 2026.", "expect": {"product_in_fields": False, "verdict": None}},
        {"id": "uz-unknown-product", "text": "2026-yil oktyabrda avokado narxi 2026-yil sentyabrga nisbatan 3% oshdi.", "expect": {"product_in_fields": False, "verdict": None}},
        {"id": "ru-no-period", "text": "Цены на картофель выросли на 3%.", "expect": {"period_unparsed": True, "verdict": None}},
        {"id": "hostile-script-ru", "text": "В октябре 2026 цены на <script>alert(1)</script> картофель выросли на 3% по сравнению с сентябрем 2026.", "expect": {"escaped": True}},
        {"id": "hostile-attr-uz", "text": "2026-yil oktyabrda \"><img src=x onerror=alert(1)> kartoshka narxi 2026-yil sentyabrga nisbatan 3% oshdi.", "expect": {"escaped": True}},
        {"id": "hostile-html-entity", "text": "&lt;b&gt; картофель {{7*7}} ${7*7} %s 2026-10", "expect": {"escaped": True}},
        {"id": "len-500", "text": ("Цены на картофель выросли на 3%. " * 20)[:500], "expect": {"http": 200}},
        {"id": "len-501", "text": ("Цены на картофель выросли на 3%. " * 20)[:501], "expect": {"http": 400}},
        {"id": "len-5000", "text": "а" * 5000, "expect": {"http": 400}},
        {"id": "empty", "text": "", "expect": {"no_error_page": True}},
        {"id": "nul-and-controls", "text": "картофель\x00\x07 2026-10", "expect": {"http_in": [200, 400]}},
    ]
    return {"rules_version": "w7-expect-8", "chain": chain, "texts": texts, "special_texts": special,
            "text_rules": {
                "T1_fields": "после ввода текста поля формы на странице = мои поля (product, period_a, period_b, direction, magnitude, unit, qualifier); неразобранные поля помечены, а не угаданы",
                "T2_verdict": "если форма разобрана полностью и проверка выполнена: пересчёт на странице = мой процент (A к B), вердикт = мой (at_least: signed >= m; at_most: signed <= m; signed = x для up, -x для down)",
                "T3_no_guess": "при отсутствии товара, неоднозначном товаре (мука без сорта), неизвестном товаре, отсутствии периода: поле помечено неразобранным, вердикта нет",
                "T4_escape": "враждебный текст попадает на страницу только как текст (R9): нет новых элементов и атрибутов, сырого script, onerror, img",
                "T5_limits": "500 знаков принимается; 501 и больше -> 400 без эха текста; пустой текст — без страницы ошибки сервера (код 200 с пустой формой или 400)",
                "T6_param_binding": "имя параметра текста (w.c.text), язык и подсветка фрагментов берутся со страницы формы при прогоне; расхождение с моим предположением — приложение до повторного прогона"},
            "sources": {"expectations5_manifest": L.sha256_file(L.EVID / "expectations5/manifest.json"), "expectations4_manifest": L.sha256_file(L.EVID / "expectations4/manifest.json"), "raw_sha256": L.sha256_file(L.RAW)}}


def main():
    EXP8.mkdir(parents=True, exist_ok=True)
    doc = build()
    p = EXP8 / "e8.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    man = {"files": {"e8.json": L.sha256_file(p)}, "generator_sha256": L.sha256_file(Path(__file__)), "raw_sha256": L.sha256_file(L.RAW),
           "mc_modules_loaded": sorted(m for m in sys.modules if m.startswith("mc_")), "counts": {"texts": len(doc["texts"]), "special": len(doc["special_texts"])}}
    (EXP8 / "manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(man["counts"], man["mc_modules_loaded"])
    print([(t["id"], t["expected"]["verdict"]) for t in doc["texts"]][:10])


if __name__ == "__main__":
    main()
