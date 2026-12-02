"""W7, T-W7-11: разбор утверждения текстом, 20 формулировок. Пути: direct (mc_mvp.claims_text.parse через importlib),
page (страница w.fn=claim только с текстом), link (страница с w.c.period_a/period_b в адресе, как кнопка пары).
Запуск: compare11.py <тег>  ->  evidence/w7/mvp/results11_<тег>.json. Ожидания не правятся."""
from __future__ import annotations

import importlib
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
X11 = _sib("expect11")
C8 = _sib("compare8b")
BASE = C8.BASE
CAT_ABSENT = "absent"


def same_val(k, got, want):
    if k == "magnitude":
        try:
            return Fraction(str(got).replace(",", ".").replace(" ", "")) == Fraction(repr(want))
        except (ValueError, ZeroDivisionError):
            return False
    if k == "unit" and want == "absolute":
        return got in ("absolute", "сум") or "сум" in str(got)
    return got == want


def diff(got, want):
    d = {}
    for k, w in want.items():
        if w == CAT_ABSENT:
            if got.get("product") not in (None, "", "—"):
                d[k] = {"want": "вне каталога (пусто/отказ)", "got": got.get("product")}
            continue
        if k not in got or not same_val(k, got[k], w):
            d[k] = {"want": w, "got": got.get(k)}
    return d


def direct(text, lang):
    sys.path.insert(0, str(L.REPO))
    m = importlib.import_module("mc_mvp.claims_text")
    r = m.parse(text, lang)
    return {k: v for k, v in r.get("fields", {}).items() if v not in (None, "")}, r


def page(srv, text, lang, link=False):
    q = BASE + "w.fn=claim&w.c.text=" + urllib.parse.quote(text, safe="") + "&w.c.tl=" + lang
    if link:
        q += "&w.c.period_a=" + X11.LINK["period_a"] + "&w.c.period_b=" + X11.LINK["period_b"]
    st, h = srv.get(q)
    if st != 200:
        return st, {}
    return st, {k: v for k, v in C8.parse_fields(C8.table_fields(h)).items() if v not in ("", "—")}


CLAIM_RE = re.compile(r"Цена товара «(.+?)»(?: \([^)]*\))? в периоде (\S+) (выросла на|снизилась на|не изменилась)(?: ([\d.,]+) (процент\w*|сум\S*))? по сравнению с периодом (\S+?)\.")
DIRS = {"выросла на": "up", "снизилась на": "down", "не изменилась": "same"}
ORIGIN_WORDS = ("из ссылки", "по ссылке", "переданы", "из пары", "со страницы пары", "ссылки")


def strip_style(h):
    return re.sub(r"<style.*?</style>", "", h, flags=re.S)


def claim_of(h):
    """Товар, периоды, направление и величина, по которым реально посчитан вердикт (блок claim результата)."""
    t = C8.C5.text_of(strip_style(h))
    m = CLAIM_RE.search(t)
    if not m:
        return None, t
    f = {"product": m.group(1), "period_a": m.group(2), "period_b": m.group(6), "direction": DIRS[m.group(3)]}
    if m.group(4):
        f["magnitude"] = m.group(4)
        f["unit"] = "percent" if m.group(5).startswith("процент") else "absolute"
    return f, t


def pair_href(srv):
    import html
    st, h = srv.get(BASE + "w.fn=inv&w.pair=bread_flour1&w.len=12&w.end=2026-10")
    hs = [html.unescape(x) for x in re.findall(r'href="([^"]*w\.fn=claim[^"]*)"', h)]
    assert st == 200 and hs, "кнопки «Проверить утверждение по этой паре» нет"
    return hs[0]


def page2(srv, text, lang, href=None):
    if href:
        q = href + "&w.c.text=" + urllib.parse.quote(text, safe="") + "&w.c.tl=" + lang
    else:
        q = BASE + "w.fn=claim&w.c.text=" + urllib.parse.quote(text, safe="") + "&w.c.tl=" + lang
    st, h = srv.get(q)
    if st != 200:
        return st, {}, None, ""
    tab = {k: v for k, v in C8.parse_fields(C8.table_fields(h)).items() if v not in ("", "—")}
    cl, t = claim_of(h)
    tt = t.lower()
    note = [w for w in ORIGIN_WORDS if w in tt]
    return st, tab, cl, note


