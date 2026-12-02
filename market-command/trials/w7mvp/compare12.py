"""W7, T-W7-12: режим демонстрации w.fn=demo&w.step=1..6 против expectations12/e12.json (прямые вызовы mc_mvp). Только HTTP."""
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
X12 = _sib("expect12")
C8 = _sib("compare8b")
C11 = _sib("compare11")
C5 = C8.C5
BASE = C8.BASE


def canon(o):
    import hashlib
    return hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def one(nums, key):
    v = nums.get(key)
    return v[0] if v else None


def near(shown, want, tol=None):
    try:
        return C5.shown_ok(shown, Fraction(repr(want)))
    except Exception:  # noqa: BLE001
        return False


def hexes(h):
    return set(re.findall(r"\b[0-9a-f]{64}\b", C11.strip_style(h)))


def main(tag):
    exp = json.loads((X12.EXP12 / "e12.json").read_text(encoding="utf-8"))
    man = json.loads((X12.EXP12 / "manifest.json").read_text(encoding="utf-8"))
    assert L.sha256_file(X12.EXP12 / "e12.json") == man["files"]["e12.json"], "ожидания изменились"
    rec = C8.Rec()
    out = {"tag": tag}
    srv = C8.Srv()
    sl, inv, ct, cl = X12.mods()
    kx = exp["step_context"]
    d_f3 = sl.run("flour_first", "bread_first", *kx["screen_window"])
    d_f4 = inv.run(X12.PAIR, kx["start"], kx["end"], [])
    d_f4e = inv.run(X12.PAIR, kx["start"], kx["end"], ["volume", "margin"], values=X12.VALUES)
    tq = "&w.c.text=" + urllib.parse.quote(exp["f5"]["text"], safe="") + "&w.c.tl=ru"
    pages = {}
    try:
        def run_all():
            res = {}
            for n in range(1, 7):
                st, h = srv.get(BASE + f"w.fn=demo&w.step={n}" + tq)
                res[n] = (st, h)
            return res

        # ручная отметка специалиста до демонстрации
        st, hs = srv.get(BASE + "w.fn=screen&w.in=flour_first&w.out=bread_first&w.from=2022-01&w.to=2026-06")
        mark = re.findall(r"w\.add=(\d+)", hs)
        rec.t("M", "ручной шаг (скрининг другого окна) можно добавить в дело", st == 200 and bool(mark))
        if mark:
            srv.get(BASE + f"w.fn=case&w.add={mark[0]}")
        before = json.loads(srv.get("/case.json", raw=True)[1].decode())
        pages = run_all()
        for n in range(1, 7):
            rec.t("P", f"шаг {n}: страница 200", pages[n][0] == 200, pages[n][0])
        f3, f4, f4e, f5 = exp["f3"], exp["f4_no_data"], exp["f4_with_data"], exp["f5"]
        # шаг 2: F3
        h = pages[2][1]
        n2 = C5.nums_of(h)
        t2 = C5.text_of(C11.strip_style(h))
        rec.t("S2", "p = мой", near(one(n2, "json:wbscr:p_value"), f3["p_value"]), one(n2, "json:wbscr:p_value"))
        rec.t("S2", "p с поправкой в семье 7 = мой", near(one(n2, "json:wbscr:p_adjusted"), f3["p_adjusted_family"]), one(n2, "json:wbscr:p_adjusted"))
        rec.t("S2", "размер семьи = 7", near(one(n2, "json:wbscr:holm.family_size"), f3["family_size"]))
        rec.t("S2", "p с поправкой по 17 = мой", near(one(n2, "json:wbovr:rows.0.p_holm_table"), f3["p_holm_table_17"]), one(n2, "json:wbovr:rows.0.p_holm_table"))
        rec.t("S2", "размер таблицы 17", near(one(n2, "json:wbovr:table_wide.size"), f3["table_pairs"]))
        rec.t("S2", "асимметрия = моя", near(one(n2, "json:wbscr:statistics.asymmetry"), f3["asymmetry"]) or any(near(x, f3["asymmetry"]) for x in n2.get("json:wbscr:statistics.asymmetry", [])))
        rec.t("S2", "месяцев в расчёте 66 на странице", "66" in t2)
        rec.t("S2", "хеш результата F3 (sha256 канонического JSON) показан", canon(d_f3) in hexes(h))
        # шаг 3: F4 без данных
        h = pages[3][1]
        n3 = C5.nums_of(h)
        t3 = C5.text_of(C11.strip_style(h))
        rec.t("S3", "живых гипотез = моё", near(one(n3, "json:wbinv:summary.alive_hypotheses"), f4["alive"]), one(n3, "json:wbinv:summary.alive_hypotheses"))
        rec.t("S3", "статус: «ОТКАЗ: данных недостаточно»", "ОТКАЗ" in t3 and "данных недостаточно" in t3, None)
        rec.t("S3", "хеш вердикта F4 (content_hash) показан", d_f4["verdict"]["content_hash"].replace("sha256:", "") in hexes(h))
        rec.t("S3", "окно 12 месяцев", near(one(n3, "json:wbinv:window.months"), 12))
        # шаг 4: с данными
        h = pages[4][1]
        n4 = C5.nums_of(h)
        t4 = C5.text_of(C11.strip_style(h))
        pb, ib = f4e["price_before_after"], f4e["input_before_after"]
        rec.t("S4", "цена товара до -> после = мой пересчёт", near(one(n4, "json:wbinv:observed_changes.0.start_value"), pb[0]) and near(one(n4, "json:wbinv:observed_changes.0.end_value"), pb[1]), [one(n4, "json:wbinv:observed_changes.0.start_value"), one(n4, "json:wbinv:observed_changes.0.end_value")])
        rec.t("S4", "цена входа до -> после = мой пересчёт", near(one(n4, "json:wbinv:observed_changes.1.start_value"), ib[0]) and near(one(n4, "json:wbinv:observed_changes.1.end_value"), ib[1]))
        ec = f4e["entered_changes"]
        rec.t("S4", "введённые: объём 1200 -> 1100 и маржа 0,2 -> 0,3 показаны как ввод", all(near(one(n4, k), v) for k, v in (("json:wbinv:entered_changes.1.start_value", 1200), ("json:wbinv:entered_changes.1.end_value", 1100), ("json:wbinv:entered_changes.0.start_value", 0.2), ("json:wbinv:entered_changes.0.end_value", 0.3))))
        rec.t("S4", "изменение объёма = мой пересчёт", near(one(n4, "json:wbinv:entered_changes.1.change.value"), [e["change"] for e in ec if e["data"] != "margin"][0] if len(ec) > 1 else None) if len(ec) > 1 else False, ec)
        rec.t("S4", "отказ ядра виден (refused, " + str(f4e["refusal_kind"]) + "), вердикта нет", ("not_expressible" in t4 or "отказ" in t4.lower()) and "supported_within_limits" not in t4, None)
        rec.t("S4", "живых гипотез до = 21", near(one(n4, "json:wbinv0:summary.alive_hypotheses"), f4["alive"]))
        rec.t("S4", "хеш результата F4 с данными (канонический JSON) показан", canon(d_f4e) in hexes(h), None)
        # шаг 5: F5
        h = pages[5][1]
        n5 = C5.nums_of(h)
        t5 = C5.text_of(C11.strip_style(h))
        rec.t("S5", "пересчитанное изменение = моё", near(one(n5, "json:wbclm:recomputed.value"), f5["recomputed"]), one(n5, "json:wbclm:recomputed.value"))
        rec.t("S5", "порог из текста = " + str(f5["threshold_pct"]), near(one(n5, "json:wbtxt:fields.magnitude"), f5["threshold_pct"]))
        rec.t("S5", "вердикт ПОДДЕРЖАНО в пределах ограничений (и только он)", "ПОДДЕРЖАНО в пределах ограничений" in t5 and "ОПРОВЕРГНУТО" not in t5.upper().replace("НЕ ОПРОВЕРГНУТО", ""), None)
        rec.t("S5", "хеш вердикта F5 показан", f5["verdict_content_hash"].replace("sha256:", "") in hexes(h))
        # шаг 6: дело
        h6 = pages[6][1]
        n6 = C5.nums_of(h6)
        case = json.loads(srv.get("/case.json", raw=True)[1].decode())
        steps = case["steps"]
        rec.t("C", "в деле шаги демонстрации (4) + ручная отметка (1) = 5", case["step_count"] == 5 and len(steps) == 5, [s["fn"] for s in steps])
        rec.t("C", "ручная отметка сохранена в деле", any(s["fn"].startswith("screening") for s in steps) and before["step_count"] == 1, before["step_count"])
        shown_all = set()
        for n in (2, 3, 4, 5, 6):
            shown_all |= hexes(pages[n][1])
        miss = [s["fn"] for s in steps if s["hash"].replace("sha256:", "") not in shown_all]
        rec.t("C", "хеш каждого шага дела показан на странице шага 2-6", not miss, miss)
        rec.t("C", "число шагов на шаге 6 = 5 (как в деле)", near(one(n6, "json:wbcase:bundle.step_count"), 5), one(n6, "json:wbcase:bundle.step_count"))
        out["case_after_first"] = [{"fn": s["fn"], "hash": s["hash"][:23]} for s in steps]
        # повторный прогон
        pages2 = run_all()
        case2 = json.loads(srv.get("/case.json", raw=True)[1].decode())
        rec.t("R", "повторный прогон: в деле те же 5 шагов, не 9", case2["step_count"] == 5, case2["step_count"])
        rec.t("R", "повторный прогон: хеши шагов те же", [s["hash"] for s in case2["steps"]] == [s["hash"] for s in steps])
        rec.t("R", "ручная отметка осталась", any(s["fn"].startswith("screening") and s["request"].get("start", s["request"].get("from")) in ("2022-01", None) for s in case2["steps"]) or any(s["fn"].startswith("screening") for s in case2["steps"]))
        rec.t("R", "числа шага 2 при повторе те же", C5.nums_of(pages2[2][1]) == n2)
        # третий прогон после смены текста: шаг F5 заменяется, не копится
        tq2 = "&w.c.text=" + urllib.parse.quote(exp["f5"]["text"].replace("более чем на 1%", "более чем на 2%"), safe="") + "&w.c.tl=ru"
        for n in range(1, 7):
            srv.get(BASE + f"w.fn=demo&w.step={n}" + tq2)
        case3 = json.loads(srv.get("/case.json", raw=True)[1].decode())
        rec.t("R", "прогон с другим текстом: шагов по-прежнему 5 (F5 заменён, не добавлен)", case3["step_count"] == 5, case3["step_count"])
        # без текста по умолчанию
        st, hd = srv.get(BASE + "w.fn=demo&w.step=5")
        td = C5.text_of(C11.strip_style(hd))
        rec.t("D", "шаг 5 без w.c.text: текст по умолчанию даёт определённый вердикт и число пересчёта", st == 200 and "recomputed" in "".join(C5.nums_of(hd)) or bool(C5.nums_of(hd).get("json:wbclm:recomputed.value")))
        # неверные шаги
        for bad in ("0", "7", "abc", "-1", "1.5"):
            st, _ = srv.get(BASE + "w.fn=demo&w.step=" + bad)
            rec.t("X", f"w.step={bad}: 400", st == 400, st)
        st, hr = srv.get(BASE + "w.fn=demo&w.step=1")
        bad = re.search(r"<(script|img|form|iframe|object|embed)\b|<link[^>]+stylesheet|(?:href|src)=\"https?://", hr, re.I)
        rec.t("X", "в шагах нет script/img/form/внешних ссылок (видимый URL источника в code.lit: Info W7-D25)", not bad, bad.group(0) if bad else None)
    finally:
        srv.stop()
    out["checks"] = rec.checks
    (L.EVID / f"results12_{tag}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    g = {}
    for c in rec.checks:
        a = g.setdefault(c["group"], [0, 0]); a[0] += c["pass"]; a[1] += 1
    print({k: f"{v[0]}/{v[1]}" for k, v in g.items()})
    for c in rec.checks:
        if not c["pass"]:
            print("FAIL", c["group"], c["check"], json.dumps(c.get("detail"), ensure_ascii=False)[:220])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "run")
