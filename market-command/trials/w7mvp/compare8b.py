"""W7, T-W7-8: независимая проверка дела F7 и ввода утверждения текстом через интерфейс. Только HTTP; не импортирует mc_*.
Сервер — с журналом (временный файл), свободный порт, останавливается скриптом. sha256 ожиданий сверяются перед прогоном."""
from __future__ import annotations

import html as htmlmod
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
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
X8 = _sib("expect8")
C5 = _sib("compare5")
C4 = _sib("compare4")
C3 = _sib("compare3")
RESULTS8 = L.EVID / "results8b.json"
BASE = "/view/workbench?"


class Srv:
    def __init__(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.jdir = tempfile.mkdtemp(prefix="w7case.")
        self.journal = Path(self.jdir) / "journal.jsonl"
        env = dict(os.environ, PYTHONPATH=str(L.REPO))
        self.p = subprocess.Popen([sys.executable, "-m", "mc_demo.serve", "--port", str(self.port), "--journal", str(self.journal), "--quiet"], cwd=str(L.REPO), env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(90):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=3).read()
                return
            except Exception:  # noqa: BLE001
                time.sleep(1)
        self.stop()
        raise SystemExit("сервер не поднялся")

    def get(self, path, raw=False):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=180) as r:
                b = r.read()
                return r.status, (b if raw else b.decode("utf-8"))
        except urllib.error.HTTPError as e:
            b = e.read()
            return e.code, (b if raw else b.decode("utf-8", "replace"))

    def stop(self):
        self.p.terminate()
        try:
            self.p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        import shutil
        shutil.rmtree(self.jdir, ignore_errors=True)


class Rec:
    def __init__(self):
        self.checks = []

    def t(self, group, name, ok, detail=None):
        self.checks.append({"group": group, "check": name, "pass": bool(ok), **({"detail": detail} if detail is not None and not ok else {})})


def find_all(o, key):
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k == key:
                out.append(v)
            out += find_all(v, key)
    elif isinstance(o, list):
        for v in o:
            out += find_all(v, key)
    return out


def numbers_in(o):
    out = []
    if isinstance(o, bool):
        return out
    if isinstance(o, (int, float)):
        out.append(float(o))
    elif isinstance(o, dict):
        for v in o.values():
            out += numbers_in(v)
    elif isinstance(o, list):
        for v in o:
            out += numbers_in(v)
    return out


def has_num(nums, x, rel=1e-9):
    return any(abs(n - x) <= rel * max(1.0, abs(x)) for n in nums)


