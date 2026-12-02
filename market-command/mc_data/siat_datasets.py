"""Наборы портала siat.stat.uz, с которыми работает конвейер: что о каждом известно и что с ним разрешено.

Здесь записаны факты и решения, а не данные: адрес, известные снимки (sha256, размер), был ли набор просмотрен
до объявления процедуры скрининга и можно ли считать по нему динамику цен.

Правило непросмотренных данных (интерфейс скрининга, 26.11.2026). Набор 1327 оставлен как данные, которых
никто не видел до заморозки процедуры скрининга. Поэтому по набору с price_analysis = "after_freeze" сборка
делает только проверки формата, полноты и хеша и готовит вход скрининга; индекс, скачки и подозрительные
значения не считаются, пока сборку не запустят с явным флагом --price-analysis (после заморозки процедуры).
Если ряды такого набора кто-то просмотрел раньше, viewed_before_declaration здесь меняется на True — в ту же
минуту и с записью, кто и что видел.
"""
from __future__ import annotations

SOURCE_URL_PATTERN = "https://api.siat.stat.uz/media/uploads/sdmx/sdmx_data_{dataset}.json"

DATASETS: dict[str, dict] = {
    "1329": {
        "source_name": "siat.stat.uz, набор 1329",
        "title": "Динамика средних цен на отдельные товары в магазинах",
        "declared": "mc_data/declared/siat_1329.json",
        "known_snapshots": [
            {"sha256": "sha256:870ecff6c7efc86d8687b37c651cbb4a41fb6b3d11fb2ad40eececf7111e251e", "bytes": 68803,
             "known_from": "файл получен 25.11.2026 через браузер владельца; условия — data/raw/siat_1329_20261125.LICENSE.txt"},
        ],
        # Ряды просмотрены 25.11.2026 до объявления пар и процедуры скрининга (mc_model/real_pairs.json, honest_note).
        "viewed_before_declaration": True,
        "price_analysis": "allowed",
        "default_snapshot": {
            "snapshot_dir": "data/raw/siat_1329_20261125",
            "url": SOURCE_URL_PATTERN.format(dataset="1329"),
            "license_file": "data/raw/siat_1329_20261125.LICENSE.txt",
            "retrieved_at": "2026-11-25T18:20:00Z",
        },
    },
    "1327": {
        "source_name": "siat.stat.uz, набор 1327",
        "title": "цены на рынках (название набора из файла не читалось: файл исполнителем не получен)",
        "declared": "mc_data/declared/siat_1327.json",
        "known_snapshots": [
            {"sha256": "sha256:b1bb83ecae29403b041d8658052e001e58ccd0e5bb356bc1b232f611d3540d42", "bytes": 141166,
             "known_from": "sha256 и размер сообщены координатором 26.11.2026; файл исполнителем не получен"},
        ],
        "viewed_before_declaration": False,
        "price_analysis": "after_freeze",
        "default_snapshot": None,
    },
    "1308": {
        "source_name": "siat.stat.uz, набор 1308",
        "title": "цены на рынках и в магазинах (название набора из файла не читалось: файл исполнителем не получен)",
        "declared": "mc_data/declared/siat_1308.json",
        "known_snapshots": [
            {"sha256": "sha256:d7a5017869c8de76c97fe357c88346dd0b9142be9e1bb0fa508b5698b720d23d", "bytes": 67967,
             "known_from": "sha256 и размер сообщены координатором 26.11.2026; файл исполнителем не получен"},
        ],
        # Набор объединяет рынки и магазины: по нему можно судить о рядах набора 1327. Просмотрен ли он кем-либо,
        # исполнителю неизвестно, поэтому флаг не задан: вход скрининга по нему требует явного параметра.
        "viewed_before_declaration": None,
        "price_analysis": "after_freeze",
        "default_snapshot": None,
    },
}


def by_source_name(name: str) -> dict | None:
    """Запись набора по имени источника из наблюдений."""
    for entry in DATASETS.values():
        if entry["source_name"] == name:
            return entry
    return None