def main2(tag):
    exp = json.loads((X11.EXP11 / "e11.json").read_text(encoding="utf-8"))
    man = json.loads((X11.EXP11 / "manifest.json").read_text(encoding="utf-8"))
    assert L.sha256_file(X11.EXP11 / "e11.json") == man["files"]["e11.json"], "ожидания изменились"
    rows = []
    srv = C8.Srv()
    try:
        href = pair_href(srv)
        for c in exp["cases"]:
            row = {"id": c["id"], "lang": c["lang"], "kind": c["kind"], "text": c["text"]}
            g, raw = direct(c["text"], c["lang"])
            row["direct"] = {"got": g, "diff": diff(g, c["fields"])}
            for name, h, want in (("page", None, c["fields"]), ("link", href, c["via_link_fields"])):
                st, tab, cl, note = page2(srv, c["text"], c["lang"], h)
                d_tab = diff(tab, want) if st == 200 else {"http": st}
                if cl is None:
                    d_cl = {}
                else:
                    d_cl = diff(cl, {k: v for k, v in want.items() if k in cl or k in ("product", "period_a", "period_b", "direction")})
                row[name] = {"http": st, "table": tab, "table_diff": d_tab, "claim": cl, "claim_diff": d_cl, "origin_note_words": note,
                             "diff": {**d_tab, **{"claim:" + k: v for k, v in d_cl.items()}}}
                row[name]["pass"] = not row[name]["diff"]
            row["direct"]["pass"] = not row["direct"]["diff"]
            rows.append(row)
    finally:
        srv.stop()
    summ = {p: sum(r[p]["pass"] for r in rows) for p in ("direct", "page", "link")}
    summ["link_table_only"] = sum(not r["link"]["table_diff"] for r in rows)
    summ["link_claim_only"] = sum(not r["link"]["claim_diff"] for r in rows)
    out = {"tag": tag, "href": href, "n": len(rows), "summary": summ, "rows": rows}
    (L.EVID / f"results11_{tag}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(tag, summ)
    for r in rows:
        for p in ("direct", "page", "link"):
            if not r[p]["pass"]:
                print("FAIL", r["id"], p, json.dumps(r[p]["diff"], ensure_ascii=False)[:230])


def main(tag):
    exp = json.loads((X11.EXP11 / "e11.json").read_text(encoding="utf-8"))
    man = json.loads((X11.EXP11 / "manifest.json").read_text(encoding="utf-8"))
    assert L.sha256_file(X11.EXP11 / "e11.json") == man["files"]["e11.json"], "ожидания изменились"
    rows = []
    srv = C8.Srv()
    try:
        for c in exp["cases"]:
            row = {"id": c["id"], "lang": c["lang"], "kind": c["kind"], "text": c["text"]}
            g, raw = direct(c["text"], c["lang"])
            row["direct"] = {"got": g, "diff": diff(g, c["fields"]), "ready": raw.get("ready_for_check")}
            st, g = page(srv, c["text"], c["lang"])
            row["page"] = {"http": st, "got": g, "diff": diff(g, c["fields"]) if st == 200 else {"http": st}}
            st, g = page(srv, c["text"], c["lang"], link=True)
            row["link"] = {"http": st, "got": g, "diff": diff(g, c["via_link_fields"]) if st == 200 else {"http": st}}
            for p in ("direct", "page", "link"):
                row[p]["pass"] = not row[p]["diff"]
            rows.append(row)
    finally:
        srv.stop()
    summ = {p: sum(r[p]["pass"] for r in rows) for p in ("direct", "page", "link")}
    out = {"tag": tag, "n": len(rows), "summary": summ, "rows": rows}
    (L.EVID / f"results11_{tag}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(tag, summ)
    for r in rows:
        for p in ("direct", "page", "link"):
            if not r[p]["pass"]:
                print("FAIL", r["id"], p, json.dumps(r[p]["diff"], ensure_ascii=False)[:200])


if __name__ == "__main__":
    (main2 if "--v2" in sys.argv else main)(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "run")
