"""PROOF ENGINE на реальных данных: демонстрационные утверждения о ценах набора 1329 (siat.stat.uz).

    python -m mc_proof.real_claims <передача W1: siat_1329_observations.json>
           [--out handoffs/w4/real_claims_1329.json] [--table evidence/w4/real_claims.md]

Утверждения составлены командой для демонстрации движка: это не цитаты СМИ и не чьи-либо заявления.
Часть из них верна, часть неверна, часть подменяет базу, период, товар или регион. Наблюдения берутся
из передачи W1 без изменений (переменная retail_price_stores, средние по стране) и сверяются с ней
по content_hash (правило SA-3). Набор 1329 был просмотрен до составления утверждений: это демонстрация
применения, а не независимая проверка.

Область утверждения formal.scope записана по тексту утверждения (её подтверждает человек), а не по данным.
Выход не содержит времени запуска: повторный запуск на том же файле W1 даёт побайтно тот же результат.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from mc_contracts import SCHEMA_VERSION
from mc_contracts.hashing import content_hash
from mc_contracts.validate import validate

from .engine import load_trusted, verify_document

OUT_PATH = "handoffs/w4/real_claims_1329.json"
TABLE_PATH = "evidence/w4/real_claims.md"
VARIABLE = "retail_price_stores"
COUNTRY = "Республика Узбекистан"
STATED_AT = "2026-11-26T09:00:00Z"
POOL_FROM, POOL_TO = "2025-01-01", "2026-10-31"
DEMO = "Демонстрационное утверждение команды MARKET COMMAND, не цитата СМИ."
STATED_BY = {"kind": "analyst", "name": "команда MARKET COMMAND (демонстрационное утверждение)"}

BREAD = "Хлеб пшеничный из муки 1-го сорта"
FLOUR1, FLOUR_TOP = "Мука пшеничная первого сорта", "Мука пшеничная высшего сорта"
POOL_PRODUCTS = (BREAD, FLOUR1, FLOUR_TOP, "Сахар песок", "Рис", "Картофель", "Говядина", "Яйца (10 штук)",
                 "Помидоры", "Арбуз")


def month(ym: str) -> dict:
    y, m = int(ym[:4]), int(ym[5:7])
    nxt = (y + (m == 12), m % 12 + 1)
    end = date(*nxt, 1) - timedelta(days=1)
    return {"start": f"{ym}-01", "end": end.isoformat()}


def months(first: str, last: str) -> dict:
    return {"start": month(first)["start"], "end": month(last)["end"]}


# (суффикс id, текст, тип, метрика, единица, оператор, значение, допуск, товар, регион, период, база, что демонстрирует)
CLAIMS = [
    ("bread_mom", "Средняя по стране цена хлеба пшеничного из муки 1-го сорта в магазинах в октябре 2026 года выросла "
     "на 0,15% к сентябрю 2026 года.", "descriptive_quantity", "pct_change", "процент", "eq", 0.15, 0.01,
     BREAD, COUNTRY, month("2026-10"), month("2026-09"), "верное утверждение, месяц к месяцу"),
    ("beef_yoy", "Средняя по стране цена говядины в магазинах в октябре 2026 года выше, чем в октябре 2025 года, "
     "более чем на 10%.", "threshold", "pct_change", "процент", "ge", 10.0, 0.0,
     "Говядина", COUNTRY, month("2026-10"), month("2025-10"), "верное пороговое утверждение, год к году"),
    ("sugar_yoy", "Сахар-песок в магазинах в октябре 2026 года в среднем по стране дешевле, чем в октябре 2025 года.",
     "comparative", "pct_change", "процент", "le", 0.0, 0.0,
     "Сахар песок", COUNTRY, month("2026-10"), month("2025-10"), "верное сравнительное утверждение, год к году"),
    ("eggs_diff", "Десяток яиц в магазинах в октябре 2026 года подорожал в среднем по стране на 673,7 сума к сентябрю 2026 года.",
     "descriptive_quantity", "difference", "сум/10 шт", "eq", 673.7, 0.5,
     "Яйца (10 штук)", COUNTRY, month("2026-10"), month("2026-09"), "верное утверждение об абсолютном изменении"),
    ("rice_yoy", "Средняя по стране цена риса в магазинах в октябре 2026 года снизилась на 5% к октябрю 2025 года.",
     "descriptive_quantity", "pct_change", "процент", "eq", -5.0, 0.05,
     "Рис", COUNTRY, month("2026-10"), month("2025-10"), "неверное число"),
    ("potato_mom", "Картофель в магазинах в октябре 2026 года подорожал в среднем по стране более чем на 10% к сентябрю 2026 года.",
     "threshold", "pct_change", "процент", "ge", 10.0, 0.0,
     "Картофель", COUNTRY, month("2026-10"), month("2026-09"), "неверный порог"),
    ("tomato_base", "Помидоры в магазинах в октябре 2026 года подорожали в среднем по стране на 13,03% к октябрю 2025 года.",
     "descriptive_quantity", "pct_change", "процент", "eq", 13.03, 0.05,
     "Помидоры", COUNTRY, month("2026-10"), month("2025-10"),
     "подмена базы: число посчитано к сентябрю 2026, а в тексте названа база октябрь 2025"),
    ("flour_product", "Мука пшеничная высшего сорта в магазинах в октябре 2026 года подорожала в среднем по стране "
     "на 0,52% к сентябрю 2026 года.", "descriptive_quantity", "pct_change", "процент", "eq", 0.52, 0.01,
     FLOUR_TOP, COUNTRY, month("2026-10"), month("2026-09"),
     "подмена товара: число посчитано по муке первого сорта, в тексте названа мука высшего сорта"),
    ("sugar_period", "За октябрь–ноябрь 2026 года сахар-песок в магазинах подешевел в среднем по стране на 2,31% "
     "к сентябрю 2026 года.", "descriptive_quantity", "pct_change", "процент", "eq", -2.31, 0.05,
     "Сахар песок", COUNTRY, months("2026-10", "2026-11"), month("2026-09"),
     "подмена периода: число посчитано за октябрь, в тексте назван период октябрь–ноябрь; ноября в данных нет"),
    ("bread_top_product", "Хлеб из муки высшего сорта в магазинах в октябре 2026 года подорожал в среднем по стране "
     "на 0,15% к сентябрю 2026 года.", "descriptive_quantity", "pct_change", "процент", "eq", 0.15, 0.01,
     "Хлеб пшеничный из муки высшего сорта", COUNTRY, month("2026-10"), month("2026-09"),
     "товар, которого нет в наборе (в наборе только хлеб из муки 1-го сорта)"),
    ("bread_region", "Хлеб пшеничный из муки 1-го сорта в магазинах Ташкента в октябре 2026 года подорожал на 0,15% "
     "к сентябрю 2026 года.", "descriptive_quantity", "pct_change", "процент", "eq", 0.15, 0.01,
     BREAD, "г. Ташкент", month("2026-10"), month("2026-09"),
     "подмена региона: число посчитано по средней по стране, в тексте назван Ташкент"),
    ("melon_gap", "Арбуз в магазинах в марте 2026 года подешевел в среднем по стране на 4% к февралю 2026 года.",
     "descriptive_quantity", "pct_change", "процент", "eq", -4.0, 0.05,
     "Арбуз", COUNTRY, month("2026-03"), month("2026-02"), "месяцы, за которые в наборе нет наблюдений (сезонный пропуск)"),
]


def seal(record: dict) -> dict:
    body = {k: v for k, v in record.items() if k != "content_hash"}
    body["content_hash"] = content_hash(body)
    return body


def claim_record(spec: tuple) -> dict:
    suffix, text, ctype, metric, unit, op, value, tol, product, region, period, base, _shows = spec
    scope = {"variable": VARIABLE, "product": product, "regions": [region], "period": period, "base_period": base}
    population = f"{region}; {VARIABLE}; {product}; {period['start']}..{period['end']} к {base['start']}..{base['end']}"
    return seal({
        "type": "claim", "id": f"clm_real1329_{suffix}", "text": f"{text} {DEMO}", "claim_type": ctype, "quantitative": True,
        "formal": {"metric": metric, "population": population, "unit": unit, "operator": op, "value": value,
                   "interval": None, "tolerance": tol, "scope": scope},
        "calculation_id": None, "evidence_ids": [], "hypothesis_ids": [], "epistemic_status": "unverified",
        "stated_by": STATED_BY, "stated_at": STATED_AT, "readings": [],
    })


def pool(w1_records: list[dict]) -> list[dict]:
    """Наблюдения W1 без изменений: товары утверждений и соседние по названию, 2025-01..2026-10."""
    chosen = [r for r in w1_records if r.get("type") == "observation" and r["variable"] == VARIABLE
              and r["entity"]["product"] in POOL_PRODUCTS and r["entity"]["region"] == COUNTRY
              and POOL_FROM <= r["observed_period"]["start"] and r["observed_period"]["end"] <= POOL_TO]
    return sorted(chosen, key=lambda r: (r["entity"]["product"], r["observed_period"]["start"], r["id"]))


def build_input(w1_path: str) -> tuple[dict, str]:
    data = Path(w1_path).read_bytes()
    w1 = json.loads(data.decode("utf-8"))
    digest = hashlib.sha256(data).hexdigest()
    doc = {"schema_version": SCHEMA_VERSION, "stream": "w4", "direction": "in",
           "note": (f"реальные данные: набор 1329 siat.stat.uz из передачи W1 {Path(w1_path).name} (sha256:{digest}); "
                    f"утверждения составлены командой для демонстрации, не цитаты СМИ; набор просмотрен до составления утверждений"),
           "records": [*pool(w1["records"]), *(claim_record(spec) for spec in CLAIMS)]}
    return doc, digest


def run(w1_path: str) -> tuple[dict, list[dict]]:
    doc, _digest = build_input(w1_path)
    out, report = verify_document(doc, trusted=load_trusted(w1_path))
    out["note"] = doc["note"] + "; " + out["note"]
    return out, report


def _why(verdict: dict, calc: dict | None, claim_in: dict) -> str:
    axes = verdict["axes"]
    formal = claim_in["formal"]
    if verdict["status"] == "supported_within_limits":
        return f"пересчёт {calc['output']['value']:.4f} {calc['output']['unit']} удовлетворяет записи ({formal['operator']} {formal['value']}, допуск {formal['tolerance']})"
    if verdict["status"] == "refuted":
        return (f"пересчёт по данным области: {calc['output']['value']:.4f} {calc['output']['unit']}; "
                f"заявлено {formal['operator']} {formal['value']} (допуск {formal['tolerance']}); остальные оси без нарушений")
    head = verdict["blocking_reason"].split(" Определённый вердикт невозможен.")[0]
    failed = [a for a in axes if axes[a]["result"] == "fail"]
    return f"{head} Оси fail: {', '.join(failed) or 'нет'}."


def table(out: dict, report: list[dict], w1_name: str, w1_digest: str, out_sha: str) -> str:
    records = {r["id"]: r for r in out["records"]}
    verdicts = {r["subject"]["id"]: r for r in out["records"] if r["type"] == "verdict"}
    lines = [
        "# PROOF ENGINE на реальных данных набора 1329",
        "",
        "Утверждения составлены командой для демонстрации движка; это не цитаты СМИ и не чьи-либо заявления.",
        f"Данные: реальные (synthetic = false), передача W1 `{w1_name}` (sha256:{w1_digest}), переменная `{VARIABLE}`,",
        f"средние по стране. Набор 1329 просмотрен до составления утверждений: это применение, а не независимая проверка.",
        f"Выход: `{OUT_PATH}` (sha256:{out_sha}). Команда: `python -m mc_proof.real_claims <передача W1>`.",
        "Числа в таблице — выходы расчётов функциями реестра из этого файла. Вердикт относится только к числовой",
        "величине; причины изменения цен и правовая квалификация не оцениваются.",
        "",
        "| № | Утверждение (кратко) | Что демонстрирует | Вердикт | Почему |",
        "| --- | --- | --- | --- | --- |",
    ]
    for n, spec in enumerate(CLAIMS, 1):
        cid = f"clm_real1329_{spec[0]}"
        verdict = verdicts[cid]
        calc = records.get(verdict["calculation_ids"][0]) if verdict["calculation_ids"] else None
        claim_in = next(r for r in out["records"] if r["type"] == "claim" and r["id"] == cid)
        why = _why(verdict, calc, claim_in).replace("|", "/")
        lines.append(f"| {n} | {spec[1]} | {spec[12]} | `{verdict['status']}` | {why} |")
    counts = {}
    for item in report:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    lines += ["", "Итог: " + ", ".join(f"`{k}` — {v}" for k, v in sorted(counts.items())) + f" (утверждений {len(report)}).", "",
              "Ограничения:",
              "- подлинность источника проверена только как совпадение наблюдений с передачей W1 по content_hash (SA-3); "
              "сырой файл siat.stat.uz движок не открывал;",
              "- момент доступности наблюдений — время получения файла (availability_basis = retrieved_at); "
              "реальная дата публикации не подтверждена;",
              "- область каждого утверждения записана по тексту человеком; движок текст не читает;",
              "- подмена базы и товара обнаружена здесь потому, что подставленное число не совпало с пересчётом по данным "
              "области; совпади оно случайно — вердикт был бы поддерживающим, и это было бы верно для заявленной области.", ""]
    return "\n".join(lines)


def dump(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mc_proof.real_claims", description="PROOF ENGINE на наборе 1329")
    parser.add_argument("w1", help="передача наблюдений W1 (siat_1329_observations.json)")
    parser.add_argument("--out", default=OUT_PATH)
    parser.add_argument("--table", default=TABLE_PATH)
    args = parser.parse_args(argv)
    out, report = run(args.w1)
    issues = validate(out)
    if issues:
        print("выход не прошёл валидатор: " + "; ".join(map(str, issues)), file=sys.stderr)
        return 1
    text = dump(out)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    digest = hashlib.sha256(Path(args.w1).read_bytes()).hexdigest()
    md = table(out, report, Path(args.w1).name, digest, hashlib.sha256(text.encode("utf-8")).hexdigest())
    Path(args.table).write_text(md, encoding="utf-8")
    for item in report:
        print(f"{item['claim_id']}: {item['status']}")
    print(f"записано: {args.out}, {args.table}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
