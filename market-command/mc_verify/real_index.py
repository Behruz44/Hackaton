"""python -m mc_verify.real_index [--dir real_index] [--out evidence/w7/real_index_recalc.json] [--no-blackbox]

Независимая проверка индекса W1 на реальных ценах (siat.stat.uz, набор 1329). Читаются только сырой файл
источника и спецификация (INDEX.md, siat_1329.json); результаты W1 (аудит, таблица, передачи) — только для сравнения.

Арифметика индекса — своя: Decimal с точностью 60 знаков (отношения цен из десятичной записи значений источника,
среднее геометрическое через ln/exp Decimal), а не jevons_index реестра. Допуск сравнения объявлен заранее:
относительное расхождение не больше 1e-12 от значения W1; совпадение значений наблюдений — точное (равенство чисел).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from decimal import Decimal, getcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW_SHA256 = "870ecff6c7efc86d8687b37c651cbb4a41fb6b3d11fb2ad40eececf7111e251e"
TOL_REL = Decimal("1e-12")
PERIOD_RE = re.compile(r"^(\d{4})-([MМ])(\d{2})$")  # латинская M или кириллическая М
NAME_KEYS = {"Code", "Klassifikator", "Klassifikator_ru", "Klassifikator_en", "Klassifikator_uzc"}


def _rel(p):
    p = Path(p).resolve()
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return p.name


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def unit_of(name_ru, dataset_unit_ru):
    """ПРОЧТЕНИЕ: единица набора — «В сумах за кг»; у товаров с явной единицей в названии — она."""
    if "(1 литр)" in name_ru:
        return "сум/л"
    if "(10 штук)" in name_ru:
        return "сум/10 шт"
    return "сум/кг" if "кг" in dataset_unit_ru else dataset_unit_ru


# ----------------------------------------------------------------------------------- разбор сырого файла
def parse_raw(path):
    top = json.loads(Path(path).read_text(encoding="utf-8"))
    meta = {m["name_ru"]: m["value_ru"] for m in top[0]["metadata"]}
    data = top[0]["data"]
    series = {}
    cyr_keys, cyr_places = set(), 0
    for idx, it in enumerate(data):
        cells = {}
        for k, v in it.items():
            if k in NAME_KEYS:
                continue
            m = PERIOD_RE.match(k)
            if not m:
                raise ValueError(f"неизвестный ключ {k!r}")
            if m.group(2) == "М":
                cyr_keys.add(k)
                cyr_places += 1
            month = f"{m.group(1)}-{m.group(3)}"
            if month in cells:
                raise ValueError(f"дубль периода {month} у {it['Code']}")
            cells[month] = {"value": v, "key": k}
        series[it["Code"]] = {"index": idx, "name_ru": it["Klassifikator_ru"], "cells": cells,
                              "unit": unit_of(it["Klassifikator_ru"], meta.get("Единица измерения", ""))}
    months = sorted({mo for s in series.values() for mo in s["cells"]})
    texts = [str(x) for m in top[0]["metadata"] for x in m.values()]
    texts += [str(it.get(k, "")) for it in data for k in NAME_KEYS]
    mixed_words = sorted({w for v in texts for w in re.findall(r"\w+", v)
                          if re.search(r"[A-Za-z]", w) and re.search(r"[А-Яа-яЁё]", w)})
    return {"meta": meta, "series": series, "months": months, "cyrillic_period_keys": sorted(cyr_keys),
            "cyrillic_period_places": cyr_places, "mixed_alphabet_words": mixed_words}


def counts(raw):
    S, months = raw["series"], raw["months"]
    out = {"series": len(S), "periods": len(months), "first_period": months[0], "last_period": months[-1],
           "grid_cells": len(S) * len(months), "values": 0, "zeros": 0, "non_positive_nonzero": 0,
           "missing_before_first": 0, "missing_inside": 0, "missing_after_last": 0, "series_without_gaps": 0,
           "series_with_gaps": 0, "first_month": {}, "gaps": {}, "units": {}, "points": {}}
    for code, s in S.items():
        vals = [(mo, s["cells"].get(mo, {}).get("value")) for mo in months]
        present = [i for i, (_, v) in enumerate(vals) if v not in (None, 0, 0.0)]
        out["values"] += len(present)
        out["points"][code] = len(present)
        out["non_positive_nonzero"] += sum(1 for _, v in vals if v is not None and v < 0)
        out["zeros"] += sum(1 for _, v in vals if v in (0, 0.0))
        first, last = present[0], present[-1]
        out["first_month"][code] = months[first]
        missing = [i for i, (_, v) in enumerate(vals) if v in (None, 0, 0.0)]
        out["missing_before_first"] += sum(1 for i in missing if i < first)
        out["missing_after_last"] += sum(1 for i in missing if i > last)
        out["missing_inside"] += sum(1 for i in missing if first < i < last)
        if missing:
            out["series_with_gaps"] += 1
            runs, cur = [], None
            for i in missing:
                if cur and i == cur[1] + 1:
                    cur[1] = i
                else:
                    cur = [i, i]
                    runs.append(cur)
            out["gaps"][code] = {"missing": len(missing), "ranges": [months[a] if a == b else f"{months[a]}…{months[b]}" for a, b in runs]}
        else:
            out["series_without_gaps"] += 1
        out["units"].setdefault(s["unit"], []).append(code)
    return out


def parse_audit(path):
    t = Path(path).read_text(encoding="utf-8")
    num = lambda pat: int(re.search(pat, t).group(1))
    a = {"series": num(r"Рядов: (\d+)"), "values": num(r"Точек \(значений\): (\d+)"), "periods": num(r"Сетка периодов: (\d+)"),
         "grid_cells": num(r"Ячеек сетки: (\d+)"), "missing_total": num(r"Отсутствует точек: (\d+)"),
         "missing_before_first": num(r"до первого значения ряда (\d+)"), "missing_inside": num(r"внутри ряда (\d+)"),
         "missing_after_last": num(r"после последнего значения (\d+)"), "series_without_gaps": num(r"Рядов без пропусков: (\d+)"),
         "series_with_gaps": num(r"с пропусками: (\d+)"), "cyrillic_period_places": num(r"мест в файле: (\d+)"),
         "cyrillic_period_keys": num(r"латинской: (\d+)")}
    mw = re.search(r"Слов со смешением[^:]*: \d+ \(([^)]*)\)", t)
    a["mixed_alphabet_words"] = sorted(re.findall(r"`([^`]+)`", mw.group(1))) if mw else None
    a["source_file"] = re.search(r"из файла `([^`]+)`", t).group(1)
    a["source_sha256"] = re.search(r"`(sha256:[0-9a-f]{64})`", t).group(1)
    fm = {}
    for first, codes in re.findall(r"\| (\d{4}-\d{2}) \| \d+ \| ([0-9, ]+) \|", t):
        for c in codes.split(","):
            fm[c.strip()] = first
    a["first_month"] = fm
    gaps = {}
    for code, name, pts, miss, where in re.findall(r"\| (\d{3,4}) \| ([^|]+) \| (\d+) \| (\d+) \| ([^|]+) \|", t):
        gaps[code] = {"points": int(pts), "missing": int(miss), "ranges": [x.strip() for x in where.split(";")]}
    a["gaps"] = gaps
    units = {}
    for u, codes in re.findall(r"- `([^`]+)`: рядов \d+ \(([^)]+)\)", t):
        units[u] = sorted(c.strip() for c in codes.split(","))
    a["units"] = units
    return a


def compare_audit(c, raw, a):
    rows = []

    def row(what, mine, theirs):
        rows.append({"item": what, "mc_verify": mine, "w1_audit": theirs, "match": mine == theirs})
    for k in ("series", "values", "periods", "grid_cells", "missing_before_first", "missing_inside", "missing_after_last",
              "series_without_gaps", "series_with_gaps"):
        row(k, c[k], a[k])
    row("missing_total", c["grid_cells"] - c["values"], a["missing_total"])
    row("cyrillic_period_keys", len(raw["cyrillic_period_keys"]), a["cyrillic_period_keys"])
    row("cyrillic_period_places", raw["cyrillic_period_places"], a["cyrillic_period_places"])
    row("first_month_by_code", c["first_month"], a["first_month"])
    row("mixed_alphabet_words", raw["mixed_alphabet_words"], a["mixed_alphabet_words"])
    for code, g in sorted(c["gaps"].items()):
        ag = a["gaps"].get(code)
        row(f"gaps[{code}]", {"points": c["points"][code], "missing": g["missing"], "ranges": g["ranges"]}, ag)
    for code in sorted(set(a["gaps"]) - set(c["gaps"])):
        row(f"gaps[{code}]", None, a["gaps"][code])
    row("units", {u: sorted(v) for u, v in c["units"].items()}, a["units"])
    return rows


# ------------------------------------------------------------------------------------------ наблюдения
def check_observations(raw, obs_doc):
    S = raw["series"]
    by_name = {s["name_ru"]: code for code, s in S.items()}
    seen, mism = Counter(), []
    for r in obs_doc["records"]:
        if r["type"] != "observation":
            continue
        name = r["entity"]["product"]
        code = by_name.get(name)
        month = r["observed_period"]["start"][:7]
        problems = []
        if code is None:
            problems.append("товара нет в сыром файле")
        else:
            cell = S[code]["cells"].get(month)
            if cell is None or cell["value"] in (0, 0.0):
                problems.append("в сыром файле нет ненулевой ячейки")
            elif r["value"] != cell["value"]:
                problems.append(f"значение {r['value']} ≠ {cell['value']}")
            if r["unit"] != S[code]["unit"]:
                problems.append(f"единица {r['unit']} ≠ {S[code]['unit']}")
            loc = r["raw_ref"]["locator"]
            exp_loc = f"sdmx_data_1329.json#/0/data/{S[code]['index']}/{cell['key'] if cell else '?'}"
            if loc != exp_loc:
                problems.append(f"locator {loc} ≠ {exp_loc}")
            if r["raw_ref"]["sha256"] != "sha256:" + RAW_SHA256:
                problems.append("raw_ref.sha256 не равен хешу сырого файла")
            # конец периода — последний день месяца
            y, mth = int(month[:4]), int(month[5:])
            import calendar
            if r["observed_period"]["end"] != f"{month}-{calendar.monthrange(y, mth)[1]:02d}":
                problems.append("конец периода не последний день месяца")
        seen[(code, month)] += 1
        if problems:
            mism.append({"id": r["id"], "product": name, "month": month, "problems": problems})
    dup = [f"{k[0]} {k[1]}" for k, v in seen.items() if v > 1]
    missing = [f"{code} {mo}" for code, s in S.items() for mo, cell in s["cells"].items()
               if cell["value"] not in (0, 0.0) and (code, mo) not in seen]
    n = sum(1 for r in obs_doc["records"] if r["type"] == "observation")
    return {"observations_checked": n, "mismatches": mism, "duplicate_cells": dup, "nonzero_cells_without_record": missing}


# ---------------------------------------------------------------------------------------------- индекс
def month_range(a, b):
    y, m = int(a[:4]), int(a[5:])
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def jevons_decimal(prices_t, prices_b, base=100):
    getcontext().prec = 60
    n = len(prices_t)
    s = sum((Decimal(repr(pt)) / Decimal(repr(pb))).ln() for pt, pb in zip(prices_t, prices_b))
    return Decimal(base) * (s / n).exp()


def recompute_index(raw, spec):
    S = raw["series"]
    ix = spec["index"]
    window = month_range(ix["window_start"], ix["window_end"])
    base = ix["base_period"]
    out = {}
    for b in spec["baskets"]:
        codes = b["codes"]
        missing_codes = [c for c in codes if c not in S]
        keep, dropped = [], {}
        for c in codes:
            if c in missing_codes:
                continue
            gaps = [mo for mo in window if S[c]["cells"].get(mo, {}).get("value") in (None, 0, 0.0)]
            if gaps:
                dropped[c] = gaps
            else:
                keep.append(c)
        units_ok = all(len({S[c]["unit"]}) == 1 for c in keep)
        vals = {}
        for mo in window:
            vals[mo] = jevons_decimal([S[c]["cells"][mo]["value"] for c in keep], [S[c]["cells"][base]["value"] for c in keep], ix["base_value"])
        out[b["id"]] = {"declared_codes": codes, "kept": keep, "dropped": {c: {"name": S[c]["name_ru"], "missing_months": len(m), "first_missing": m[0], "last_missing": m[-1]} for c, m in dropped.items()},
                        "unknown_codes": missing_codes, "n": len(keep), "values": vals, "units_ok": units_ok}
    return out, window, base


def compare_index(mine, window, base, csv_path, idx_doc, raw):
    S = raw["series"]
    obs = {r["id"]: r for r in idx_doc["records"] if r["type"] == "observation"}
    calcs = {r["id"]: r for r in idx_doc["records"] if r["type"] == "calculation"}
    name_to_code = {s["name_ru"]: c for c, s in S.items()}
    rows = [ln.split(",") for ln in Path(csv_path).read_text(encoding="utf-8").strip().splitlines()]
    head, rows = rows[0], rows[1:]
    H = {h: i for i, h in enumerate(head)}
    diffs, max_rel, compared, compared_calc = [], Decimal(0), 0, 0
    id_hash_checks = Counter()
    csv_keys = set()
    for r in rows:
        month, basket, value, n, bm, cid = (r[H[k]] for k in ("month", "basket", "value", "n_products", "base_month", "calculation_id"))
        csv_keys.add((basket, month))
        m = mine.get(basket)
        if m is None or month not in m["values"]:
            diffs.append({"row": r, "problem": "нет такой корзины или месяца в пересчёте"})
            continue
        mv = m["values"][month]
        rel = abs(Decimal(value) - mv) / abs(Decimal(value))
        max_rel = max(max_rel, rel)
        compared += 1
        if rel > TOL_REL:
            diffs.append({"basket": basket, "month": month, "w1_csv": value, "mc_verify": str(mv), "rel": str(rel)})
        if int(n) != m["n"] or bm != base:
            diffs.append({"basket": basket, "month": month, "problem": f"n_products={n} (пересчёт {m['n']}), base_month={bm}"})
        c = calcs.get(cid)
        if c is None:
            diffs.append({"basket": basket, "month": month, "problem": f"нет записи calculation {cid}"})
            continue
        compared_calc += 1
        crel = abs(Decimal(repr(c["output"]["value"])) - mv) / mv
        max_rel = max(max_rel, crel)
        if crel > TOL_REL:
            diffs.append({"calculation_id": cid, "problem": f"output {c['output']['value']} vs пересчёт {mv}"})
        if c["output"]["value"] != float(value):
            diffs.append({"calculation_id": cid, "problem": f"значение в таблице {value} ≠ output {c['output']['value']}"})
        if c["function"] != {"name": "jevons_index", "version": "0.2.0"} or c["params"] != {"base": 100}:
            diffs.append({"calculation_id": cid, "problem": f"функция или параметры {c['function']} {c['params']}"})
        # состав корзины по входам: пары (t, база) в порядке объявленных кодов
        ins = c["inputs"]
        pairs = [(obs.get(ins[i]), obs.get(ins[i + 1])) for i in range(0, len(ins), 2)]
        got_codes, bad = [], []
        for pt, pb in pairs:
            if pt is None or pb is None:
                bad.append("вход не найден")
                continue
            ct, cb = name_to_code.get(pt["entity"]["product"]), name_to_code.get(pb["entity"]["product"])
            if ct != cb:
                bad.append("пара из разных товаров")
            if pt["observed_period"]["start"][:7] != month or pb["observed_period"]["start"][:7] != base:
                bad.append(f"пара {ct}: периоды {pt['observed_period']['start'][:7]}/{pb['observed_period']['start'][:7]}")
            got_codes.append(ct)
        if got_codes != m["kept"] or bad:
            diffs.append({"calculation_id": cid, "problem": "состав входов", "inputs_codes": got_codes, "expected": m["kept"], "bad": bad[:5]})
        as_of = max(obs[x]["available_at"] for x in ins if x in obs)
        if c["as_of"] != as_of:
            diffs.append({"calculation_id": cid, "problem": f"as_of {c['as_of']} ≠ max available_at {as_of}"})
        # идентификатор: calc_jevons_<корзина>_<ггггмм>_b<ггггмм>_<8 знаков sha256 списка входов>
        exp_prefix = f"calc_jevons_{basket}_{month.replace('-', '')}_b{base.replace('-', '')}_"
        if not cid.startswith(exp_prefix):
            diffs.append({"calculation_id": cid, "problem": f"префикс идентификатора, ожидался {exp_prefix}"})
        tail = cid[len(exp_prefix):]
        cands = {
            "json_compact": json.dumps(ins, separators=(",", ":"), ensure_ascii=False),
            "json_sorted_keys": json.dumps(ins, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
            "newline_join": "\n".join(ins), "comma_join": ",".join(ins),
        }
        hit = [k for k, s in cands.items() if hashlib.sha256(s.encode()).hexdigest()[:8] == tail]
        id_hash_checks[hit[0] if hit else "не воспроизведён"] += 1
    expected_keys = {(b, mo) for b in mine for mo in window}
    missing_rows = sorted(f"{b} {mo}" for b, mo in expected_keys - csv_keys)
    extra_calcs = sorted(set(calcs) - {r[H["calculation_id"]] for r in rows})
    return {"tolerance_rel": str(TOL_REL), "csv_rows": len(rows), "values_compared_csv": compared,
            "values_compared_calculation_records": compared_calc, "max_rel_difference": f"{max_rel:.3E}",
            "differences": diffs, "missing_rows": missing_rows, "calculation_records_not_in_csv": extra_calcs,
            "calculation_id_hash_rule": dict(id_hash_checks)}


REMARKS = [
    {"class": "Medium", "topic": "«объявлено до расчёта» здесь не проверяется",
     "finding": "INDEX.md ссылается на evidence/w1/index_predeclared_1329.json с хешами объявления «на момент перед первым расчётом»; "
                "этого файла в чистой комнате нет. Хеш объявления в note передачи индекса (sha256:0440542f…) совпадает с siat_1329.json, "
                "то есть подтверждено только, что расчёт сделан по этому объявлению; что объявление записано раньше расчёта и раньше "
                "просмотра уровней цен — нет. Хеш фиксирует содержимое, а не время. INDEX.md после расчёта дописан (раздел «Измерено»), "
                "поэтому его текущий sha256 (17d723e8…) не может совпасть с предварительным.",
     "proposal": "фиксировать объявление у владельца (seal) до получения снимка и предъявлять эту фиксацию с меткой времени"},
    {"class": "Medium", "topic": "выбор окна опирается на наличие данных",
     "finding": "Окно 2022-01…2026-10 выбрано по примечанию набора и по тому, что у девяти товаров значения начинаются с 2022-01 — "
                "это знание о данных (наличие значений), что INDEX.md честно говорит. Правило «товар с пропуском выпадает на всё окно» "
                "делает состав корзины зависимым от окна: следующий месяц с пропуском у любого товара пересчитает всю историю с другим n. "
                "Сейчас так выпала крупа манная (нет значений с 2024-07) — из-за неё изменились бы и все значения 2022–2024, будь окно короче.",
     "proposal": "показывать в интерфейсе состав корзины и предупреждать, что продление окна может пересмотреть весь ряд"},
    {"class": "Medium", "topic": "что экономист сочтёт слабым местом",
     "finding": "Невзвешенное среднее: в несезонной корзине 25 товаров с равным весом, из них 4 кормовых (отруби, шрот, шелуха, "
                "комбикорм — 16 % веса корзины) — это цены сельхозсырья, а не потребительских товаров; хлеб и шелуха весят одинаково. "
                "Индекс поэтому нельзя показывать как «инфляцию» или «стоимость жизни». INDEX.md это оговаривает; риск — в подписи на экране "
                "и в устной подаче. Сезонная корзина не очищена от сезонности и смещена к круглогодичным товарам (выпали арбуз и дыня).",
     "proposal": "в интерфейсе подпись «индекс цен набора 1329, без весов, не ИПЦ»; группу «без кормов» как отдельную корзину"},
    {"class": "Low", "topic": "аудит сделан по плоскому CSV, не по сырому JSON",
     "finding": "data_audit_1329.md сформирован из siat_1329_20261125.csv (sha256:04a27d45…), которого в чистой комнате нет. Все счётчики "
                "аудита совпали с пересчётом из сырого JSON, и наблюдения передачи совпали с ячейками JSON поштучно — преобразование JSON → CSV "
                "косвенно подтверждено, сам CSV не проверен."},
    {"class": "Low", "topic": "единицы по названию товара",
     "finding": "Метаданные набора дают одну единицу «В сумах за кг»; W1 ставит «сум/л» и «сум/10 шт» по названиям «(1 литр)», «(10 штук)». "
                "Прочтение разумное и совпадает с моим; на индекс не влияет (отношения внутри товара)."},
    {"class": "Low", "topic": "дата доступности",
     "finding": "available_at = retrieved_at = 2026-11-25T18:20Z для всех 2797 наблюдений, as_of всех расчётов — тот же момент: индекс за прошлые "
                "месяцы не заявляется известным в те месяцы (честно и консервативно). published_at = null, хотя в метаданных есть даты "
                "первой публикации (2022-08-10) и последнего изменения (2026-11-16): пересмотры источника снимок не показывает, revision = 0 — "
                "это «первое увиденное значение», а не «первая публикация»."},
    {"class": "Low", "topic": "утверждения о причинах",
     "finding": "В передачах W1 текстов о причинах нет (только note с описанием расчёта). В INDEX.md о выпадении арбуза и дыни сказано «сезонные "
                "разрывы» — это пересказ примечания источника («отсутствие цен … связано с фактором сезонности»), а не вывод W1; лучше ссылаться на источник."},
]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m mc_verify.real_index")
    ap.add_argument("--dir", default=str(ROOT / "real_index"))
    ap.add_argument("--out", default=str(ROOT / "evidence" / "w7" / "real_index_recalc.json"))
    ap.add_argument("--no-blackbox", action="store_true")
    a = ap.parse_args(argv)
    d = Path(a.dir)
    raw_p = d / "sdmx_data_1329.json"
    if not raw_p.exists():
        print(f"нет сырого файла {_rel(raw_p)}", file=sys.stderr)
        return 2
    files = {_rel(p): sha(p) for p in sorted(d.iterdir()) if p.is_file()}
    raw = parse_raw(raw_p)
    c = counts(raw)
    audit = parse_audit(d / "data_audit_1329.md")
    spec = json.loads((d / "siat_1329.json").read_text(encoding="utf-8"))
    obs_doc = json.loads((d / "siat_1329_observations.json").read_text(encoding="utf-8"))
    idx_doc = json.loads((d / "siat_1329_index.json").read_text(encoding="utf-8"))
    audit_rows = compare_audit(c, raw, audit)
    obs_res = check_observations(raw, obs_doc)
    idx_obs_res = check_observations(raw, {"records": [r for r in idx_doc["records"] if r["type"] == "observation"]})
    idx_obs_res.pop("nonzero_cells_without_record")
    same_as_obs = {r["id"] for r in idx_doc["records"] if r["type"] == "observation"} <= {r["id"] for r in obs_doc["records"]}
    mine, window, base = recompute_index(raw, spec)
    idx_res = compare_index(mine, window, base, d / "index_1329.csv", idx_doc, raw)
    from .checker import check_file
    checks = {}
    for name in ("siat_1329_observations.json", "siat_1329_index.json"):
        ch = check_file(d / name)
        mv = sorted({f.code for f in ch.findings})
        bb = None
        if not a.no_blackbox:
            from .blackbox import run_validator_file
            bb = sorted(run_validator_file(d / name)[1])
        checks[name] = {"mc_verify": mv, "mc_verify_output": [f.line() for f in ch.findings][:20] or ["OK"],
                        "validator": bb, "match": (mv == bb) if bb is not None else None}
    out = {
        "what": "Независимая проверка индекса W1 на реальных ценах siat.stat.uz, набор 1329",
        "command": "python -m mc_verify.real_index",
        "files_read_sha256": files,
        "raw_sha256_expected": RAW_SHA256, "raw_sha256_matches": files.get(_rel(raw_p)) == RAW_SHA256,
        "arithmetic": "Decimal, 60 знаков; значения источника — по десятичной записи; ln/exp Decimal; не jevons_index реестра",
        "tolerance": {"index_rel": str(TOL_REL), "observations": "точное равенство"},
        "raw_counts": {k: v for k, v in c.items() if k not in ("points",)},
        "raw_alphabet": {"cyrillic_period_keys": raw["cyrillic_period_keys"], "cyrillic_period_places": raw["cyrillic_period_places"],
                         "mixed_alphabet_words_in_metadata": raw["mixed_alphabet_words"]},
        "audit_comparison": {"rows": audit_rows, "differ": [r["item"] for r in audit_rows if not r["match"]],
                             "audit_source_file": audit["source_file"], "audit_source_sha256": audit["source_sha256"]},
        "observations_handoff": obs_res,
        "index_handoff_observations": dict(idx_obs_res, subset_of_observations_handoff=same_as_obs),
        "index": {"window": [window[0], window[-1]], "months": len(window), "base": base,
                  "baskets": {b: {k: v for k, v in m.items() if k != "values"} for b, m in mine.items()},
                  "comparison": idx_res},
        "contract_checks": checks,
        "substantive_remarks": REMARKS,
        "received_ready": ["INDEX.md и siat_1329.json — определение и корзины (спецификация W1)", "data_audit_1329.md, index_1329.csv, обе передачи — результаты W1 для сравнения"],
        "recomputed_here": ["разбор сырого JSON: ряды, периоды, нули, ключи с кириллицей, единицы, первые месяцы, пропуски",
                            "сверка всех 2797 наблюдений с ячейками и обратная проверка ненулевых ячеек",
                            "состав корзин по правилу окна и все значения индекса (Decimal), as_of, состав входов, правило идентификатора"],
        "not_checked": ["предварительная фиксация объявления (evidence/w1/index_predeclared_1329.json нет)", "плоский CSV W1 и манифест снимка",
                        "лицензия источника (siat_1329_20261125.LICENSE.txt нет)", "подлинность снимка относительно сайта (сеть запрещена)",
                        "evidence/w1/index_1329_report.json (отчёт о выпавших товарах) — не предъявлен; выпавшие пересчитаны самостоятельно"],
    }
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"raw_sha_ok": out["raw_sha256_matches"], "audit_differ": out["audit_comparison"]["differ"],
                      "obs_checked": obs_res["observations_checked"], "obs_mismatch": len(obs_res["mismatches"]),
                      "cells_without_record": len(obs_res["nonzero_cells_without_record"]),
                      "index_compared": idx_res["values_compared_csv"], "max_rel": idx_res["max_rel_difference"],
                      "index_diffs": len(idx_res["differences"]), "id_rule": idx_res["calculation_id_hash_rule"],
                      "dropped": {b: list(m["dropped"]) for b, m in mine.items()}, "n": {b: m["n"] for b, m in mine.items()},
                      "checks": {k: (v["mc_verify"], v["validator"]) for k, v in checks.items()}}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
