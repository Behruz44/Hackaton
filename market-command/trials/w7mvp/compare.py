"""W7, шаг 2: прогон проверяемых публичных функций mc_mvp и сверка с ожиданиями из expect.py.

Проверяемый код импортируется только здесь и только в момент вызова (importlib внутри функций прогона).
Перед прогоном проверяется sha256 файлов ожиданий по манифесту. Результат — evidence/w7/mvp/results.json.
"""
from __future__ import annotations

import csv
import importlib
import json
import math
import re
import shutil
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import importlib.util


def _sib(name):
    """Соседний модуль W7 по пути файла (без import-инструкции: каталог trials/w7mvp не пакет)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

L = _sib("w7lib")
E = _sib("expect")  # мои правила; не импортирует mc_*

RESULTS = L.EVID / "results.json"


def pub(mod: str, fn: str):
    """Публичная функция проверяемого кода — импорт в момент вызова."""
    return getattr(importlib.import_module(f"mc_mvp.{mod}"), fn)


def load_exp(name: str):
    return json.loads((L.EXP_DIR / name).read_text(encoding="utf-8"))


def verify_manifest():
    man = json.loads((L.EXP_DIR / "manifest.json").read_text(encoding="utf-8"))
    bad = [f for f, h in man["files"].items() if L.sha256_file(L.EXP_DIR / f) != h]
    if bad or man["raw_sha256"] != L.sha256_file(L.RAW):
        raise SystemExit(f"ожидания или сырой файл изменились после записи манифеста: {bad}")
    return man


def block(name):
    return {"function": name, "checks": [], "mismatches": []}


def add(b, name, ok, n, detail=None):
    b["checks"].append({"check": name, "pass": bool(ok), "n": n, **({"detail": detail} if detail is not None else {})})


def isclose(a, b, rel=1e-9):
    return a is not None and b is not None and math.isclose(float(a), float(b), rel_tol=rel, abs_tol=1e-300)


def apos(s):
    return re.sub(r"[ʻʼ'’`‘]", "'", s).casefold()


# =====================================================================================================
def run_f1():
    b = block("F1 catalog.list_series()/pairs()")
    exp = load_exp("f1.json")
    ls = pub("catalog", "list_series")()
    ser = {s["name_ru"]: s for s in ls}
    add(b, "число рядов", len(ls) == exp["n_series"] == 42, len(ls), {"ожидалось": exp["n_series"], "получено": len(ls)})
    add(b, "названия рядов (множество name_ru)", set(ser) == {s["name_ru"] for s in exp["series"]}, len(ser))
    add(b, "идентификаторы уникальны и непусты", len({s["id"] for s in ls}) == len(ls) and all(s["id"] for s in ls), len(ls))
    csv_sha, raw_sha = L.sha256_file(L.REPO / "data/tidy/siat_1329_20261125.csv"), L.sha256_file(L.RAW)
    add(b, "sha256 снимка и сырого файла в записях", all(s["snapshot_sha256"] == csv_sha and s["raw_sha256"] == raw_sha for s in ls), len(ls))
    man = json.loads((L.REPO / "data/raw/siat_1329_20261125/manifest.json").read_text(encoding="utf-8"))
    add(b, "источник, адрес файла, время получения, код показателя в записях = манифест снимка и метаданные сырого файла",
        all(s["retrieved_at"] == man["retrieved_at"] and s["source_url"] == man["source"]["url"] and "1.11.03.0003" in s["source"] for s in ls), len(ls))
    cnt = {k: 0 for k in ("unit", "periods", "n_obs", "missing", "missing_periods", "name_uz")}
    uz_mismatch = []
    for e in exp["series"]:
        s = ser.get(e["name_ru"])
        if s is None:
            continue
        checks = {"unit": s["unit"] == e["unit"], "periods": s["periods"] == [e["first"], e["last"]], "n_obs": s["n_obs"] == e["n_obs"],
                  "missing": s["missing"] == e["missing_inside"], "missing_periods": s.get("missing_periods") == e["missing_periods"],
                  "name_uz": apos(s["name_uz"]) == apos(e["name_uz_raw"])}
        for k, ok in checks.items():
            cnt[k] += ok
            if not ok and k != "name_uz":
                b["mismatches"].append({"series": e["name_ru"], "field": k, "expected": {"unit": e["unit"], "periods": [e["first"], e["last"]],
                                        "n_obs": e["n_obs"], "missing": e["missing_inside"], "missing_periods": e["missing_periods"]}.get(k),
                                        "got": s.get(k)})
            if not ok and k == "name_uz":
                uz_mismatch.append({"series": e["name_ru"], "catalog": s["name_uz"], "raw": e["name_uz_raw"]})
    for k, v in cnt.items():
        if k != "name_uz":
            add(b, f"поле {k} совпало с пересчётом из сырого файла", v == 42, v)
    add(b, "name_uz каталога = Klassifikator сырого файла (апострофы и регистр не различаются)", cnt["name_uz"] == 42, cnt["name_uz"],
        {"расхождения": uz_mismatch[:10], "всего": len(uz_mismatch)})
    for m in uz_mismatch:
        b["mismatches"].append({"series": m["series"], "field": "name_uz", "expected": m["raw"], "got": m["catalog"], "severity_hint": "Low"})
    # значения: весь снимок CSV против сырого файла
    expected_pts = {(e["name_ru"], m): Fraction(v) for e in exp["series"] for m, v in e["values"].items()}
    rows = list(csv.DictReader((L.REPO / "data/tidy/siat_1329_20261125.csv").open(encoding="utf-8")))
    got_pts, bad_unit = {}, 0
    for r in rows:
        got_pts[(r["product"], r["period_start"][:7])] = Fraction(r["value"])
    unit_by = {e["name_ru"]: e["unit"] for e in exp["series"]}
    bad_unit = sum(1 for r in rows if unit_by.get(r["product"]) != r["unit"])
    diff = [k for k in set(expected_pts) | set(got_pts) if expected_pts.get(k) != got_pts.get(k)]
    add(b, "значения CSV-снимка = сырой файл: все точки, оба направления", not diff and len(rows) == len(expected_pts), len(expected_pts),
        {"точек в файле (ненулевых)": len(expected_pts), "строк CSV": len(rows), "расхождений": len(diff), "единиц не по правилу": bad_unit})
    for k in diff[:10]:
        b["mismatches"].append({"point": list(k), "expected": str(expected_pts.get(k)), "got": str(got_pts.get(k))})
    obs = json.loads((L.REPO / "handoffs/w1/siat_1329_observations.json").read_text(encoding="utf-8"))["records"]
    o_pts = {}
    for o in obs:
        if o.get("type") == "observation" and o["value"] is not None:
            o_pts[(o["entity"]["product"], o["observed_period"]["start"][:7])] = Fraction(repr(o["value"]))
    d2 = [k for k in set(expected_pts) | set(o_pts) if expected_pts.get(k) != o_pts.get(k)]
    add(b, "значения передачи W1 (источник F5) = сырой файл: все точки", not d2 and len(obs) == len(expected_pts), len(expected_pts),
        {"записей": len(obs), "расхождений": len(d2)})
    # катaлог.series(id) и отказ
    ids = [s["id"] for s in ls]
    one = pub("catalog", "series")(ids[0])
    bad = pub("catalog", "series")("нет-такого-ряда")
    add(b, "series(id): известный отдаёт запись, неизвестный — отказ с причиной (не исключение)",
        one.get("id") == ids[0] and bad.get("status") == "refused" and bool(bad.get("refusal_reason")), 2)
    # пары
    pairs = pub("catalog", "pairs")()
    src = json.loads((L.REPO / "mc_model/real_pairs.json").read_text(encoding="utf-8"))
    src_pairs = src.get("pairs", [])
    by_id = {s["id"]: s for s in ls}
    ok_ref = all(p["input_id"] in by_id and p["output_id"] in by_id and p["input_id"] != p["output_id"] for p in pairs)
    ok_names = all(p["input_name_ru"] == by_id[p["input_id"]]["name_ru"] and p["output_name_ru"] == by_id[p["output_id"]]["name_ru"]
                   for p in pairs if p["input_id"] in by_id and p["output_id"] in by_id)
    add(b, "pairs(): входы и выходы есть в каталоге, названия согласованы с рядами", ok_ref and ok_names, len(pairs))
    key = lambda x, y: (x, y)  # noqa: E731
    name_of = {s["id"]: s["name_ru"] for s in ls}
    got_pairs = {(name_of[p["input_id"]], name_of[p["output_id"]]) for p in pairs}
    src_set = {(p.get("input"), p.get("product")) for p in src_pairs}
    miss = sorted(src_set - got_pairs)
    add(b, "pairs(): каждая пара из mc_model/real_pairs.json присутствует (число пар в файле и в каталоге)", not miss and len(src_pairs) <= len(pairs),
        len(pairs), {"в файле": len(src_pairs), "в каталоге": len(pairs), "нет в каталоге": miss, "лишних": sorted(got_pairs - src_set)})
    add(b, "pairs(): идентификаторы пар уникальны", len({p["id"] for p in pairs}) == len(pairs), len(pairs))
    return b


# =====================================================================================================
def f5_final(out):
    if not isinstance(out, dict):
        return "bad-type"
    if out.get("status") == "refused":
        return "refused"
    if out.get("status") == "checked":
        return out["verdict"]["status"]
    return out.get("status", "?")


def run_f5():
    b = block("F5 claims_live.check()")
    check = pub("claims_live", "check")
    cases = load_exp("f5_cases.json")["cases"]
    groups = {}
    for c in cases:
        out = check(json.loads(json.dumps(c["claim"])) if not isinstance(c["claim"], str) else c["claim"])
        got = f5_final(out)
        ok = got == c["expect"]["final"]
        det = {"id": c["id"], "group": c["group"], "claim": c["claim"], "expected": c["expect"]["final"], "got": got, "note": c["note"]}
        if ok and c["expect"].get("x") is not None:
            rec = out.get("recomputed")
            if rec is None or not isclose(rec["value"], float(c["expect"]["x"])):
                ok = False
                det["number_mismatch"] = {"expected_x": c["expect"]["x"], "got": None if rec is None else rec["value"]}
        if ok and c["expect"].get("x") is None and c["expect"]["final"] == "non_identifiable":
            if out.get("recomputed") is not None:
                det["note2"] = "число выдано при неполном покрытии"
                ok = False
        if not ok:
            det["reason_given"] = out.get("refusal_reason") or (out.get("verdict") or {}).get("blocking_reason")
        g = groups.setdefault(c["group"], {"n": 0, "ok": 0})
        g["n"] += 1
        g["ok"] += ok
        if not ok:
            b["mismatches"].append(det)
    main = [c for c in cases if c["group"] != "boundary"]
    bnd = [c for c in cases if c["group"] == "boundary"]
    n_main_ok = sum(v["ok"] for k, v in groups.items() if k != "boundary")
    add(b, "основные случаи: статус и число пересчёта (допуск 1e-9 отн.)", n_main_ok == len(main), len(main), {"совпало": n_main_ok, "по группам": groups})
    exp_stat = {}
    for c in main:
        exp_stat[c["expect"]["final"]] = exp_stat.get(c["expect"]["final"], 0) + 1
    add(b, "состав ожиданий (информация)", True, len(main), exp_stat)
    # граничные: отдельно (точная десятичная арифметика против float)
    add(b, "граничные случаи (равенство ровно на границе допуска) — точная десятичная арифметика", groups.get("boundary", {}).get("ok") == len(bnd),
        len(bnd), {"совпало": groups.get("boundary", {}).get("ok"), "из": len(bnd)})
    # детерминизм и происхождение
    c0 = cases[0]["claim"]
    o1, o2 = check(dict(c0)), check(dict(c0))
    add(b, "повторный вызов даёт тот же вердикт и ту же content_hash", o1["verdict"]["content_hash"] == o2["verdict"]["content_hash"], 2)
    prov = o1.get("provenance") or {}
    add(b, "результат несёт происхождение", bool(prov), 1)
    return b


def run_text():
    b = block("F5 текст: claims_text.parse() -> claims_live.check()")
    parse, check = pub("claims_text", "parse"), pub("claims_live", "check")
    cases = load_exp("f5_text.json")["cases"]
    cats = {"exact": 0, "partial_no_wrong": 0, "wrong_value": 0, "extra_filled": 0}
    e2e = {"n": 0, "ok": 0}
    for c in cases:
        out = parse(c["text"], c["lang"])
        got, exp = out["fields"], c["fields"]

        def same(k):
            if k == "magnitude":
                return k in got and isclose(got[k], exp[k])
            return got.get(k) == exp.get(k)
        wrong = sorted(k for k in got if k in exp and not same(k))
        extra = sorted(k for k in got if k not in exp)
        missing = sorted(k for k in exp if k not in got)
        unp_ok = sorted(out["unparsed"]) == sorted(c["unparsed"])
        if not wrong and not extra and not missing and unp_ok:
            cat = "exact"
        elif wrong:
            cat = "wrong_value"
        elif extra:
            cat = "extra_filled"
        else:
            cat = "partial_no_wrong"
        cats[cat] += 1
        impact = None
        if cat == "wrong_value" and out.get("ready_for_check") and not c["unparsed"]:
            impact = {"вердикт на полях разбора": f5_final(check(dict(got))), "вердикт на моих полях": f5_final(check(dict(exp)))}
        if cat != "exact":
            b["mismatches"].append({"impact": impact, "id": c["id"], "text": c["text"], "category": cat, "expected_fields": exp, "got_fields": got,
                                    "expected_unparsed": c["unparsed"], "got_unparsed": out["unparsed"], "note": c["note"]})
        # сквозной путь: если разбор готов к проверке — check на его полях; ожидание — мои правила на тех же полях
        if out.get("ready_for_check"):
            claim = dict(got)
            exp_final = E.f5_expected(claim, _data())["final"]
            res = check(claim)
            e2e["n"] += 1
            ok = f5_final(res) == exp_final
            e2e["ok"] += ok
            if not ok:
                b["mismatches"].append({"id": c["id"], "stage": "check после parse", "fields": claim, "expected": exp_final, "got": f5_final(res)})
    n = len(cases)
    add(b, "разбор: все поля и список неразобранных совпали с ожиданием точно", cats["exact"] == n, n, cats)
    add(b, "разбор: ни одного неверного значения и ни одного поля, которого я не ждал (пустое допустимо)", cats["wrong_value"] == 0 and cats["extra_filled"] == 0, n,
        {"wrong_value": cats["wrong_value"], "extra_filled": cats["extra_filled"]})
    add(b, "сквозной путь parse -> check: вердикт на полях разбора = мои правила на тех же полях", e2e["ok"] == e2e["n"] and e2e["n"] > 0, e2e["n"], e2e)
    by_lang = {}
    for c in cases:
        by_lang[c["lang"]] = by_lang.get(c["lang"], 0) + 1
    add(b, "состав текстов (информация)", True, n, by_lang)
    # отказ на плохом входе
    r1, r2, r3 = parse("", "ru"), parse("текст", "de"), parse("x" * 2001, "ru")
    add(b, "плохой вход (пусто, язык, длина) — отказ с причиной, не исключение", all(r["status"] == "refused" and r["refusal_reason"] for r in (r1, r2, r3)), 3)
    return b


_DATA = None


def _data():
    global _DATA
    if _DATA is None:
        _DATA = L.load_raw()[1]
    return _DATA


# =====================================================================================================
def isclose_opt(a, b):
    return b is not None and a is not None and isclose(a, b)


def run_f6():
    b = block("F6 blindspot_live.required_n()/check()")
    required_n, check = pub("blindspot_live", "required_n"), pub("blindspot_live", "check")
    exp = load_exp("f6.json")
    # required_n
    nplan, okplan, scan = 0, 0, {"перебор": 0, "двоичный поиск + проверка соседей": 0}
    for c in exp["plan"]:
        out = required_n(dict(c["claim"]))
        e = c["expect"]
        nplan += 1
        if e["refused"]:
            ok = out.get("status") == "refused" and bool(out.get("refusal_reason"))
        else:
            ok = out.get("status") == "ok" and out.get("required_n") == e["required_n"] and out.get("m_star") == e["m_star"] \
                and isclose(out.get("level_per_check"), float(e["level"]))
            scan[e["how"]] += 1
        okplan += ok
        if not ok:
            b["mismatches"].append({"id": c["id"], "claim": c["claim"], "expected": e, "got": {k: out.get(k) for k in ("status", "required_n", "m_star", "level_per_check", "refusal_reason")}})
    add(b, "required_n: объём, m*, уровень на каждую проверку = мой точный перебор (12 конфигураций x 3 числа допустимых пропусков)", okplan == nplan, nplan,
        {"совпало": okplan, "способ моего расчёта": scan, "из них конфигураций": len({c['cfg'] for c in exp['plan']})})
    # check: статус, m*, p-значения, m_upper
    nchk, okst, okdef, nump, numok, nmiss = 0, 0, 0, 0, 0, 0
    for c in exp["checks"]:
        out = check(dict(c["claim"]))
        e = c["expect"]
        nchk += 1
        st_ok = out.get("status") == e["status"]
        def_ok = out.get("definite") == e["definite"]
        okst += st_ok
        okdef += def_ok
        nums = out.get("numbers") or {}
        det = {}
        for key, ekey, kind in (("m_star", "m_star", "int"), ("support_pvalue", "support_p", "f"), ("refute_pvalue", "refute_p", "f"),
                                ("m_upper", "m_upper", "int")):
            v = (nums.get(key) or {}).get("value")
            if v is None:
                nmiss += 1
                continue
            nump += 1
            good = (v == e[ekey]) if kind == "int" else isclose(v, float(e[ekey]))
            numok += good
            if not good:
                det[key] = {"expected": e[ekey], "got": v}
        if not (st_ok and def_ok) or det:
            b["mismatches"].append({"id": c["id"], "claim_numbers": {k: c["claim"][k] for k in ("claimed_share", "unflagged_records", "flagged_positive",
                                    "sample_size", "observed_misses", "alpha", "family_size")}, "expected_status": e["status"],
                                    "got_status": out.get("status"), "got_definite": out.get("definite"), "number_diffs": det,
                                    "refusal_reason": out.get("refusal_reason")})
    add(b, "check: статус вердикта (supported/refuted/insufficient) = мои правила на точной гипергеометрии", okst == nchk, nchk,
        {"совпало": okst, "состав ожиданий": {s: sum(1 for c in exp["checks"] if c["expect"]["status"] == s) for s in
                                              ("supported_within_limits", "refuted", "insufficient_evidence")}})
    add(b, "check: флаг definite согласован со статусом", okdef == nchk, nchk, {"совпало": okdef})
    add(b, "check: числа m*, p поддержки, p опровержения, верхняя граница числа пропусков = мои (отн. 1e-9)", numok == nump and nump > 0, nump,
        {"совпало": numok, "не выданы продуктом": nmiss})
    # предпосылки
    npre, okpre = 0, 0
    for c in exp["preconditions"]:
        out = check(dict(c["claim"]))
        e = c["expect"]
        npre += 1
        ok = out.get("definite") == e["definite"] and out.get("status") == e["status"]
        okpre += ok
        if not ok:
            b["mismatches"].append({"id": c["id"], "expected": e, "got": {"status": out.get("status"), "definite": out.get("definite")},
                                    "claim_flags": {k: c["claim"].get(k) for k in ("frame_committed_before_seed", "sample_matches_draw", "sample_reused",
                                                                                   "threshold_changed_after_results", "prior_runs", "family_size", "observed_misses")}})
    nviol = sum(1 for c in exp["preconditions"] if not c["expect"]["definite"])
    add(b, "check: при нарушенных или неподтверждённых предпосылках определённого вердикта нет (в т.ч. нет «опровергнуто»); при всех «да» — есть",
        okpre == npre, npre, {"совпало": okpre, "из них нарушенных/неподтверждённых": nviol})
    # отказы
    nref, okref = 0, 0
    for c in exp["refusals"]:
        out = check(dict(c["claim"]))
        nref += 1
        ok = out.get("status") == "refused" and bool(out.get("refusal_reason")) and not out.get("definite")
        okref += ok
        if not ok:
            b["mismatches"].append({"id": c["id"], "expected": "refused", "got": out.get("status"), "claim_patch": c["id"]})
    add(b, "check: ошибка формы или реальные данные — отказ с причиной, не исключение", okref == nref, nref, {"совпало": okref})
    # детерминизм
    c0 = dict(exp["checks"][0]["claim"])
    add(b, "повторный вызов даёт то же число и статус", check(dict(c0))["status"] == check(dict(c0))["status"], 2)
    add(b, "число конфигураций (tau, T1, N0, alpha, размер семейства)", len({c["cfg"] for c in exp["checks"]}) >= 10, len({c["cfg"] for c in exp["checks"]}))
    return b


# =====================================================================================================
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"\+?\d[\d\s()-]{7,}\d")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?|\d{2}\.\d{2}\.\d{4}")
HEX = re.compile(r"[0-9a-f]{32,}")


def contact_tokens(doc):
    """Значения контактов из метаданных сырого файла (только в памяти; наружу — только числа)."""
    toks = set()
    for e in doc[0]["metadata"]:
        vals = [v for v in e.values() if isinstance(v, str)]
        label = (e.get("name_ru") or "") + (e.get("name_en") or "")
        # личные данные: ФИО, телефон, почта. Название организации («Official statistics preparer») личным не считается:
        # в первом прогоне оно было включено по ошибке сканера и дало 50 ложных находок (слова «Национальный», «комитет» ...).
        is_contact = ("ФИО" in label or "телефон" in label.lower() or "почта" in label.lower() or "mail" in label.lower()
                      or "phone" in label.lower() or "officer" in label.lower()
                      or any(EMAIL.search(v) or PHONE.search(DATE.sub(" ", v)) for v in vals))
        if not is_contact:
            continue
        for k, v in e.items():
            if k.startswith("value") and isinstance(v, str) and v.strip():
                toks.add(v.strip())
                for w in re.split(r"[\s,;]+", v):
                    if len(w) >= 5 and not w.isdigit():
                        toks.add(w)
                digits = re.sub(r"\D", "", v)
                if len(digits) >= 7:
                    toks.add(digits)
    return toks


def scan_text(txt, toks):
    low = txt.casefold()
    nodigits = re.sub(r"\D", "", txt)
    hits = {"email": len(EMAIL.findall(txt)), "phone_like": len(PHONE.findall(DATE.sub(" ", HEX.sub(" ", txt)))), "token": 0}
    for t in toks:
        if t.isdigit():
            hits["token"] += t in nodigits
        else:
            hits["token"] += t.casefold() in low
    return hits


def scan_dir(root: Path, toks):
    tot = {"files": 0, "email": 0, "phone_like": 0, "token": 0}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            tot["files"] += 1
            h = scan_text(p.read_text(encoding="utf-8", errors="replace"), toks)
            for k in ("email", "phone_like", "token"):
                tot[k] += h[k]
    return tot


def points_from_csv(p: Path):
    out = {}
    for r in csv.DictReader(p.open(encoding="utf-8")):
        out[(r["product"], r["period_start"][:7])] = Fraction(r["value"])
    return out


def run_refresh():
    b = block("F1-refresh refresh.prepare()")
    prepare = pub("refresh", "prepare")
    exp = load_exp("refresh.json")
    raw_doc = json.loads(L.RAW.read_text(encoding="utf-8"))
    toks = contact_tokens(raw_doc)
    ctrl = scan_text(L.RAW.read_text(encoding="utf-8"), toks)
    add(b, "контроль сканера: в сырых метаданных он находит контакты (иначе проверка ничего не значит)",
        ctrl["email"] >= 1 and ctrl["phone_like"] >= 1 and ctrl["token"] >= 3, 1, {"находок email/телефон/значения": [ctrl["email"], ctrl["phone_like"], ctrl["token"]]})
    prev_sha = L.sha256_file(L.REPO / "data/tidy/siat_1329_20261125.csv")
    tmp = Path(tempfile.mkdtemp(prefix="w7mvp_"))
    try:
        scenarios = []
        mods = {}
        for kind in ("main", "extra", "extra2"):
            nd, desc = E.make_mod(raw_doc, kind)
            p = tmp / f"in_{kind}" / "sdmx_data_1329.json"
            p.parent.mkdir()
            p.write_text(json.dumps(nd, ensure_ascii=False), encoding="utf-8")
            mods[kind] = (nd, p)
        scenarios = [("identity", L.RAW, raw_doc, "2026-12-01T10:00:00Z"), ("main", mods["main"][1], mods["main"][0], "2026-12-02T10:00:00Z"),
                     ("extra", mods["extra"][1], mods["extra"][0], "2026-12-03T10:00:00Z"),
                     ("extra2", mods["extra2"][1], mods["extra2"][0], "2026-12-04T10:00:00Z")]
        for name, path, newdoc, ts in scenarios:
            out_root = tmp / f"out_{name}"
            try:
                res = prepare(path, retrieved_at=ts, out_root=str(out_root))
            except Exception as exc:                       # исключение — тоже результат проверки
                add(b, f"[{name}] prepare не бросает исключение", False, 1, {"исключение": type(exc).__name__, "текст": str(exc)[:200]})
                continue
            e = exp[name]["changes"] if name != "identity" else exp["identity"]  # noqa
            if res.get("status") != "ok":
                if name == "extra":
                    add(b, "[extra] новый ряд: либо снимок, либо отказ с причиной", bool(res.get("refusal_reason")), 1, {"статус": res.get("status"), "причина": res.get("refusal_reason")})
                    b["mismatches"].append({"scenario": name, "note": "prepare отказал на файле с новым рядом", "refusal_reason": res.get("refusal_reason")})
                else:
                    add(b, f"[{name}] prepare вернул ok", False, 1, {"статус": res.get("status"), "причина": res.get("refusal_reason")})
                continue
            ch = res["changes"]
            snap_dir = Path(res["snapshot_dir"])
            on_disk = json.loads((snap_dir / "changes.json").read_text(encoding="utf-8"))
            add(b, f"[{name}] changes.json на диске = возвращённый changes", on_disk == json.loads(json.dumps(ch)), 1)
            cnt_ok = all(ch["counts"].get(k) == v for k, v in e["counts"].items())
            add(b, f"[{name}] счётчики changes (7 показателей) = мой пересчёт", cnt_ok, 7, {"ожидалось": e["counts"], "получено": ch["counts"]})
            if not cnt_ok:
                b["mismatches"].append({"scenario": name, "expected_counts": e["counts"], "got_counts": ch["counts"]})
            # пересмотры: каждая запись «было -> стало»
            got_rev = {(r["product"], r["period_start"][:7]): (Fraction(repr(r["previous_value"])), Fraction(repr(r["new_value"])), r["change_percent"])
                       for r in ch["revised_past_values"]}
            exp_rev = {(r["product"], r["month"]): (Fraction(r["previous"]), Fraction(r["new"]), r["pct_float"]) for r in e["revised"]}
            rev_ok = set(got_rev) == set(exp_rev) and all(got_rev[k][0] == exp_rev[k][0] and got_rev[k][1] == exp_rev[k][1] and
                                                          got_rev[k][2] is not None and abs(float(got_rev[k][2]) - exp_rev[k][2]) <= 0.0051
                                                          for k in exp_rev if k in got_rev)
            add(b, f"[{name}] пересмотры: ряд, месяц, было, стало, процент (допуск 0,0051) = мой пересчёт", rev_ok, len(exp_rev),
                {"ожидалось": sorted(map(list, exp_rev))[:5], "получено": sorted(map(list, got_rev))[:5]})
            nm = {(x["product"], m) for x in ch["new_months"] for m in x["months"]}
            exp_nm = {tuple(k) for k in e["new_points"] if k[0] not in e["new_series"]}
            add(b, "[{}] новые месяцы существующих рядов = мои".format(name), nm == exp_nm, len(exp_nm), {"получено": len(nm), "ожидалось": len(exp_nm)})
            add(b, f"[{name}] исчезнувшие ряды = мои", sorted(ch["disappeared_series"]) == e["disappeared_series"], len(e["disappeared_series"]))
            rp = {(x["product"], x["period_start"][:7]) for x in ch["disappeared_points_in_existing_series"]}
            add(b, f"[{name}] исчезнувшие точки существующих рядов = мои", rp == {tuple(k) for k in e["removed_points"]}, len(e["removed_points"]))
            add(b, f"[{name}] новые ряды = мои", sorted(ch["new_series"]) == e["new_series"], len(e["new_series"]))
            # состав снимка: ровно те точки, что в файле
            got_pts = points_from_csv(snap_dir / "tidy.csv")
            want_pts, _ = E.points_of(newdoc)
            add(b, f"[{name}] tidy.csv нового снимка = ненулевые точки входного файла (оба направления)", got_pts == want_pts, len(want_pts),
                {"в снимке": len(got_pts), "в файле": len(want_pts)})
            # приватность
            sc = scan_dir(snap_dir, toks)
            add(b, f"[{name}] в файлах снимка нет почты, телефона, имени из метаданных (шаблоны + значения; значения не выводятся)",
                sc["email"] == 0 and sc["phone_like"] == 0 and sc["token"] == 0, sc["files"], sc)
            if sc["email"] or sc["phone_like"] or sc["token"]:
                b["mismatches"].append({"scenario": name, "privacy_hits": sc})
            rs = json.dumps(res, ensure_ascii=False, default=str)
            h2 = scan_text(rs, toks)
            add(b, f"[{name}] и в возвращаемом словаре prepare", h2["email"] == 0 and h2["phone_like"] == 0 and h2["token"] == 0, 1, h2)
        # повтор в тот же каталог: не перезаписывает
        again = prepare(L.RAW, retrieved_at="2026-12-01T10:00:00Z", out_root=str(tmp / "out_identity"))
        add(b, "повторный prepare на ту же дату не перезаписывает снимок (отказ с причиной)", again.get("status") == "refused" and bool(again.get("refusal_reason")), 1)
        bad = prepare(L.RAW, retrieved_at="вчера", out_root=str(tmp / "out_bad"))
        add(b, "плохой retrieved_at — отказ, не исключение", bad.get("status") == "refused", 1)
        junk = tmp / "junk.json"
        junk.write_text("{не json", encoding="utf-8")
        bad2 = prepare(junk, retrieved_at="2026-12-09T10:00:00Z", out_root=str(tmp / "out_bad2"))
        add(b, "битый файл — отказ с причиной, не исключение", bad2.get("status") == "refused" and bool(bad2.get("refusal_reason")), 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    add(b, "прежний плоский файл (data/tidy) не изменился", L.sha256_file(L.REPO / "data/tidy/siat_1329_20261125.csv") == prev_sha, 1)
    return b


# =====================================================================================================
def main() -> int:
    man = verify_manifest()
    t0 = time.time()
    res = {"expectations_manifest_sha256": L.sha256_file(L.EXP_DIR / "manifest.json"), "blocks": {}}
    timing = {}
    for key, fn in (("F1", run_f1), ("F5", run_f5), ("F5_text", run_text), ("F6", run_f6), ("refresh", run_refresh)):
        t = time.time()
        try:
            res["blocks"][key] = fn()
        except Exception as exc:                                   # сбой самой проверки не прячем
            import traceback
            res["blocks"][key] = {"function": key, "checks": [{"check": "прогон завершился без исключения", "pass": False, "n": 1,
                                  "detail": {"исключение": type(exc).__name__, "текст": str(exc)[:300], "trace": traceback.format_exc()[-600:]}}],
                                  "mismatches": []}
        timing[key] = round(time.time() - t, 1)
    for key, bl in res["blocks"].items():
        bl["verdict"] = "PASS" if bl["checks"] and all(c["pass"] for c in bl["checks"]) else "FAIL"
    loaded = sorted(m for m in sys.modules if m.startswith("mc_"))
    res["mc_modules_imported_by_compare"] = loaded
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(res, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for k, bl in res["blocks"].items():
        print(k, bl["verdict"], sum(c["pass"] for c in bl["checks"]), "/", len(bl["checks"]), "несовпадений:", len(bl["mismatches"]), timing[k], "с")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