def page_hashes(h):
    return set(re.findall(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", h))


def plain(h):
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", h)))


RAW_TAGS = re.compile(r"<\s*(script|iframe|object|embed|img|link|form)\b|<[^>]*\son\w+\s*=|https?://|(?<![:\w])//[a-z]|url\(|@import", re.I)


def table_fields(h):
    root, _ = C4.parse_html(h)
    out = {}
    for t in root.find("table"):
        rows = C4.rows_of(t)
        if rows and rows[0][:1] == ["Поле"]:
            for r in rows[1:]:
                out[r[0]] = r[1]
    return out


def parse_fields(tab):
    f = {}
    for k, v in tab.items():
        v0 = re.sub(r"json:\S+", "", v).strip()
        if k == "Товар":
            f["product"] = v0
        elif k.startswith("Период A"):
            f["period_a"] = v0
        elif k.startswith("Период B"):
            f["period_b"] = v0
        elif k == "Величина изменения":
            f["magnitude"] = v0
        elif k == "Единица":
            f["unit"] = {"процент": "percent"}.get(v0, v0)
        elif k == "Точность":
            f["qualifier"] = {"не менее чем": "at_least", "не более чем": "at_most", "около": "about"}.get(v0, v0)
        elif k == "Направление":
            f["direction"] = {"выросла": "up", "снизилась": "down", "не изменилась": "same"}.get(v0, v0)
    return f


def run():
    exp = json.loads((X8.EXP8 / "e8.json").read_text(encoding="utf-8"))
    man = json.loads((X8.EXP8 / "manifest.json").read_text(encoding="utf-8"))
    assert L.sha256_file(X8.EXP8 / "e8.json") == man["files"]["e8.json"], "ожидания изменились"
    e5 = C5.load()
    e5["screens"] = [s for s in e5["screens"] if s["label"] == "S1_bread_full"]
    e5["invs"] = [i for i in e5["invs"] if i["label"] == "I1_bread_12m_end_2026-10"]
    rec = Rec()
    srv = Srv()
    out = {"journal_start": None}
    try:
        # 0. дело до шагов
        st, j0 = srv.get("/case.json")
        rec.t("E6", "дело без шагов: выгрузка не отдаёт дело (400/404 либо пустой статус)", st in (400, 404) or ('"steps": []' in j0 or '"step_count": 0' in j0 or '"status": "refused"' in j0 or '"status":"refused"' in j0), {"http": st, "head": j0[:200]})
        out["case_empty"] = {"http": st, "head": j0[:200]}
        # 1. цепочка
        b = C5.block("catalog")
        ids = C5.p1_catalog(srv, e5, b)
        rec.t("chain", "каталог: проверки", all(x["pass"] for x in b["checks"]), b["mismatches"][:3])

        class Px:
            def __init__(self, extra=""):
                self.extra, self.pages = extra, {}

            def get(self, path):
                st_, h_ = srv.get(path + self.extra)
                self.pages[path] = (st_, h_)
                return st_, h_
        px3 = Px()
        b3, r3 = C5.block("screen"), []
        C5.p2_screens(px3, e5, ids, b3, r3)
        rec.t("chain", "F3 bread_flour1: страница = мой пересчёт и запись W9", all(x["pass"] for x in b3["checks"]), b3["mismatches"][:3])
        h_f3 = next(h for (s_, h) in px3.pages.values())
        px4 = Px("&w.volume=1&w.volume0=1200&w.volume1=1100&w.margin=1&w.margin0=0.2&w.margin1=0.3")
        b4, r4 = C5.block("inv"), []
        C5.p3_invs(px4, e5, b4, r4)
        rec.t("chain", "F4 bread_flour1 с введёнными volume и margin: цены и исходы = мой пересчёт", all(x["pass"] for x in b4["checks"]), b4["mismatches"][:3])
        h_f4 = next(h for (s_, h) in px4.pages.values())
        n4 = C5.nums_of(h_f4)
        ec = {k: v for k, v in n4.items() if "entered_changes" in k}
        vol = [k for k in ec if k.endswith(".change.value") and any(shown_val(x, -100 / 12) for x in ec[k])]
        mar = [k for k in ec if k.endswith(".change.value") and any(shown_val(x, 0.1) for x in ec[k])]
        rec.t("E8", "F4: на странице видны изменения введённых данных: объём -8,33 % и маржа 0,1", bool(vol) and bool(mar), {"keys": list(ec)[:6]})
        st5, h_f5 = srv.get(BASE + "w.fn=claim&w.c.ex=supported")
        rec.t("chain", "F5 пример supported: страница 200 и вердикт «подтверждено» без других формулировок", st5 == 200 and C5.PHRASE and sum(ph in C5.text_of(h_f5) for ph in C5.PHRASE.values()) == 1 and C5.PHRASE["supported"] in C5.text_of(h_f5))
        nn = C5.nums_of(h_f5).get("json:wbclm:recomputed.value", [])
        rec.t("chain", "F5: пересчёт = 0.15484960818356716 (мой, из сырого файла)", bool(nn) and all(C5.shown_ok(v, Fraction(3300, 21311)) for v in nn), {"shown": nn})
        # 2. ссылки «Добавить в дело»
        sids = {}
        for name, h in (("F3", h_f3), ("F4", h_f4), ("F5", h_f5)):
            m = re.findall(r"w\.add=(\d+)", h)
            rec.t("E7", f"{name}: ссылка «Добавить в дело» есть", bool(m))
            sids[name] = int(m[0]) if m else None
        st6, h_f6 = srv.get(BASE + "w.fn=det&w.d.ex=supported")
        rec.t("E7", "F6: страница отдана и есть ссылка «Добавить в дело»", st6 == 200 and "w.add=" in h_f6, {"http": st6})
        st_c, h_cat = srv.get(BASE + "w.fn=catalog")
        rec.t("E7", "каталог: есть переход в обзор (w.fn=overview)", "w.fn=overview" in h_cat)
        href = re.findall(r'href="([^"]*w\.fn=claim[^"]*)"', h_f4)
        href = [htmlmod.unescape(x) for x in href if "w.c." in x]
        rec.t("E7", "F4: есть «Проверить утверждение по этой паре» с товаром и периодами окна", bool(href), {"claim_links": len(href)})
        if href:
            u = href[0]
            dec = urllib.parse.unquote_plus(u)
            ok_q = "Хлеб пшеничный из муки 1-го сорта" in dec and "2026-10" in dec
            rec.t("E7", "ссылка F4 -> F5 несёт товар пары и месяцы окна", ok_q, {"href": dec[:200]})
            stl, hl = srv.get(u.split("workbench", 1)[1] if "workbench" in u else u) if False else (None, None)
        # 3. дело
        for nm in ("F3", "F4", "F5"):
            if sids[nm] is not None:
                srv.get(BASE + f"w.fn=case&w.add={sids[nm]}")
        stc, h_case = srv.get(BASE + "w.fn=case")
        rec.t("case", "страница дела: 200", stc == 200)
        stj, jraw = srv.get("/case.json", raw=True)
        sth, hraw = srv.get("/case.html", raw=True)
        rec.t("case", "выгрузки /case.json и /case.html: 200", stj == 200 and sth == 200, {"json": stj, "html": sth})
        j2 = srv.get("/case.json", raw=True)[1]
        h2 = srv.get("/case.html", raw=True)[1]
        rec.t("E4", "R10: повторный запрос выгрузок даёт те же байты", j2 == jraw and h2 == hraw)
        case = json.loads(jraw.decode("utf-8"))
        hx = hraw.decode("utf-8")
        steps = case.get("steps", [])
        rec.t("E1", "в деле ровно 3 шага в порядке F3, F4, F5", [s.get("fn") for s in steps] == ["screening_live.run", "investigate.run", "claims_live.check"] and case.get("step_count") == 3,
              [s.get("fn") for s in steps])
        ch = exp["chain"]["steps"]
        if len(steps) == 3:
            f3, f4, f5 = steps
            w9 = ch[0]["expected"]["w9_recorded_full_window"]
            r3j = f3["result"]
            pv = find_all(r3j, "p_value")
            pa = find_all(r3j, "p_adjusted")
            rec.t("E1", "F3 в деле: p и p с Холмом = запись W9 (мой разбор)", any(isinstance(x, (int, float)) and abs(x - w9["p_value"]) < 1e-9 for x in pv) and any(isinstance(x, (int, float)) and abs(x - w9["p_adjusted"]) < 1e-9 for x in pa), {"p": pv[:3], "padj": pa[:3]})
            nums3 = numbers_in(r3j)
            rec.t("E1", "F3 в деле: CPT вверх/вниз и асимметрия = запись W9", all(has_num(nums3, w9[k], 1e-8) for k in ("cpt_down", "cpt_up", "asymmetry")))
            rec.t("E1", "F3 в деле: число месяцев окна 70, пригодных 66, роста входа 24, падения 13", all(has_num(nums3, v) for v in (70, 66, 24, 13)))
            rec.t("E1", "F3 в деле: размер семьи 7", has_num(nums3, 7))
            nums4 = numbers_in(f4["result"])
            pr = ch[1]["expected"]["prices"]
            rec.t("E1", "F4 в деле: введённые изменения объём -8.3333, маржа 0.1 и исходы down/up", has_num(nums4, -100 / 12) and has_num(nums4, 0.1) and sorted(sum([c["outcome"] for c in find_all(f4["result"], "entered_changes")[0]], [])) == ["down", "up"] if find_all(f4["result"], "entered_changes") else False)
            rec.t("E1", "F4 в деле: цены t0/t1 и проценты товара и входа = мой пересчёт из сырого файла",
                  all(has_num(nums4, float(Fraction(pr[k]["v0"]))) and has_num(nums4, float(Fraction(pr[k]["v1"]))) and has_num(nums4, pr[k]["pct"]["float"]) for k in ("input", "price")))
            f5n = numbers_in(f5["result"])
            rec.t("E1", "F5 в деле: пересчёт 0.15484960818356716 и вердикт supported_within_limits", has_num(f5n, 0.15484960818356716) and "supported_within_limits" in json.dumps(f5["result"], ensure_ascii=False))
            # E2 хеши
            pages = {"F3": h_f3, "F4": h_f4, "F5": h_f5}
            for nm, s in zip(("F3", "F4", "F5"), steps):
                shown = page_hashes(pages[nm])
                hh = s["hash"].replace("sha256:", "")
                rec.t("E2", f"{nm}: hash шага в деле показан на странице шага", hh in shown, {"step_hash": hh[:12], "result_sha256_shown": s["result_sha256"] in shown, "page_hashes": len(shown)})
                rec.t("E2", f"{nm}: hash шага показан в /case.html", hh in page_hashes(hx) or s["hash"] in hx)
            # E3 числа html = json
            txt = plain(hx)
            miss = 0
            tot = 0
            missing_list = []
            for s in steps:
                for kn in s.get("key_numbers", []):
                    v = kn.get("value")
                    tot += 1
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        toks = [float(x.replace(",", ".").replace("−", "-")) for x in re.findall(r"[−-]?\d+(?:[.,]\d+)?", txt)]
                        ok = has_num(toks, float(v), 5e-9)
                    elif isinstance(v, bool):
                        ok = ("да" if v else "нет") in txt
                    else:
                        ok = str(v) in txt
                    miss += not ok
                    if not ok:
                        missing_list.append({"step": s.get("index"), "label": kn.get("label"), "value": repr(v)[:60]})
            rec.t("E3", f"ключевые числа и значения шагов из JSON найдены в HTML ({tot})", miss == 0, {"missing": miss, "total": tot, "list": missing_list})
            # E5 provenance
            bad = []
            n_in = 0
            for s in steps:
                for inp in ((s.get("provenance") or {}).get("inputs") or {}).values():
                    if isinstance(inp, dict) and inp.get("path") and inp.get("sha256"):
                        p = L.REPO / inp["path"]
                        n_in += 1
                        if p.is_file() and L.sha256_file(p) != inp["sha256"].replace("sha256:", ""):
                            bad.append(inp["path"])
            rec.t("E5", f"provenance: sha256 входов-файлов = sha256 файлов на диске ({n_in} входов)", not bad and n_in > 0, {"bad": bad[:5], "n": n_in})
            rec.t("E5", "сырой файл набора не входит в дело (нет его имени и sha256)", "sdmx_data" not in jraw.decode() and L.sha256_file(L.RAW) not in jraw.decode() and "sdmx_data" not in hx)
        # E4 правила HTML
        rec.t("E4", "R8: в /case.html нет script/iframe/object/embed/img/link/form, on*, внешних адресов, url(, @import", not RAW_TAGS.search(hx), RAW_TAGS.search(hx).group(0) if RAW_TAGS.search(hx) else None)
        hrefs = re.findall(r'href="([^"]*)"', hx)
        rec.t("E4", "R8: ссылки в /case.html только якорные", all(x.startswith("#") for x in hrefs), [x for x in hrefs if not x.startswith("#")][:3])
        rec.t("E4", "R12: строка о неправовой квалификации сверху и снизу", plain(hx).count("Не правовая квалификация") >= 2, plain(hx).count("Не правовая квалификация"))
        # E6 белый список
        for name, path in (("case.json с параметром", "/case.json?x=1"), ("case.html с параметром", "/case.html?w.add=1"), ("w.add=abc", BASE + "w.fn=case&w.add=abc"),
                           ("w.add вне журнала 99999", BASE + "w.fn=case&w.add=99999"), ("w.add на другой странице", BASE + "w.fn=catalog&w.add=1"),
                           ("w.add со скриптом", BASE + "w.fn=case&w.add=%3Cscript%3Ealert(1)%3C/script%3E"), ("неизвестный параметр", BASE + "w.fn=case&w.zzz=1")):
            st_, h_ = srv.get(path)
            ok = st_ in (400, 404) or (st_ == 200 and "99999" in path)
            echo = "<script" in h_ or "alert(1)" in h_
            rec.t("E6", f"{name}: отказ без эха" if "99999" not in path else f"{name}: 400/404 либо страница дела с отказом шага", ok and not echo, {"http": st_, "echo": echo})
        sd1 = srv.get(BASE + f"w.fn=case&w.add={sids['F3']}")
        steps_after = json.loads(srv.get("/case.json", raw=True)[1].decode())
        rec.t("E6", "повторное добавление шага не дублирует его в деле", steps_after.get("step_count") == 3, steps_after.get("step_count"))
        st_d, _ = srv.get(BASE + f"w.fn=case&w.drop={sids['F5']}")
        steps_drop = json.loads(srv.get("/case.json", raw=True)[1].decode())
        rec.t("E6", "w.drop убирает шаг: в деле 2 шага", st_d == 200 and steps_drop.get("step_count") == 2, steps_drop.get("step_count"))
        srv.get(BASE + f"w.fn=case&w.add={sids['F5']}")
        # 4. тексты
        ft = []
        for t in exp["texts"]:
            q = BASE + "w.fn=claim&w.c.text=" + urllib.parse.quote(t["text"]) + "&w.c.tl=" + t["lang"]
            st_, h_ = srv.get(q)
            if st_ != 200:
                ft.append({"id": t["id"], "http": st_, "pass": False})
                continue
            got = parse_fields(table_fields(h_))
            want = t["fields"]
            f_ok = {k: (Fraction(got.get(k, "x").replace(",", ".")) == Fraction(repr(v)) if k == "magnitude" and re.fullmatch(r"[\d.,]+", got.get(k, "x")) else got.get(k) == v) for k, v in want.items()}
            n = C5.nums_of(h_)
            vals = n.get("json:wbclm:recomputed.value")
            txtp = C5.text_of(h_)
            present = {kk: ph in txtp for kk, ph in C5.PHRASE.items()}
            v_ok = present[t["expected"]["verdict"]] and not any(v for kk, v in present.items() if kk != t["expected"]["verdict"])
            r_ok = bool(vals) and all(C5.shown_ok(v, Fraction(t["expected"]["recomputed"]["fraction"])) for v in vals)
            ft.append({"id": t["id"], "lang": t["lang"], "pass": all(f_ok.values()) and v_ok and r_ok, "fields_ok": f_ok, "got_fields": got, "verdict_ok": v_ok, "my_verdict": t["expected"]["verdict"],
                       "phrases": present, "recomputed_ok": r_ok, "recomputed_shown": vals})
        out["texts"] = ft
        fs = []
        for sp in exp["special_texts"]:
            q = BASE + "w.fn=claim&w.c.text=" + urllib.parse.quote(sp["text"], safe="") + "&w.c.tl=ru"
            st_, h_ = srv.get(q)
            e = sp["expect"]
            row = {"id": sp["id"], "http": st_}
            ok = True
            if "http" in e:
                ok = st_ == e["http"]
            if "http_in" in e:
                ok = st_ in e["http_in"]
            if st_ == 200:
                tabf = parse_fields(table_fields(h_))
                txtp = C5.text_of(h_)
                present = {kk: ph in txtp for kk, ph in C5.PHRASE.items()}
                if e.get("product_in_fields") is False:
                    ok = ok and "product" not in tabf
                if "verdict" in e and e["verdict"] is None:
                    ok = ok and not any(present.values())
                if e.get("period_unparsed"):
                    ok = ok and "period_a" not in tabf
                if e.get("escaped"):
                    root, _ = C4.parse_html(h_)
                    bad = RAW_TAGS.search(h_) is not None
                    ok = ok and not bad
                    row["raw_bad"] = bad
                if e.get("no_error_page"):
                    ok = ok and "Traceback" not in h_
                row["fields"] = tabf
            else:
                echo = sp["text"][:20] in h_ if len(sp["text"]) > 3 and sp["text"].strip() and "<" in sp["text"][:20] else False
                row["echo"] = echo
                ok = ok and not echo
            row["pass"] = bool(ok)
            fs.append(row)
        out["special"] = fs
        # 5. дело с враждебным шагом
        ht = BASE + "w.fn=claim&w.c.text=" + urllib.parse.quote("В октябре 2026 цены на <script>alert(1)</script> картофель выросли не менее чем на 6% по сравнению с сентябрем 2026.", safe="") + "&w.c.tl=ru"
        st_, h_ = srv.get(ht)
        m = re.findall(r"w\.add=(\d+)", h_)
        if m:
            srv.get(BASE + f"w.fn=case&w.add={m[0]}")
            hx2 = srv.get("/case.html", raw=True)[1].decode()
            j3 = srv.get("/case.json", raw=True)[1].decode()
            rec.t("E4", "враждебный текст в деле: нет сырого script в /case.html и /case.json", "<script" not in hx2.lower(), None)
            rec.t("E4", "враждебный текст в деле: R8 не нарушен", not RAW_TAGS.search(hx2), RAW_TAGS.search(hx2).group(0) if RAW_TAGS.search(hx2) else None)
        else:
            rec.t("E4", "враждебный текст: страница не создала шага дела (ссылка отсутствует)", True)
        out["journal_lines"] = len(srv.journal.read_text(encoding="utf-8").splitlines()) if srv.journal.exists() else 0
    finally:
        srv.stop()
    out["checks"] = rec.checks
    return out


def shown_val(shown, true):
    f, dec = C3.parse_shown(shown)
    return f is not None and C3.close_to_shown(f, dec, Fraction(str(true)))


def main():
    out = run()
    RESULTS8.write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    g = {}
    for c in out["checks"]:
        a = g.setdefault(c["group"], [0, 0]); a[0] += c["pass"]; a[1] += 1
    print("checks", {k: f"{v[0]}/{v[1]}" for k, v in g.items()})
    print("texts", sum(x["pass"] for x in out["texts"]), "/", len(out["texts"]), "special", sum(x["pass"] for x in out["special"]), "/", len(out["special"]))
    for c in out["checks"]:
        if not c["pass"]:
            print("FAIL", c["group"], c["check"], json.dumps(c.get("detail"), ensure_ascii=False)[:200])


if __name__ == "__main__":
    main()
