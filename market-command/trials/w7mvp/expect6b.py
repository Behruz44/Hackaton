"""W7, T-W7-6: приложение A к ожиданиям (после первого прогона compare6.py; результаты первого прогона сохранены в results6_first_run.json).

Первый прогон: F6 honest 58/58, forged 77/86, matrix 360/432; F5 catalog 42/42, bad_forms 413/414, texts 124/134.
Разбор расхождений до записи этого приложения (ожидания expectations6/*.json не менялись):
  A1  72 случая матрицы (reused, thr) и 4 случая D (declared_sample_reused, declared_threshold_changed): продукт отказал «ожидается true или false».
      Причина — моя ошибка: я подал "yes" в логические поля sample_reused и threshold_changed_after_results. Повтор с true: те же ожидания (нет определённого вердикта).
  A2  B-hostile-57 (название из 5000 букв «A»): продукт отказал по полю product; проверка «нет в каталоге» не прошла только из-за моей записи причины,
      обрезанной до 300 знаков в compare6.f5sum. Повтор с полной причиной. Отдельно записываю длину причины (эхо 5000 знаков).
  A3  10 текстов: product найден в fields у выдуманных названий, содержащих слово каталога («Говядина мраморная», «Картофель фри», «Хлеб ржаной», «Рис длиннозёрный»,
      «Молоко козье (1 литр)», «Яйца (20 штук)», «Nonushta», «Tuxum (20 dona)»), и у двух моих «враждебных» строк «Рис» + невидимый знак (Рис\\u200b, Рис\\u202e).
      Для двух последних ожидание было неверным (в строке есть слово каталога). Для остальных ожидание остаётся в силе и результат остаётся FAIL: это находка, не ошибка ожидания.
      Приложение A3 только классифицирует; повторного прогона нет.
"""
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
EXP6 = L.EVID / "expectations6"


def main():
    doc = {
        "rules_version": "w7-expect-6-addendum-A",
        "A1": {"cases": "MX-*-reused, MX-*-thr и D-*-declared_sample_reused, D-*-declared_threshold_changed", "change": "значение «yes» заменено на true",
               "expect": {"status": "insufficient_evidence", "definite": False, "journal_verified_not_true": True,
                          "note": "для матрицы без журнала; для D с честным журналом заявленное повторное использование выборки / смена порога после результатов не даёт определённого вердикта"}},
        "A2": {"case": "B-hostile-57", "expect": {"status": "refused", "refusal_field": "product", "reason_has_full_text": "нет в каталоге"}, "record": "длина причины в знаках"},
        "A3": {"cases": ["T-ru-own-18", "T-ru-own-19", "T-ru-own-21", "T-ru-own-22", "T-ru-own-23", "T-ru-own-24", "T-uz-own-47", "T-uz-own-49"],
               "wrong_expectation_of_mine": ["T-ru-hostile-58", "T-ru-hostile-60"],
               "rule": "FAIL остаётся FAIL; классификация находок: товар не из каталога молча заменён на товар каталога при ready_for_check True"},
    }
    p = EXP6 / "addendum_A.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = {"files": {"addendum_A.json": L.sha256_file(p)}, "generator_sha256": L.sha256_file(Path(__file__))}
    (EXP6 / "addendum_A_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(man)


if __name__ == "__main__":
    main()
