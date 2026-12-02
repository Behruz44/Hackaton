"""W7, T-W7-5: поправки к ожиданиям после первого прогона (results5_first_run.json). Записаны ДО повторного прогона и закоммичены.

Первый прогон показал, что часть моих ожиданий неверно описывала интерфейс; это ошибки ожиданий, не дефекты продукта. Исходные ожидания
(expectations5/e2e.json) не менялись; поправки — отдельный файл addendum.json со ссылкой на причину каждой."""
from __future__ import annotations

import importlib.util
import json
import sys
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
X = _sib("expect5")
X2 = _sib("expect2")


def build():
    meta, data, order = L.load_raw()
    cfg = X2.rj(X2.CONFIG)
    dec = X2.rj(X2.DECLARED)["pairs"]
    econ = {p["id"]: p for p in X2.rj(X2.ECON_PAIRS)["pairs"]}
    sel = econ["feed_corn"]
    fam = dec + [sel]
    doc = X2.build_doc(fam, data, "2022-01", "2026-10", L.sha256_file(L.RAW))
    st = X2.my_stats(doc["pairs"][-1], cfg["lag_k"], cfg["dead_zone"], cfg["min_data"])
    x = (data["Мука пшеничная первого сорта"]["vals"]["2025-10"] - data["Мука пшеничная первого сорта"]["vals"]["2024-10"]) / data["Мука пшеничная первого сорта"]["vals"]["2024-10"] * 100
    return {
        "reason": "первый прогон compare5.py (results5_first_run.json): 8 из 36 проверок FAIL; разбор причин ниже",
        "amendments": [
            {"id": "A1", "was": "S3: окно 2021-01..2026-10 для feed_corn", "now": "S3b: окно 2022-01..2026-10",
             "why": "у Кукурузы и Комбикорма в 2021 нет цены в первых 12 месяцах; интерфейс не позволяет выбрать месяц, которого нет у обоих рядов (400), это верное поведение",
             "s3b": {"label": "S3b_econ_feed_corn_2022", "pair_id": "feed_corn", "start": "2022-01", "end": "2026-10", "n_months": 58, "family_size": 8, "stats": st,
                     "insufficient": bool(st["reasons"])}},
            {"id": "A2", "was": "K4: направление up при падении цены", "now": "K4b: direction down, magnitude 0.3, about, tol 0.5",
             "why": "мука подешевела на 0.29%; число «up -0.3» интерфейс не принимает (магнитуда не может быть отрицательной); моя ошибка в составлении утверждения",
             "k4b": {"x": float(x), "form": {"product": "Мука пшеничная первого сорта", "period_a": "2025-10", "period_b": "2024-10", "direction": "down", "magnitude": 0.3,
                                             "unit": "percent", "qualifier": "about", "tolerance": 0.5}, "expected_verdict": "supported" if abs(float(-x) - 0.3) <= 0.5 else "refuted"}},
            {"id": "A3", "was": "заявленное число показано как claim.formal.value = magnitude", "now": "эхо формы: wbclm_in:claim.magnitude = введённое; formal.value = +m (up) или -m (down) для «about»; для at_least и at_most вместо value интервал formal.interval",
             "why": "K3 показал formal.value = -4 при direction down; K6 (at_most) показывает formal.interval 0..15,9 вместо value"},
            {"id": "A4", "was": "бутстреп (replicates, block_length) показан на любой странице скрининга", "now": "показан только если p посчитан (данных достаточно)",
             "why": "при нехватке данных бутстреп не запускается"},
            {"id": "A5", "was": "объявленные стоимости наборов плана из {2, 5, 8}", "now": "из {0, 2, 5, 8}", "why": "цена товара (msr_retail_price) в плане стоит 0; в T-W7-3 я это учёл, здесь забыл"},
            {"id": "A6", "was": "числа json:wN:* страницы «Качество и границы» без суффикса — в файле open_large_core_0_4_0.json", "now": "в open_large_core_0_4_0.json или в evidence/integration/model_structure.json (путь model.* или structure.*)",
             "why": "ключ w3 относится к структуре модели; я не знал соответствия ключей файлам. Принимается число, если путь есть в одном из двух файлов; какой — записывается"},
            {"id": "A7", "was": "value = numerator / denominator для любой записи с этими тремя полями", "now": "только для долей report_strict.*.share и аналогов (поле share), не для criteria.*.values",
             "why": "в criteria.*.values значение — верхняя граница доли, а не сама доля (при numerator 0 она не нуль): это содержание файла, не ошибка"}],
        "model_file": "evidence/integration/model_structure.json"}


def main():
    doc = build()
    p = X.EXP5 / "addendum.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = json.loads((X.EXP5 / "manifest.json").read_text(encoding="utf-8"))
    man["files"]["addendum.json"] = L.sha256_file(p)
    (X.EXP5 / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("addendum:", L.sha256_file(p), "S3b insufficient:", doc["amendments"][0]["s3b"]["insufficient"], doc["amendments"][0]["s3b"]["stats"]["reasons"],
          "K4b verdict:", doc["amendments"][1]["k4b"]["expected_verdict"])


if __name__ == "__main__":
    main()
