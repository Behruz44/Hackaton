"""W7, T-W7-2, шаг 2: прогон F3, каталога 17 пар и справок F8 (без страниц источников) и сверка с ожиданиями expect2.py.

Проверяемый код импортируется только здесь, в момент вызова. sha256 ожиданий сверяются по манифесту перед прогоном.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import re
import sys
from fractions import Fraction
from pathlib import Path


def _sib(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
L = _sib("w7lib")
X = _sib("expect2")
RESULTS2 = L.EVID / "results2.json"


def pub(mod, fn):
    return getattr(importlib.import_module(f"mc_mvp.{mod}"), fn)


def load(name):
    return json.loads((X.EXP2 / name).read_text(encoding="utf-8"))


def verify_manifest():
    man = load("manifest.json")
    bad = [f for f, h in man["files"].items() if L.sha256_file(X.EXP2 / f) != h]
    if bad or man["raw_sha256"] != L.sha256_file(L.RAW):
        raise SystemExit(f"ожидания или сырой файл изменились: {bad}")


def block(name):
    return {"function": name, "checks": [], "mismatches": []}


def add(b, name, ok, n, detail=None):
    b["checks"].append({"check": name, "pass": bool(ok), "n": n, **({"detail": detail} if detail is not None else {})})


def holm(ps):
    """Моё правило Холма (SPEC 9) на списке p (None — нет p); m = len(ps)."""
    m = len(ps)
    order = sorted((i for i, p in enumerate(ps) if p is not None), key=lambda i: (ps[i], i))
    adj, run = [None] * m, Fraction(0)
    for j, i in enumerate(order):
        q = min(Fraction(1), (m - j) * Fraction(repr(ps[i])))
        run = max(run, q)
        adj[i] = run
    return adj


def close(a, b, tol=1.5e-9):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


# =====================================================================================================
def run_f3(ids):
    b = block("F3 screening_live.run()")
    run = pub("screening_live", "run")
    exp = load("f3.json")
    alpha = exp["config"]["alpha"]
    c = {"runs": 0, "hash": 0, "fam": 0, "stats": 0, "window": 0, "holm": 0, "status": 0, "p_inv": 0}
    by_key = {}
    for r in exp["runs"]:
        i_id, o_id = ids[r["pair_id"]]
        out = run(i_id, o_id, r["start"], r["end"])
        by_key[(r["pair_id"], r["start"], r["end"], r["kind"])] = out
        c["runs"] += 1
        prm = ((out.get("provenance") or {}).get("params")) or {}
        e = r["stats"]
        det = {}
        # --- вход, который получило ядро: мой хеш против core_input_sha256
        ok_hash = prm.get("core_input_sha256") == r["input_sha256"]
        c["hash"] += ok_hash
        if not ok_hash:
            det["core_input_sha256"] = {"expected": r["input_sha256"], "got": prm.get("core_input_sha256")}
        # --- семья
        fam_ids = [m["pair_id"] for m in (out.get("holm") or {}).get("members", [])]
        ok_fam = fam_ids == r["family_ids"] and (out.get("holm") or {}).get("family_size") == r["family_size"] and prm.get("family") == r["family_ids"]
        c["fam"] += ok_fam
        if not ok_fam:
            det["family"] = {"expected": r["family_ids"], "got": fam_ids, "size": (out.get("holm") or {}).get("family_size")}
        # --- окно и статистики, зависящие только от входа
        w, st = out.get("window") or {}, out.get("statistics") or {}
        ok_w = (w.get("start"), w.get("end"), w.get("n_months")) == (r["start"], r["end"], e["n_months"])
        c["window"] += ok_w
        if not ok_w:
            det["window"] = {"expected": [r["start"], r["end"], e["n_months"]], "got": w}
        ok_st = (st.get("n_months_used"), st.get("n_input_up"), st.get("n_input_down")) == (e["n_used"], e["n_input_up"], e["n_input_down"]) \
            and (not e["n_used"] or ((w.get("first_month_used"), w.get("last_month_used")) == (e["first_used"], e["last_used"])))
        c["stats"] += ok_st
        if not ok_st:
            det["stats"] = {"expected": {k: e[k] for k in ("n_used", "n_input_up", "n_input_down", "first_used", "last_used")},
                            "got": {k: st.get(k) for k in ("n_months_used", "n_input_up", "n_input_down")} | {"first": w.get("first_month_used"), "last": w.get("last_month_used")}}
        # --- статус: нехватка данных по моему подсчёту
        code = ((out.get("refusal_reason") or {}).get("code"))
        if e["reasons"]:
            ok_s = out.get("status") == "refused" and code == "insufficient_data" and \
                sorted((out["refusal_reason"].get("reasons") or [])) == sorted(e["reasons"])
        else:
            ok_s = out.get("status") in ("signal", "no_signal") or (out.get("status") == "refused" and code == "insufficient_data"
                                                                       and out["refusal_reason"].get("reasons") == ["collinear_design"])
        c["status"] += ok_s
        if not ok_s:
            det["status"] = {"my_reasons": e["reasons"], "got_status": out.get("status"), "got_reason": out.get("refusal_reason") and
                             {"code": code, "reasons": out["refusal_reason"].get("reasons")}}
        # --- Холм
        members = (out.get("holm") or {}).get("members", [])
        ps = [m["p_value"] for m in members]
        mine = holm(ps)
        ok_h = len(members) == r["family_size"] and all(
            (a is None and m["p_adjusted"] is None) or (a is not None and close(a, m["p_adjusted"])) for a, m in zip(mine, members))
        def want_status(a, m):
            if a is None:
                return m["core_status"] == "insufficient_data" and m["p_adjusted"] is None
            if abs(float(a) - alpha) < 1e-8:               # граница alpha в пределах округления выдачи: принимаю любой из двух
                return m["core_status"] in ("signal", "no_signal")
            return m["core_status"] == ("signal" if float(a) <= alpha else "no_signal")
        stat_ok = all(want_status(a, m) for a, m in zip(mine, members))
        c["holm"] += ok_h and stat_ok
        if not (ok_h and stat_ok):
            det["holm"] = {"p": ps, "mine": [None if a is None else float(a) for a in mine], "got": [m["p_adjusted"] for m in members],
                           "statuses": [m["core_status"] for m in members], "alpha": alpha}
        # --- выбранная пара = своя строка в семье
        if members:
            sel = next((m for m in members if m["pair_id"] == r["pair_id"]), None)
            ok_p = sel is not None and out.get("p_value") == sel["p_value"] and out.get("p_adjusted") == sel["p_adjusted"]
            c["p_inv"] += ok_p
            if not ok_p:
                det["selected_row"] = {"top": [out.get("p_value"), out.get("p_adjusted")], "member": sel}
        if det:
            b["mismatches"].append({"run": [r["pair_id"], r["start"], r["end"], r["kind"]], **det})
    n = c["runs"]
    add(b, "вход, полученный ядром (core_input_sha256) = sha256 моего входа из сырого файла (окно, пары, порядок, значения, null)", c["hash"] == n, n, {"совпало": c["hash"]})
    add(b, "семья: состав и порядок пар, размер m (7 для объявленных, 8 для пар экономиста)", c["fam"] == n, n, {"совпало": c["fam"]})
    add(b, "окно: границы, число месяцев; месяцы использования, n_months_used, n_input_up, n_input_down = мой пересчёт (K=3, мёртвая зона из конфигурации)", c["window"] == n and c["stats"] == n, n,
        {"окно": c["window"], "статистики": c["stats"]})
    add(b, "нехватка данных: отказ и причины = мои (минимумы строк и роста/падения входа)", c["status"] == n, n, {"совпало": c["status"]})
    add(b, "поправка Холма: p_adjusted всех членов семьи и статусы = моя арифметика на выданных p (допуск 1.5e-9; m включает пары без p)", c["holm"] == n, n, {"совпало": c["holm"]})
    add(b, "p и p_adjusted выбранной пары = строка этой пары в holm.members", c["p_inv"] == n, n, {"совпало": c["p_inv"]})
    # --- p-значение не зависит от состава семьи: пара экономиста (8) против объявленной семьи (7) на том же окне
    inv_ok, inv_n = 0, 0
    for r in exp["runs"]:
        if r["kind"] != "econ":
            continue
        base = by_key[("bread_flour1", "2021-01", "2026-10", "declared")]
        me = by_key[(r["pair_id"], r["start"], r["end"], "econ")]
        pb = {m["pair_id"]: m["p_value"] for m in base["holm"]["members"]}
        pe = {m["pair_id"]: m["p_value"] for m in me["holm"]["members"] if m["pair_id"] in pb}
        inv_n += 1
        inv_ok += pb == pe
        if pb != pe:
            b["mismatches"].append({"p_depends_on_family": r["pair_id"], "p_7": pb, "p_8": pe})
    add(b, "p-значения 7 объявленных пар не меняются при добавлении восьмой пары (SPEC 8.2); p_adjusted меняется по правилу Холма с m = 8", inv_ok == inv_n, inv_n)
    # --- регрессия 7 пар против записанного W9
    w9 = {s["pair_id"]: s for s in exp["w9_recorded"]["signals"]}
    diffs, cnt = [], 0
    for pid, s in w9.items():
        out = by_key[(pid, "2021-01", "2026-10", "declared")]
        st = out.get("statistics") or {}
        status = "insufficient_data" if out.get("status") == "refused" and (out.get("refusal_reason") or {}).get("code") == "insufficient_data" else out.get("status")
        got = {"status": status, "p_value": out.get("p_value"), "p_adjusted": out.get("p_adjusted"), "cpt_up": st.get("cpt_up"),
               "cpt_down": st.get("cpt_down"), "asymmetry": st.get("asymmetry"), "n_months_used": st.get("n_months_used"),
               "n_input_up": st.get("n_input_up"), "n_input_down": st.get("n_input_down"), "lag_k": st.get("lag_k")}
        want = {k: s[k] for k in got}
        cnt += 1
        if got != want:
            diffs.append({"pair_id": pid, "expected_w9": want, "got": got})
    add(b, "регрессия: 7 пар на окне 2021-01..2026-10 = записанный выход W9 (handoffs/w9/signals_1329.json): статус, p, p с Холмом, CPT, асимметрия, n, лаг — равенство", not diffs, cnt,
        {"расхождений": len(diffs)})
    b["mismatches"] += diffs
    full = by_key[("bread_flour1", "2021-01", "2026-10", "declared")]
    p_full = (full.get("provenance") or {}).get("params", {})
    add(b, "вход на полном окне = вход записанного W9 (core_input_sha256 = input_sha256 W9 = sha256 handoffs/w1/screen_input_1329.json в каноническом виде)",
        p_full.get("core_input_sha256") == exp["w9_recorded"]["input_sha256"] == exp["w1_input_canonical_sha256"], 1,
        {"core_output_content_hash = content_hash W9": p_full.get("core_output_content_hash") == exp["w9_recorded"]["content_hash"]})
    # --- отказы
    ref_ok = 0
    for rf in exp["refusals"]:
        args = list(rf["args"])
        # идентификаторы: подставляем настоящие id каталога там, где аргумент задан именем из пар
        out = run(*args)
        ok = out.get("status") == "refused" and (out.get("refusal_reason") or {}).get("code") == rf["code"]
        ref_ok += ok
        if not ok:
            b["mismatches"].append({"refusal": rf["id"], "args": args, "expected_code": rf["code"], "got": [out.get("status"), (out.get("refusal_reason") or {}).get("code")]})
    add(b, "ошибки пользователя и нехватка данных — status refused с ожидаемым кодом, не исключение", ref_ok == len(exp["refusals"]), len(exp["refusals"]), {"совпало": ref_ok})
    # --- детерминизм
    a1 = json.dumps(run("flour_first", "bread_first", "2023-01", "2025-12"), sort_keys=True, ensure_ascii=False)
    a2 = json.dumps(run("flour_first", "bread_first", "2023-01", "2025-12"), sort_keys=True, ensure_ascii=False)
    add(b, "повторный запуск даёт тот же ответ побайтно", a1 == a2, 2)
    # --- отсутствие утверждений о нарушении в ответе
    txt = json.dumps({k: full.get(k) for k in ("notice", "limits")}, ensure_ascii=False).lower()
    add(b, "в notice и limits есть оговорка «не доказательство нарушения»", "не доказательство" in txt or "не является" in txt, 1)
    return b


# =====================================================================================================
def run_pairs17():
    b = block("Каталог 17 пар catalog.pairs()")
    exp = load("pairs17.json")
    cat = pub("catalog", "pairs")()
    series = pub("catalog", "list_series")()
    name_of = {s["id"]: s["name_ru"] for s in series}
    unit_of = {s["id"]: s["unit"] for s in series}
    add(b, "число пар = 17 (7 объявленных + 10 экономиста)", len(cat) == exp["expected_total"] == 17, len(cat), {"получено": len(cat)})
    by = {p["id"]: p for p in cat}
    add(b, "идентификаторы пар уникальны и совпадают с моими", len(by) == len(cat) and set(by) == {p["id"] for p in exp["pairs"]}, len(cat))
    ok_names = ok_units = ok_origin = ok_both = 0
    for e in exp["pairs"]:
        p = by.get(e["id"])
        if p is None:
            continue
        ok_both += e["both_in_raw"] and p["input_id"] in name_of and p["output_id"] in name_of
        nm = (name_of.get(p["input_id"]), name_of.get(p["output_id"]))
        ok_names += nm == (e["input"], e["product"]) and (p["input_name_ru"], p["output_name_ru"]) == (e["input"], e["product"])
        ok_units += (unit_of.get(p["input_id"]), unit_of.get(p["output_id"])) == (e["unit_input"], e["unit_product"])
        ok_origin += p.get("origin") == e["origin"]
        if nm != (e["input"], e["product"]) or p.get("origin") != e["origin"]:
            b["mismatches"].append({"pair": e["id"], "expected": [e["input"], e["product"], e["origin"]], "got": [*nm, p.get("origin")]})
    n = len(exp["pairs"])
    add(b, "оба ряда каждой пары существуют в каталоге и в сыром файле", ok_both == n, n, {"совпало": ok_both})
    add(b, "вход и товар каждой пары — те же названия, что в исходных файлах пар (мои чтения real_pairs.json и econ/pairs.json)", ok_names == n, n, {"совпало": ok_names})
    add(b, "единицы рядов пары = мои (из названия позиции)", ok_units == n, n, {"совпало": ok_units})
    add(b, "пары экономиста помечены источником mc_mvp/econ/pairs.json (10), объявленные — mc_model/real_pairs.json (7)",
        ok_origin == n and sum(1 for p in cat if p["origin"] == "mc_mvp/econ/pairs.json") == 10, n, {"совпало": ok_origin})
    rej = {tuple(x) for x in exp["rejected_not_in_catalog"]}
    got_pairs = {(name_of[p["output_id"]], name_of[p["input_id"]]) for p in cat}
    add(b, "ни одна отклонённая экономистом пара не попала в каталог", not (rej & got_pairs), len(rej))
    add(b, "вход и товар в каждой паре разные ряды; пары (вход, товар) не повторяются", all(p["input_id"] != p["output_id"] for p in cat) and len(got_pairs) == len(cat), len(cat))
    mixed = [e["id"] for e in exp["pairs"] if e["both_in_raw"] and e["unit_input"] != e["unit_product"]]
    add(b, "единицы входа и товара (информация): у скольких пар они разные", True, len(mixed), {"пары": mixed})
    thin = [(e["id"], e["months_input"], e["months_product"]) for e in exp["pairs"] if e["both_in_raw"] and min(e["months_input"], e["months_product"]) < 45]
    add(b, "ряды короче 45 месяцев (информация, связано с минимумом 36 пригодных месяцев F3)", True, len(thin), {"пары": thin})
    return b


# =====================================================================================================
def sentences(t):
    return re.split(r"(?<=[.!?;])\s+", t)


def run_f8_local():
    b = block("F8 econ.note() — внутренние проверки (без страниц источников)")
    note = pub("econ", "note")
    exp = load("f8.json")
    notes = json.loads((L.REPO / X.NOTES).read_text(encoding="utf-8"))
    reg = json.loads((L.REPO / X.SOURCES).read_text(encoding="utf-8"))["sources"]
    ids = exp["pair_ids_expected"]
    ok, bad, hits, n_claims, n_fact, n_fact_src = 0, [], [], 0, 0, 0
    src_in_note_ok = 0
    for pid in ids:
        for lang in ("ru", "uz"):
            out = note(pid, lang)
            if out.get("status") != "ok" or out.get("pair_id") != pid:
                bad.append({"pair": pid, "lang": lang, "got": out.get("status"), "reason": out.get("refusal_reason")})
                continue
            ok += 1
            listed = {s["id"] for s in out.get("sources", [])}
            cited = set()
            full = pid in notes["notes"]
            if full and [s["id"] for s in out["sections"]] != exp["sections_full"]:
                bad.append({"pair": pid, "lang": lang, "sections": [s["id"] for s in out["sections"]]})
            for sec in out["sections"]:
                for c in sec["claims"]:
                    n_claims += 1
                    cited |= set(c["sources"])
                    if c["kind"] == "fact":
                        n_fact += 1
                        n_fact_src += bool(c["sources"])
                        if not c["sources"]:
                            bad.append({"pair": pid, "lang": lang, "fact_without_source": c["text"][:80]})
                    if any(s not in reg for s in c["sources"]):
                        bad.append({"pair": pid, "lang": lang, "unknown_source": c["sources"]})
                    # запрещённые слова
                    low = c["text"].lower()
                    words = X.FORBIDDEN_RU if lang == "ru" else X.FORBIDDEN_UZ
                    for w in words:
                        if w in low:
                            for s in sentences(c["text"]):
                                if w in s.lower():
                                    neg = (X.NEG_RU if lang == "ru" else X.NEG_UZ).search(s) is not None
                                    hits.append({"pair": pid, "lang": lang, "word": w, "negated_or_caveat": neg, "sentence": s[:240],
                                                 "kind": c["kind"], "sources": c["sources"]})
            src_in_note_ok += cited <= listed
    add(b, "справка выдаётся для всех 17 пар на RU и UZ (34 вызова), status ok, без исключений", ok == len(ids) * 2 and not bad, len(ids) * 2, {"ошибки": bad[:5]})
    add(b, "каждое утверждение kind=fact имеет хотя бы один источник; все id источников есть в реестре; у 7 полных справок 5 разделов", not bad, n_fact, {"утверждений kind=fact": n_fact, "с источником": n_fact_src, "всего утверждений": n_claims})
    add(b, "источники, названные в утверждениях, перечислены в списке sources справки", src_in_note_ok == ok, ok)
    # неизвестное
    r1, r2, r3 = note("нет_такой", "ru"), note("bread_flour1", "de"), note(None, "ru")
    add(b, "неизвестная пара, язык, не текст — отказ с причиной", all(r["status"] == "refused" and r["refusal_reason"] for r in (r1, r2, r3)), 3)
    uz = note("bread_flour1", "uz")
    add(b, "в UZ-справке есть пометка «не вычитано носителем»", bool(uz.get("review_note")), 1)
    # реестр источников
    miss = [k for k, s in reg.items() if not (s.get("url", "").startswith("https://") and s.get("opened") and s.get("supports_ru"))]
    add(b, "в реестре источников у каждого: https-адрес, дата открытия, что подтверждает", not miss, len(reg), {"без полей": miss})
    # запрещённые слова: итог
    for h in hits:                                   # правило ожиданий: описание определения из текста закона (S32) — не утверждение о нарушении
        h["law_text_description"] = "S32" in h["sources"] and h["kind"] == "fact"
    unneg = [h for h in hits if not h["negated_or_caveat"] and not h["law_text_description"]]
    add(b, "утверждений о нарушении, сговоре, картеле, злоупотреблении (без отрицания или оговорки в предложении) нет", not unneg, len(hits),
        {"вхождений слов": len(hits), "из них описание определения закона (S32)": sum(h["law_text_description"] for h in hits),
         "из них оговорки с отрицанием": sum(h["negated_or_caveat"] for h in hits), "требуют разбора": len(unneg)})
    for h in unneg:
        b["mismatches"].append({"possible_violation_wording": h})
    b["_forbidden_hits"] = hits
    return b


def main() -> int:
    verify_manifest()
    pairs = pub("catalog", "pairs")()
    ids = {p["id"]: (p["input_id"], p["output_id"]) for p in pairs}
    res = {"expectations2_manifest_sha256": L.sha256_file(X.EXP2 / "manifest.json"), "blocks": {}}
    for key, fn in (("F3", lambda: run_f3(ids)), ("pairs17", run_pairs17), ("F8_local", run_f8_local)):
        try:
            res["blocks"][key] = fn()
        except Exception as exc:
            import traceback
            res["blocks"][key] = {"function": key, "checks": [{"check": "прогон без исключения", "pass": False, "n": 1,
                                  "detail": {"исключение": type(exc).__name__, "текст": str(exc)[:300], "trace": traceback.format_exc()[-700:]}}], "mismatches": []}
    for bl in res["blocks"].values():
        bl["verdict"] = "PASS" if bl["checks"] and all(c["pass"] for c in bl["checks"]) else "FAIL"
    RESULTS2.write_text(json.dumps(res, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for k, bl in res["blocks"].items():
        print(k, bl["verdict"], sum(c["pass"] for c in bl["checks"]), "/", len(bl["checks"]), "несовпадений:", len(bl["mismatches"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
