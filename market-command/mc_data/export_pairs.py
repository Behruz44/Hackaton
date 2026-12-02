"""Вход скрининга переноса издержек: пары «цена товара ← цена прямого входа» из наблюдений.

    python -m mc_data.export_pairs --observations handoffs/w1/siat_1329_observations.json \
        --pairs mc_model/real_pairs.json -o handoffs/w1/screen_input_1329.json [--report <отчёт.json>]
        [--viewed-before-declaration yes|no] [--variable <переменная>] [--region <регион>]

Формат выхода — mc_screen.input/0.1 (интерфейс скрининга, версия 0.1): по каждой объявленной паре два месячных
ряда на общей сетке месяцев. Сетка — все календарные месяцы от первого до последнего месяца наблюдений
переменной, подряд; где наблюдения нет, стоит null. Значения не меняются и не заполняются.

Правила:
  - пары берутся из файла объявления как есть, все и в объявленном порядке: если товара пары в наборе нет,
    пара остаётся с рядом из null (семейство проверок не меняется после взгляда на данные);
  - действующее наблюдение — не замещённое ревизией; два действующих на товар и месяц — отказ;
  - период наблюдения — ровно календарный месяц, значение больше нуля, единица товара одна; иначе отказ;
  - source.sha256 — sha256 сырого файла из raw_ref наблюдений (null, если сырых файлов несколько);
  - viewed_before_declaration — были ли ряды просмотрены до объявления процедуры. Для известных наборов
    значение записано в mc_data/siat_datasets.py; параметром его можно только ужесточить (сказать «да»).
    Для неизвестного источника параметр обязателен: программа этого знать не может.

Отчёт (--report) содержит только счётчики полноты по парам, без значений цен.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from mc_contracts.validate import validate

from .common import DataError, dump_json, read_bytes, run, sha256_bytes, write_output
from .convert import refuse_synthetic_handoff
from .index import month_of, months_between
from .siat_datasets import by_source_name
from .tidy import limited

TOOL = "mc_data.export_pairs"
SCHEMA = "mc_screen.input/0.1"


def _load(path: Path, what: str):
    raw = read_bytes(path, "D_USAGE")
    try:
        return json.loads(raw.decode("utf-8")), sha256_bytes(raw)
    except ValueError as exc:
        raise DataError("D_USAGE", f"{path.name}: {what} не разбирается как JSON ({exc})") from exc


def load_pairs(path: Path) -> tuple[list[dict], str]:
    doc, sha = _load(path, "объявление пар")
    pairs = doc.get("pairs") if isinstance(doc, dict) else None
    ok = isinstance(pairs, list) and pairs and all(
        isinstance(p, dict) and all(isinstance(p.get(k), str) and p[k] for k in ("id", "product", "input")) for p in pairs)
    if not ok:
        raise DataError("D_USAGE", f"{path.name}: ожидается непустой список pairs с текстовыми полями id, product, input")
    ids = [p["id"] for p in pairs]
    if len(set(ids)) != len(ids):
        raise DataError("D_USAGE", f"{path.name}: идентификаторы пар повторяются")
    return pairs, sha


def _single(values: set, what: str, flag: str, chosen: str | None) -> str:
    if chosen is not None:
        if chosen not in values:
            raise DataError("D_USAGE", f"{flag}: в наблюдениях нет {what} {chosen!r}; есть {sorted(values)}")
        return chosen
    if len(values) != 1:
        raise DataError("D_USAGE", f"в наблюдениях несколько значений {what}: {sorted(values)}; укажите {flag}")
    return next(iter(values))


def export(observations: list[dict], pairs: list[dict], *, variable: str | None = None, region: str | None = None,
           viewed: bool | None = None) -> tuple[dict, dict]:
    """Документ mc_screen.input/0.1 и счётчики полноты по парам."""
    if not observations:
        raise DataError("D_PAIRS", "в передаче нет наблюдений")
    superseded = {o["supersedes"] for o in observations if o["supersedes"] is not None}
    live = [o for o in observations if o["id"] not in superseded]
    variable = _single({o["variable"] for o in live}, "переменной", "--variable", variable)
    live = [o for o in live if o["variable"] == variable]
    region = _single({o["entity"]["region"] for o in live}, "региона", "--region", region)
    live = [o for o in live if o["entity"]["region"] == region]

    problems: list[str] = []
    by_point: dict[tuple[str, str], dict] = {}
    for o in live:
        month = month_of(o["observed_period"])
        if month is None:
            problems.append(f"{o['id']}: период наблюдения не является календарным месяцем")
            continue
        if o["value"] is None or o["value"] <= 0:
            problems.append(f"{o['id']}: значение {o['value']!r} не больше нуля — это не цена")
            continue
        key = (o["entity"]["product"], month)
        if key in by_point:
            problems.append(f"{o['id']} и {by_point[key]['id']}: два действующих наблюдения на товар «{key[0]}» и месяц {month}")
            continue
        by_point[key] = o
    used_products = {name for p in pairs for name in (p["product"], p["input"])}
    for name in sorted(used_products):
        units = sorted({o["unit"] for (product, _), o in by_point.items() if product == name})
        if len(units) > 1:
            problems.append(f"у товара «{name}» меняется единица: {units}")
    flags = {o["synthetic"] for o in live}
    if len(flags) > 1:
        problems.append("среди наблюдений есть и синтетические, и несинтетические")
    names = {o["source"]["name"] for o in live}
    if len(names) > 1:
        problems.append(f"наблюдения из нескольких источников: {sorted(names)}")
    if problems:
        raise DataError("D_PAIRS", limited(problems))

    source_name = next(iter(names))
    known = by_source_name(source_name)
    recorded = known["viewed_before_declaration"] if known else None
    if recorded is True and viewed is False:
        raise DataError("D_USAGE", f"источник «{source_name}» записан как просмотренный до объявления процедуры; "
                                   "объявить его непросмотренным параметром нельзя")
    if viewed is None:
        viewed = recorded
    if viewed is None:
        raise DataError("D_USAGE", f"для источника «{source_name}» неизвестно, были ли ряды просмотрены до объявления "
                                   "процедуры: укажите --viewed-before-declaration yes или no")

    grid = sorted({month for _, month in by_point})
    months = months_between(grid[0], grid[-1])
    present = {name for name, _ in by_point}
    raw_hashes = sorted({o["raw_ref"]["sha256"] for o in live})
    refs = sorted({o["source"]["ref"] for o in live})

    def series(name: str) -> list:
        return [by_point[(name, m)]["value"] if (name, m) in by_point else None for m in months]

    out_pairs, counts = [], []
    for p in pairs:
        out, inp = series(p["product"]), series(p["input"])
        out_pairs.append({"pair_id": p["id"], "output_name": p["product"], "input_name": p["input"],
                          "months": months, "output_price": out, "input_price": inp})
        both = [a is not None and b is not None for a, b in zip(out, inp)]
        counts.append({
            "pair_id": p["id"], "output_name": p["product"], "input_name": p["input"],
            "output_in_dataset": p["product"] in present, "input_in_dataset": p["input"] in present,
            "months": len(months),
            "output_present": sum(v is not None for v in out), "input_present": sum(v is not None for v in inp),
            "both_present": sum(both),
            # пригодный прирост: оба ряда есть в двух соседних месяцах
            "consecutive_both_present": sum(a and b for a, b in zip(both, both[1:])),
        })
    doc = {
        "schema": SCHEMA,
        "synthetic": bool(next(iter(flags))),
        "source": {"name": source_name, "ref": refs[0] if len(refs) == 1 else "; ".join(refs),
                   "sha256": raw_hashes[0] if len(raw_hashes) == 1 else None,
                   "viewed_before_declaration": viewed},
        "pairs": out_pairs,
    }
    info = {"variable": variable, "region": region, "months": len(months), "first_month": months[0],
            "last_month": months[-1], "raw_files": len(raw_hashes), "pairs": counts}
    return doc, info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m {TOOL}", allow_abbrev=False,
                                 description="Наблюдения -> вход скрининга mc_screen.input/0.1 по объявленным парам.")
    ap.add_argument("--observations", required=True, help="передача с наблюдениями (выход convert)")
    ap.add_argument("--pairs", required=True, help="объявление пар «товар — прямой вход» (JSON со списком pairs)")
    ap.add_argument("--variable", help="переменная, если в наблюдениях их несколько")
    ap.add_argument("--region", help="регион, если в наблюдениях их несколько")
    ap.add_argument("--viewed-before-declaration", choices=("yes", "no"),
                    help="были ли ряды просмотрены до объявления процедуры; обязательно для неизвестного источника")
    ap.add_argument("-o", "--out", required=True, help="вход скрининга JSON")
    ap.add_argument("--report", help="счётчики полноты по парам JSON (без значений цен)")
    a = ap.parse_args(argv)

    obs_path, pairs_path, out = Path(a.observations), Path(a.pairs), Path(a.out)
    handoff, obs_sha = _load(obs_path, "передача наблюдений")
    issues = validate(handoff)
    if issues:
        raise DataError("D_CONTRACT", limited([f"{obs_path.name}: {i}" for i in issues]))
    pairs, pairs_sha = load_pairs(pairs_path)
    viewed = None if a.viewed_before_declaration is None else a.viewed_before_declaration == "yes"
    doc, info = export([r for r in handoff["records"] if r["type"] == "observation"], pairs,
                       variable=a.variable, region=a.region, viewed=viewed)
    refuse_synthetic_handoff(out, doc["synthetic"])
    data = dump_json(doc)
    write_output(out, data)
    if a.report:
        write_output(Path(a.report), dump_json({
            "tool": TOOL, "schema": SCHEMA,
            "inputs": {"observations": {"file": obs_path.name, "sha256": obs_sha},
                       "pairs": {"file": pairs_path.name, "sha256": pairs_sha}},
            "synthetic": doc["synthetic"], "source": doc["source"], **info,
            "output": {"file": out.name, "bytes": len(data), "sha256": sha256_bytes(data)},
        }))
    absent = [c["pair_id"] for c in info["pairs"] if not (c["output_in_dataset"] and c["input_in_dataset"])]
    print(f"пар: {len(doc['pairs'])}; месяцев: {info['months']} ({info['first_month']}…{info['last_month']}); "
          f"просмотрено до объявления: {'да' if doc['source']['viewed_before_declaration'] else 'нет'}; "
          f"пар с товаром вне набора: {len(absent)}; файл: {out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(main))
