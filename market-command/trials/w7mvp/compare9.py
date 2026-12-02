"""W7, T-W7-9: F6 через страницу рабочего места (w.fn=det, w.d.journal) + перепроверка D22/D23 (T-INV-2). Только HTTP; не импортирует mc_*."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import urllib.parse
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


L = _sib("w7lib")
X9 = _sib("expect9")
C8 = _sib("compare8b")
C5 = C8.C5
RESULTS9 = L.EVID / "results9.json"
BASE = C8.BASE
OV_KEYS = ("sample_size", "observed_misses", "unflagged_records", "alpha", "family_size")
STATUS_RE = re.compile(r"статус модуля:\s*([a-z_]+)")
DEFINITE_RE = re.compile(r"definite\s+(да|нет)")
PRE_RE = re.compile(r"name\s+(frame_committed_before_seed|sample_matches_committed_draw|fixed_n_no_interim_looks)\s+status\s+(\w+)")


def url(form, journal=None, extra=""):
    q = "w.fn=det&w.d.ex=supported" + (f"&w.d.journal={journal}" if journal is not None else "")
    for k in OV_KEYS:
        q += f"&w.d.{k}={form[k]}"
    for k in ("frame_committed_before_seed", "sample_matches_draw"):
        if form.get(k) not in (None, "yes"):
            q += f"&w.d.{k}={form[k]}"
    return BASE + q + extra


def read_page(h):
    t = C5.text_of(h)
    m = STATUS_RE.search(t)
    d = DEFINITE_RE.search(t)
    pre = {}
    for n, s in PRE_RE.findall(t):
        pre.setdefault(n, s)
    nums = C5.nums_of(h)
    one = lambda k: (nums.get(k) or [None])[0]  # noqa: E731
    return {"status": m.group(1) if m else None, "definite": (d.group(1) == "да") if d else None, "pre": pre, "nums": nums,
            "m_star": one("json:wbclm:numbers.m_star.value"), "support": one("json:wbclm:numbers.support_pvalue.value"), "refute": one("json:wbclm:numbers.refute_pvalue.value"),
            "required_n": one("json:wbclm:numbers.required_n.value"), "m_upper": one("json:wbclm:numbers.m_upper.value"), "level": one("json:wbclm:design.level_per_check"),
            "hashes": sorted(re.findall(r"sha256:[0-9a-f]{64}", h)), "hex": C8.page_hashes(h)}


def run():
    exp = json.loads((X9.EXP9 / "e9.json").read_text(encoding="utf-8"))
    man = json.loads((X9.EXP9 / "manifest.json").read_text(encoding="utf-8"))
    assert L.sha256_file(X9.EXP9 / "e9.json") == man["files"]["e9.json"]
    for n, h in man["journals_sha256"].items():
        assert L.sha256_file(X9.JDIR / f"{n}.json") == h, f"журнал {n} изменился"
    rec = C8.Rec()
    out = {"journals": [], "mismatch": [], "declared": [], "no_journal": [], "bad_names": []}
    srv = C8.Srv()
    sids = {}
    try:
        for j in exp["journals"]:
            u = url(j["form"], j["name"])
            st, h = srv.get(u)
            e = j["expect"]
            row = {"id": j["name"], "http": st}
            if st != 200:
                rec.t("J", f"{j['name']}: страница 200", False, {"http": st})
                out["journals"].append(row)
                continue
            pg = read_page(h)
            st2, h2 = srv.get(u)
            rec.t("J", f"{j['name']}: повторный запрос даёт те же байты", re.sub(r"w\.add=\d+","w.add=N",h2) == re.sub(r"w\.add=\d+","w.add=N",h))
            rec.t("J", f"{j['name']}: статус = мой ({e['status']})", pg["status"] == e["status"], {"page": pg["status"]})
            rec.t("J", f"{j['name']}: определённый вердикт {'есть' if e['definite'] else 'нет'}", pg["definite"] == e["definite"], {"page": pg["definite"]})
            rec.t("J", f"{j['name']}: три предпосылки = моя проверка журнала", pg["pre"] == j["my_preconditions"], {"page": pg["pre"], "mine": j["my_preconditions"]})
            nm = e["numbers"]
            rec.t("J", f"{j['name']}: m* на странице = {nm['m_star']}", pg["m_star"] is not None and C5.shown_ok(pg["m_star"], Fraction(nm["m_star"])), {"page": pg["m_star"]})
            rec.t("J", f"{j['name']}: p опоры = мой", pg["support"] is not None and C5.shown_ok(pg["support"], Fraction(nm["support_pvalue"])), {"page": pg["support"], "mine": nm["support_pvalue"]})
            rec.t("J", f"{j['name']}: p опровержения = мой", pg["refute"] is not None and C5.shown_ok(pg["refute"], Fraction(nm["refute_pvalue"])), {"page": pg["refute"]})
            rec.t("J", f"{j['name']}: требуемый объём = {nm['required_n']}", pg["required_n"] is not None and C5.shown_ok(pg["required_n"], Fraction(nm["required_n"])), {"page": pg["required_n"]})
            rec.t("J", f"{j['name']}: допустимое число пропусков m_upper = {nm['m_upper']}", pg["m_upper"] is not None and C5.shown_ok(pg["m_upper"], Fraction(nm["m_upper"])), {"page": pg["m_upper"]})
            rec.t("J", f"{j['name']}: уровень на проверку = 0.025", pg["level"] is not None and C5.shown_ok(pg["level"], Fraction(1, 40)), {"page": pg["level"]})
            link = re.findall(r"w\.add=(\d+)", h)
            rec.t("J", f"{j['name']}: ссылка «Добавить в дело»", bool(link))
            sids[j["name"]] = (int(link[0]) if link else None, pg)
            row.update({"status": pg["status"], "definite": pg["definite"], "pre": pg["pre"], "numbers_shown": {k: pg[k] for k in ("m_star", "support", "refute", "required_n", "m_upper", "level")}})
            out["journals"].append(row)
        for kind, key in (("mismatch", "mismatch"), ("declared", "declared")):
            for c in exp[key]:
                st, h = srv.get(url(c["form"], c["journal"]))
                pg = read_page(h) if st == 200 else {"status": None, "definite": None, "pre": {}}
                e = c["expect"]
                ok = st == 200 and pg["status"] == "insufficient_evidence" and pg["definite"] is False
                if kind == "mismatch":
                    ok = ok and any(s == "violated" for s in pg["pre"].values())
                rec.t("M" if kind == "mismatch" else "D", f"{c['id']}: без вердикта (insufficient_evidence)" + (", предпосылка нарушена" if kind == "mismatch" else ""), ok, {"http": st, "page": {k: pg[k] for k in ("status", "definite", "pre")}})
                out[kind].append({"id": c["id"], "http": st, "status": pg["status"], "definite": pg["definite"], "pre": pg["pre"]})
        for c in exp["no_journal"]:
            st, h = srv.get(url(c["form"], None))
            pg = read_page(h) if st == 200 else {"status": None, "definite": None, "pre": {}}
            rec.t("N", f"{c['id']}: без журнала insufficient_evidence, определённого вердикта нет", st == 200 and pg["status"] == "insufficient_evidence" and pg["definite"] is False, {"http": st, "page": pg["status"]})
            out["no_journal"].append({"id": c["id"], "http": st, "status": pg["status"], "definite": pg["definite"]})
        for c in exp["bad_names"]:
            q = BASE + "w.fn=det&w.d.ex=supported&w.d.journal=" + urllib.parse.quote(c["name"], safe="")
            st, h = srv.get(q)
            echo = "<script>" in h or "alert(1)" in h
            rec.t("B", f"имя журнала {c['name'][:30]!r}: 400 без эха", st == c["expect"]["http"] and not echo, {"http": st})
            out["bad_names"].append({"id": c["id"], "http": st})
        # дело
        for name in ("detector_supported", "forged_sample_replaced"):
            sid, pg = sids.get(name, (None, None))
            if sid is not None:
                srv.get(BASE + f"w.fn=case&w.add={sid}")
        jraw = srv.get("/case.json", raw=True)[1]
        hraw = srv.get("/case.html", raw=True)[1]
        rec.t("K", "выгрузки дела: те же байты при повторе", jraw == srv.get("/case.json", raw=True)[1] and hraw == srv.get("/case.html", raw=True)[1])
        case = json.loads(jraw.decode())
        steps = case.get("steps", [])
        rec.t("K", "в деле 2 шага F6 (честный и поддельный журналы)", len(steps) == 2 and all(s.get("fn", "").startswith("blindspot_live") for s in steps), [s.get("fn") for s in steps])
        for s, name in zip(steps, ("detector_supported", "forged_sample_replaced")):
            pg = sids[name][1]
            hh = s["hash"]
            shown = hh in pg["hashes"] or hh.replace("sha256:", "") in pg["hex"]
            rec.t("K", f"{name}: hash шага в деле показан на странице F6", shown, {"step_hash": hh[:20], "kind": s.get("hash_kind"), "page_hashes": len(pg["hashes"])})
            res = s["result"]
            rec.t("K", f"{name}: статус шага в деле = статус страницы", res.get("status") == pg["status"], {"case": res.get("status"), "page": pg["status"]})
            nums = C8.numbers_in(res.get("numbers", {}))
            rec.t("K", f"{name}: числа шага (m*, p опоры) в деле = мой пересчёт", C8.has_num(nums, 25) and C8.has_num(nums, float(Fraction(exp['journals'][0]['expect']['numbers']['support_pvalue']))))
        hx = hraw.decode()
        rec.t("K", "R8: /case.html без script/img/form/внешних адресов", not C8.RAW_TAGS.search(hx), C8.RAW_TAGS.search(hx).group(0) if C8.RAW_TAGS.search(hx) else None)
        out["case_steps"] = [{"fn": s["fn"], "hash": s["hash"], "hash_kind": s.get("hash_kind"), "status": s.get("status")} for s in steps]
        # D22/D23 после T-INV-2
        e5 = C5.load()
        i1 = next(i for i in e5["invs"] if i["label"] == "I1_bread_12m_end_2026-10")["expected"]
        st, h4 = srv.get(BASE + "w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2026-10&w.volume=1&w.volume0=1200&w.volume1=1100&w.margin=1&w.margin0=0.2&w.margin1=0.3")
        n4 = C5.nums_of(h4)
        shown = {k: v for k, v in n4.items() if "observed_changes" in k}
        want = [Fraction(i1["price"]["v0"]), Fraction(i1["price"]["v1"]), Fraction(i1["price"]["pct"]["fraction"]), Fraction(i1["input"]["v0"]), Fraction(i1["input"]["v1"]), Fraction(i1["input"]["pct"]["fraction"])]
        allshown = [x for v in shown.values() for x in v]
        found = [any(C5.shown_ok(x, w) for x in allshown) for w in want]
        rec.t("D22", "F4 при отказе ядра: на странице цены товара и входа за окно (t0, t1, изменение) = мой пересчёт", st == 200 and all(found), {"found": found, "keys": list(shown)[:4]})
        rec.t("D23", "F4: хеш результата показан на странице", len(C8.page_hashes(h4)) >= 1 and True)
    finally:
        srv.stop()
    out["checks"] = rec.checks
    return out


def main():
    out = run()
    RESULTS9.write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    g = {}
    for c in out["checks"]:
        a = g.setdefault(c["group"], [0, 0]); a[0] += c["pass"]; a[1] += 1
    print({k: f"{v[0]}/{v[1]}" for k, v in g.items()})
    for c in out["checks"]:
        if not c["pass"]:
            print("FAIL", c["group"], c["check"], json.dumps(c.get("detail"), ensure_ascii=False)[:220])


if __name__ == "__main__":
    main()
