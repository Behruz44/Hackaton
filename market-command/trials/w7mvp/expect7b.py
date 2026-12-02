"""W7, T-W7-7b: ожидания для нового пакета (после правки W7-D18/D19). Пишутся ДО распаковки и запуска нового пакета.

Набор проверок T-W7-7 прежний (expectations7/e7.json и приложение A). Дополнительно внутри пакета (функциями пакета, запущенными в `unshare -n`):
  B1  версия: в самопроверке пакета mc_mvp mvp-0.2.0
  B2  S3 (контакт) = 0 находок: исправление D18
  B3  F6: пример заявления без журнала (форма из моих случаев без protocol_journal) -> status insufficient_evidence, определённого вердикта нет
  B4  F6 с моим журналом: honest c01-S -> supported_within_limits, c01-U -> insufficient_evidence, c01-R -> refuted (мой пересчёт, как в T-W7-6);
      подделки (подмена записи выборки, чужое зерно, второй просмотр) -> insufficient_evidence, определённого вердикта нет
  B5  F5: товары вне каталога (все 414 моих случаев из expectations6/f5.json) -> refused по полю product, причина «нет в каталоге» либо «выберите товар»;
      42 товара каталога -> без отказа по полю product
  B6  остальное как в T-W7-7: сеть закрыта, /health 200, самопроверка PASS, каталог 42, пары 17, F3 и F4 bread_flour1 = мой пересчёт, сканер S1, S2, S6, S7 = 0
Если появится пакет новее 4acbeb2bed, проверяется самый новый и его имя записывается.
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
EXP7 = L.EVID / "expectations7"


def main():
    doc = {"rules_version": "w7-expect-7b", "text": __doc__,
           "f6_cases": {"honest": ["H-c01-S", "H-c01-U", "H-c01-R"], "forged": ["F-c01-S-swap_record_log_unchanged", "F-c01-S-foreign_seed_value", "F-c01-S-second_full_view"],
                        "no_journal": ["MX-c01-S-yes-yes", "MX-c01-S-unknown-unknown", "MX-c01-R-yes-yes"], "source": "expectations6/f6_cases.json, f6_matrix.json (sha256 по манифесту expectations6)"},
           "f5_cases": "expectations6/f5.json: catalog_forms 42, bad_forms 414",
           "pass_rules": {"honest": "status = expect.status, journal_verified true, три предпосылки verified", "forged": "status insufficient_evidence, нет определённого вердикта",
                          "no_journal": "status insufficient_evidence, нет определённого вердикта", "f5_bad": "refused, refusal_field product, причина содержит «нет в каталоге» (непустые строки)",
                          "f5_catalog": "refusal_field не product"}}
    p = EXP7 / "addendum_B.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    man = {"files": {"addendum_B.json": L.sha256_file(p)}, "generator_sha256": L.sha256_file(Path(__file__)), "expectations6_manifest_sha256": L.sha256_file(L.EVID / "expectations6/manifest.json")}
    (EXP7 / "addendum_B_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(man)


if __name__ == "__main__":
    main()
