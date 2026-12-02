"""Вход ядра для реального случая: «товар — прямой вход» из наблюдений потока W1.

    python -m mc_model.real_case --observations handoffs/w1/siat_1329_observations.json \
        --pair bread_flour1 --t1 2022-10 --created-at 2026-11-25T19:00:00Z -o case.json
    python -m mc_model.real_case --observations ... --all --created-at ... --out-dir cases/

Соответствие пар, длина окна, пороги, объявленный шум и доступность измерений заданы заранее в
real_pairs.json; здесь они не выбираются. Строится вход того же формата, что и синтетический сценарий
(scenario.py): кейс с вопросом q_conduct, четыре измерения-кандидата и наблюдения t0, t1 только для
открытых измерений.

Что важно понимать про эти записи:
- Наблюдения кейса — копии наблюдений W1 под переменными объявленной модели (retail_price, upstream_cost).
  Значение, единица, период, сырой файл и указатель на ячейку не меняются; в source.ref записан
  идентификатор исходного наблюдения W1.
- upstream_cost — показатель-заместитель: розничная цена прямого входа, а не издержки производителя.
  Это сказано в source.name наблюдения и в описании измерения.
- Объёмы продаж и маржа в открытом наборе отсутствуют: измерения объявлены доступными только по запросу.
- Вердикт по такому входу — вывод в рамках объявленной модели и этих допущений, а не установление
  причин роста цены и не оценка поведения конкретных продавцов.
"""
from __future__ import annotations

import argparse
import calendar
import json
import re
import sys
from pathlib import Path

from mc_contracts import SCHEMA_VERSION
from mc_contracts.hashing import content_hash

from .declared import FAMILIES, MEASUREMENTS, QUESTION

PAIRS_FILE = Path(__file__).with_name("real_pairs.json")
COST_UNIT = "условных единиц"
SOURCE_VARIABLE = "retail_price_stores"


def _seal(rec: dict) -> dict:
    rec["content_hash"] = content_hash(rec)
    return rec


