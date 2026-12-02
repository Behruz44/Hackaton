"""W7, T-W7-5: вторая серия поправок к ожиданиям (A8, A9), записана ДО повторного прогона и закоммичена.

Причины: (A8) семья Холма для пар экономиста изменилась после моей проверки T-W7-2: по FAMILY_DEFINITION в mc_mvp/screening_live.py
(T-SCREEN-3) пары экономиста — отдельная объявленная семья из пар mc_mvp/econ/pairs.json, а не 7 + 1; (A9) структура показа формального
значения утверждения для at_least и at_most (смотрел страницу K2 до записи поправки: число пересчёта не подгонялось)."""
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


def main():
    econ = X2.rj(X2.ECON_PAIRS)["pairs"]
    doc = {"amendments": [
        {"id": "A8", "was": "семья для пары экономиста: 7 объявленных + выбранная = 8", "now": "семья пары экономиста — 10 пар mc_mvp/econ/pairs.json в порядке файла; m = 10",
         "family_ids": [p["id"] for p in econ], "family_size": len(econ),
         "why": "FAMILY_DEFINITION в mc_mvp/screening_live.py (T-SCREEN-3, влит после T-W7-2). Моя проверка T-W7-2 для пар экономиста на текущем integration устарела: run2.py даёт F3 8 из 12 — "
                "это изменение контракта, записанное в продукте; в report_5 отмечено как замечание о смене определения, не как дефект кода"},
        {"id": "A9", "was": "для at_least и at_most показан интервал formal.interval", "now": "at_least: formal.value = m (оператор ge); at_most: formal.interval = [0, m]; about: formal.value = +m (up) или -m (down)",
         "why": "на странице K2 (at_least) число formal.value = 10, интервала нет; K6 (at_most) — интервал 0..15,9; число пересчёта и вердикт не подгонялись"}]}
    p = X.EXP5 / "addendum2.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = json.loads((X.EXP5 / "manifest.json").read_text(encoding="utf-8"))
    man["files"]["addendum2.json"] = L.sha256_file(p)
    (X.EXP5 / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("addendum2:", L.sha256_file(p), doc["amendments"][0]["family_ids"])


if __name__ == "__main__":
    main()
