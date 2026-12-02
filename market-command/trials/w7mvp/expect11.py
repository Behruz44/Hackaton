"""W7, T-W7-11: ожидания для 20 формулировок утверждений (ru/uz). Источник только сам текст (не ответ системы).
Правила чтения: период A = конец (текущий месяц), период B = начало (база); «подорожал/вырос/oshdi» = up, «подешевел/снизилась/kamaydi» = down,
«не изменилась» = same. Товар: название из каталога по смыслу слова; товар вне каталога (бананы) = absent."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP11 = HERE.parent.parent / "evidence" / "w7" / "mvp" / "expectations11"
LINK = {"period_a": "2026-10", "period_b": "2026-09"}  # как у кнопки «Проверить утверждение по этой паре»


def C(cid, lang, text, product, a, b, direction, mag, unit, kind):
    f = {"product": product, "direction": direction}
    if a:
        f["period_a"], f["period_b"] = a, b
    if mag is not None:
        f["magnitude"], f["unit"] = mag, unit
    return {"id": cid, "lang": lang, "text": text, "kind": kind, "fields": f}


def cases():
    A = "absent"
    return [
        C("C01", "ru", "Цена картофеля с марта 2024 по март 2025 выросла на 12%.", "Картофель", "2025-03", "2024-03", "up", 12, "percent", "months_words_range"),
        C("C02", "ru", "Цена на говядину в апреле 2025 года снизилась на 3,5% по сравнению с апрелем 2024 года.", "Говядина", "2025-04", "2024-04", "down", 3.5, "percent", "months_words_vs"),
        C("C03", "ru", "Сахар в 2025-06 подорожал на 8% по сравнению с 2025-05.", "Сахар песок", "2025-06", "2025-05", "up", 8, "percent", "iso_vs"),
        C("C04", "ru", "Яйца в 03.2025 стали дороже на 6% чем в 03.2024.", "Яйца (10 штук)", "2025-03", "2024-03", "up", 6, "percent", "mm_yyyy_vs"),
        C("C05", "ru", "Цена на помидоры выросла на 15%.", "Помидоры", None, None, "up", 15, "percent", "no_periods"),
        C("C06", "ru", "Цена бананов в октябре 2025 года выросла на 5% по сравнению с сентябрём 2025 года.", A, "2025-10", "2025-09", "up", 5, "percent", "not_in_catalog"),
        C("C07", "ru", "Морковь в июле 2025 года подешевела на 7% по сравнению с июлем 2024 года.", "Морковь", "2025-07", "2024-07", "down", 7, "percent", "negative"),
        C("C08", "ru", "Лук с января 2025 по декабрь 2025 подорожал на 20%.", "Лук репчатый", "2025-12", "2025-01", "up", 20, "percent", "months_words_range"),
        C("C09", "ru", "Цена масла подсолнечного с 2024-03 по 2025-03 выросла на 9%.", "Масло подсолнечное (1 литр)", "2025-03", "2024-03", "up", 9, "percent", "iso_range"),
        C("C10", "ru", "Яблоки с 03.2024 по 03.2025 подорожали на 11%.", "Яблоки", "2025-03", "2024-03", "up", 11, "percent", "mm_yyyy_range"),
        C("C11", "ru", "Цена капусты снизилась на 4%.", "Капуста", None, None, "down", 4, "percent", "no_periods_negative"),
        C("C12", "ru", "Цена на молоко в мае 2025 года не изменилась по сравнению с маем 2024 года.", "Молоко свежее (1 литр)", "2025-05", "2024-05", "same", None, None, "same"),
        C("C13", "ru", "Цена огурцов в июне 2025 года выросла на 1200 сум по сравнению с маем 2025 года.", "Огурцы", "2025-06", "2025-05", "up", 1200, "absolute", "absolute"),
        C("C14", "uz", "Kartoshka narxi 2024-yil martdan 2025-yil martgacha 12 foizga oshdi.", "Картофель", "2025-03", "2024-03", "up", 12, "percent", "uz_dan_gacha_words"),
        C("C15", "uz", "Sut narxi mart 2024 dan mart 2025 gacha 5 foizga kamaydi.", "Молоко свежее (1 литр)", "2025-03", "2024-03", "down", 5, "percent", "uz_dan_gacha_negative"),
        C("C16", "uz", "Shakar narxi 2024-03 dan 2025-03 gacha 8 foizga oshdi.", "Сахар песок", "2025-03", "2024-03", "up", 8, "percent", "uz_iso"),
        C("C17", "uz", "Tuxum narxi 03.2024 dan 03.2025 gacha 6 foizga kamaydi.", "Яйца (10 штук)", "2025-03", "2024-03", "down", 6, "percent", "uz_mm_yyyy"),
        C("C18", "uz", "Piyoz narxi 10 foizga oshdi.", "Лук репчатый", None, None, "up", 10, "percent", "uz_no_periods"),
        C("C19", "uz", "Banan narxi 2025-yil iyundan 2025-yil sentabrgacha 4 foizga oshdi.", A, "2025-09", "2025-06", "up", 4, "percent", "uz_not_in_catalog"),
        C("C20", "uz", "Sabzi narxi 2025-yil yanvardan 2025-yil iyungacha 3 foizga kamaydi.", "Морковь", "2025-06", "2025-01", "down", 3, "percent", "uz_negative"),
    ]


def build():
    cs = cases()
    for c in cs:
        f = c["fields"]
        # переход со страницы пары: периоды текста сильнее ссылки; без периодов в тексте берутся из ссылки
        c["via_link_fields"] = dict(f) if "period_a" in f else {**f, **LINK}
        c["unparsed_direct"] = [k for k in ("product", "period_a", "period_b", "direction", "magnitude", "unit") if k not in f or f[k] == "absent"]
    return {"link_periods": LINK, "cases": cs}


def main():
    EXP11.mkdir(parents=True, exist_ok=True)
    e = build()
    txt = json.dumps(e, sort_keys=True, ensure_ascii=False, indent=1) + "\n"
    (EXP11 / "e11.json").write_text(txt, encoding="utf-8")
    man = {"files": {"e11.json": hashlib.sha256(txt.encode()).hexdigest()}, "n_cases": len(e["cases"])}
    (EXP11 / "manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(man)


if __name__ == "__main__":
    main()