def load_pairs(path: Path = PAIRS_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _month(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{4})-(\d{2})", text)
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise ValueError(f"месяц задаётся как ГГГГ-ММ: {text!r}")
    return int(m.group(1)), int(m.group(2))


def _shift(month: str, back: int) -> str:
    y, m = _month(month)
    k = y * 12 + (m - 1) - back
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def _bounds(month: str) -> tuple[str, str]:
    y, m = _month(month)
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def index_observations(handoff: dict) -> dict:
    """{(товар, ГГГГ-ММ): наблюдение W1}. Заменённые ревизии и чужие переменные не берутся; дубль — отказ."""
    superseded = {r["supersedes"] for r in handoff["records"] if r["type"] == "observation" and r["supersedes"]}
    out: dict = {}
    for r in handoff["records"]:
        if r["type"] != "observation" or r["variable"] != SOURCE_VARIABLE or r["id"] in superseded:
            continue
        start, end = r["observed_period"]["start"], r["observed_period"]["end"]
        month = start[:7]
        if (start, end) != _bounds(month):
            continue                                  # не календарный месяц: к помесячным окнам не относится
        key = (r["entity"]["product"], month)
        if key in out:
            raise ValueError(f"два действующих наблюдения на одну точку ряда: {key}")
        out[key] = r
    return out


def _case_observation(src: dict, variable: str, period: str, product: str, role_note: str | None) -> dict:
    name = src["source"]["name"] + (f" — {role_note}" if role_note else "")
    return _seal({
        "type": "observation", "id": f"obs_{variable}_{period}", "variable": variable,
        "entity": {"product": product, "region": src["entity"]["region"]},
        "value": src["value"], "category": None, "unit": src["unit"],
        "observed_period": dict(src["observed_period"]),
        "source": {"name": name, "ref": f"{src['source']['ref']} ; наблюдение W1 {src['id']}",
                   "license": src["source"]["license"]},
        "published_at": src["published_at"], "retrieved_at": src["retrieved_at"],
        "available_at": src["available_at"], "availability_basis": src["availability_basis"],
        "declared_lag_days": src["declared_lag_days"], "revision": 0, "supersedes": None,
        "method": src["method"], "raw_ref": dict(src["raw_ref"]), "uncertainty": None,
        "epistemic_status": src["epistemic_status"], "synthetic": False,
    })


def _measurement(spec: dict, availability: str, noise: float, description: str, indicator: str | None = None) -> dict:
    rec = {
        "type": "measurement", "id": spec["id"], "variable": spec["variable"], "description": description,
        "cost": {"amount": spec["cost"], "unit": COST_UNIT, "basis": "объявлено в модели сценариев"},
        "availability": availability,
        "legal_note": None if availability == "available_public"
        else "требуется правовое основание запроса сведений; система его не оценивает",
        "resolution": {"type": "sign", "outcomes": ["down", "flat", "up"],
                       "dead_zone": spec["dead_zone"], "noise_halfwidth": noise},
        "discriminates": [], "status": "unavailable" if availability == "unavailable" else "candidate",
        "selection_basis": None, "result_observation_ids": [], "outcome": None,
    }
    if indicator is not None:
        rec["indicator"] = indicator  # contracts 0.3.0, P1: заместитель записывается как сигнал и гипотез не исключает
    return _seal(rec)


def build_case(observations: dict, pair: dict, t1: str, created_at: str, config: dict) -> dict | None:
    """Вход ядра для пары и окна, заканчивающегося в месяце t1. None, если в окне нет всех четырёх цен."""
    t0 = _shift(t1, config["window_months"])
    need = {("price", "t0"): (pair["product"], t0), ("price", "t1"): (pair["product"], t1),
            ("cost", "t0"): (pair["input"], t0), ("cost", "t1"): (pair["input"], t1)}
    found = {k: observations.get(v) for k, v in need.items()}
    if any(v is None for v in found.values()):
        return None
    product, region = pair["product"], config["region"]
    if any(o["entity"]["region"] != region for o in found.values()):
        raise ValueError("регион наблюдений не совпадает с объявленным в real_pairs.json")
    proxy = f"показатель-заместитель издержек: розничная цена «{pair['input']}»"
    records = [
        _case_observation(found[("price", "t0")], "retail_price", "t0", product, f"переменная источника {SOURCE_VARIABLE}"),
        _case_observation(found[("price", "t1")], "retail_price", "t1", product, f"переменная источника {SOURCE_VARIABLE}"),
        _case_observation(found[("cost", "t0")], "upstream_cost", "t0", product, proxy),
        _case_observation(found[("cost", "t1")], "upstream_cost", "t1", product, proxy),
    ]
    noise = float(config["noise_halfwidth_percent"])
    text = {
        "msr_retail_price": f"Изменение средней цены «{product}» в магазинах, {t1} к {t0}, в процентах. "
                            f"Объявленная полуширина шума {noise} п.п. — допущение.",
        "msr_upstream_cost": f"Изменение розничной цены «{pair['input']}», {t1} к {t0}, в процентах — показатель-заместитель "
                             f"издержек производства «{product}». Закупочная цена производителя и прочие издержки не наблюдаются. "
                             f"Объявленная полуширина шума {noise} п.п. — допущение.",
        "msr_sales_volume": f"Изменение объёма продаж «{product}», {t1} к {t0}. В открытом наборе отсутствует.",
        "msr_margin_share": f"Изменение доли маржи в цене «{product}», {t1} к {t0}. В открытом наборе отсутствует.",
    }
    for spec in MEASUREMENTS:
        availability = config["availability"][spec["id"]]
        records.append(_measurement(spec, availability,
                                    noise if availability == "available_public" else 0.0, text[spec["id"]],
                                    config.get("indicators", {}).get(spec["id"])))
    tag = f"{pair['id']}_{t0.replace('-', '')}_{t1.replace('-', '')}"
    families = [
        {"id": FAMILIES[0], "name": "Линейный спрос с параметром поведения",
         "description": "P = a - b*Q, постоянные предельные издержки, параметр поведения theta."},
        {"id": FAMILIES[1], "name": "Спрос с постоянной эластичностью",
         "description": "Q = A*P**(-eps), постоянные предельные издержки, параметр поведения theta."},
    ]
    return {
        "schema_version": SCHEMA_VERSION, "stream": "w3", "direction": "in",
        "note": f"реальный случай {tag}; соответствие пар real_pairs.json версии {config['version']}; "
                f"издержки — показатель-заместитель; объявлено после первого просмотра данных",
        "case": {
            "id": f"case_real_{tag}",
            "title": f"{product}: {t1} к {t0}, средние цены в магазинах, {region} (данные Статкомитета)",
            "questions": [QUESTION],
            "market_object": {"product": product, "regions": [region], "unit": found[("price", "t1")]["unit"]},
            "period": {"start": _bounds(t0)[0], "end": _bounds(t1)[1]},
            "declared_families": families,
            "budget": {"amount": float(config["budget"]), "unit": COST_UNIT},
            "created_at": created_at, "synthetic": False,
        },
        "records": records,
    }


def all_windows(observations: dict, config: dict, created_at: str):
    """Все (пара, t1), для которых окно полное, в объявленном порядке пар и по возрастанию месяца."""
    months = sorted({m for _, m in observations})
    for pair in config["pairs"]:
        for t1 in months:
            doc = build_case(observations, pair, t1, created_at, config)
            if doc is not None:
                yield pair, t1, doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Вход ядра для реального случая «товар — прямой вход».")
    ap.add_argument("--observations", required=True, help="передача W1 с наблюдениями")
    ap.add_argument("--pairs", default=str(PAIRS_FILE), help="объявленное соответствие пар")
    ap.add_argument("--created-at", required=True, help="время создания кейса UTC, ГГГГ-ММ-ДДТЧЧ:ММ:ССZ")
    ap.add_argument("--pair", help="идентификатор пары из файла соответствия")
    ap.add_argument("--t1", help="последний месяц окна, ГГГГ-ММ")
    ap.add_argument("-o", "--out", help="файл входа ядра (для одной пары и окна)")
    ap.add_argument("--all", action="store_true", help="все полные окна всех пар")
    ap.add_argument("--out-dir", help="каталог для --all")
    a = ap.parse_args(argv)
    config = load_pairs(Path(a.pairs))
    observations = index_observations(json.loads(Path(a.observations).read_text(encoding="utf-8")))
    dump = lambda doc, path: Path(path).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if a.all:
        if not a.out_dir:
            ap.error("--all требует --out-dir")
        out = Path(a.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        n = 0
        for pair, t1, doc in all_windows(observations, config, a.created_at):
            dump(doc, out / f"{doc['case']['id'][len('case_'):]}.json")
            n += 1
        print(f"окон: {n}")
        return 0
    if not (a.pair and a.t1 and a.out):
        ap.error("нужны --pair, --t1 и -o либо --all и --out-dir")
    pair = next((p for p in config["pairs"] if p["id"] == a.pair), None)
    if pair is None:
        ap.error(f"пара не объявлена: {a.pair}")
    doc = build_case(observations, pair, a.t1, a.created_at, config)
    if doc is None:
        print(f"окно неполное: для {a.pair} и {a.t1} нет всех четырёх цен", file=sys.stderr)
        return 2
    dump(doc, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
