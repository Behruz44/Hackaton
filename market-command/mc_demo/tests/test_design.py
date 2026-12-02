"""Оформление: свои шрифты отдаются только этим сервером и только из списка файлов пакета, проверка внешних адресов
пропускает лишь этот путь, плашки происхождения различаются не только цветом, график не обрезает подписи рядов."""
from __future__ import annotations

import re
import threading
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from mc_demo import check
from mc_demo.page import CSS, FONTS, csp
from mc_demo.render import CHART_W, LABEL_CHAR, LABEL_MAX, Ctx, Num, Source, line_chart, plaque
from mc_demo.serve import FONT_DIR, HOST, font_file, make_server, respond

FONT_URL = re.compile(r"url\(([^)]*)\)")


def test_every_font_in_the_style_sheet_is_a_file_of_the_package_under_an_open_licence():
    urls = FONT_URL.findall(CSS)
    assert len(urls) == len(FONTS) >= 1
    for url in urls:
        assert re.fullmatch(r"/static/fonts/[a-z0-9-]+\.woff2", url), url
        data = font_file(url)
        assert data is not None and data[:4] == b"wOF2", url      # подпись формата WOFF2
    # design fonts (snapshot 1796131629-29db): Onest, IBM Plex Mono, Noto Sans (superscript signs) under OFL 1.1,
    # DejaVu Sans (arrows and signs) under the Bitstream Vera / DejaVu licence
    for name, authors in (("OFL-Onest.txt", "The Onest Project Authors"),
                          ("OFL-IBMPlexMono.txt", "IBM Corp."),
                          ("OFL-NotoSans.txt", "The Noto Project Authors")):
        text = (FONT_DIR / name).read_text(encoding="utf-8")
        assert "SIL Open Font License, Version 1.1" in text and authors in text
    dejavu = (FONT_DIR / "LICENSE-DejaVu.txt").read_text(encoding="utf-8")
    assert "Bitstream Vera" in dejavu
    assert "DejaVu changes are in public domain" in dejavu
    assert sorted(p.name for p in FONT_DIR.glob("*.woff2")) == sorted(u.rsplit("/", 1)[1] for u in urls)


def test_font_path_accepts_only_listed_names_without_traversal():
    for bad in ("/static/fonts/../serve.py", "/static/fonts/..%2Fserve.py", "/static/fonts/%2e%2e/serve.py",
                "/static/fonts/onest.woff2?x=1", "/static/fonts/onest.woff2/", "/static/fonts/",
                "/static/fonts/ONEST.woff2", "/static/fonts/missing.woff2", "/static/fonts/OFL-Onest.txt",
                "/static/fonts//onest.woff2", "/static/../mc_demo/static/fonts/onest.woff2",
                "/static/serve.py", "//static/fonts/onest.woff2", "/static/fonts/sub/onest.woff2"):
        assert font_file(bad) is None, bad


def test_font_files_are_served_over_http_and_other_static_paths_are_unknown(state):
    server = make_server(state, 0, quiet=True)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    opener = build_opener(ProxyHandler({}))

    def get(path):
        req = Request(f"http://{HOST}:{port}{path}")
        try:
            with opener.open(req, timeout=20) as resp:
                return resp.status, resp.headers.get("Content-Type"), resp.read()
        except HTTPError as exc:
            return exc.code, exc.headers.get("Content-Type"), exc.read()

    try:
        name = sorted(p.name for p in FONT_DIR.glob("*.woff2"))[0]
        code, kind, body = get(f"/static/fonts/{name}")
        assert code == 200 and kind == "font/woff2" and body == (FONT_DIR / name).read_bytes()
        for bad in ("/static/fonts/../serve.py", "/static/fonts/%2e%2e/serve.py", "/static/fonts/OFL-Onest.txt",
                    "/static/serve.py", f"/static/fonts/{name}?v=1"):
            assert get(bad)[0] == 404, bad
        req = Request(f"http://{HOST}:{port}/static/fonts/{name}", headers={"Host": "example.invalid"})
        try:
            opener.open(req, timeout=20)
            raise AssertionError("чужой Host принят")
        except HTTPError as exc:
            assert exc.code == 400
    finally:
        server.shutdown()
        server.server_close()
    assert respond(state, f"/static/fonts/{name}")[0] == 404   # страничный обработчик шрифтов не отдаёт


def test_policy_allows_fonts_only_from_this_server():
    policy = csp()
    assert "font-src 'self';" in policy and "default-src 'none'" in policy
    assert policy.count("font-src") == 1


def test_external_address_check_lets_through_only_the_own_font_path():
    assert check.external_addresses("<style>" + CSS + "</style>") == []
    for planted in ("url(a.woff)", "url(/static/fonts/../x.woff2)", "url(//cdn.example/static/fonts/x.woff2)",
                    "url('/static/fonts/onest.woff2')", "url(/static/fonts/x.woff)", "url(/static/x.woff2)",
                    "url(/static/fonts/x.woff2?y)", "url( /static/fonts/x.woff2)"):
        assert check.external_addresses("<style>p{background:" + planted + "}</style>"), planted


def test_origin_plaques_differ_in_shape_not_only_in_colour():
    ctx = Ctx("ru")
    real, synthetic, example = (plaque(ctx, k) for k in ("real", "synthetic", "example"))
    assert 'class="origin-note plaque real"' in real and 'class="badge real"' in real
    assert 'class="origin-note plaque syn"' in synthetic and 'class="badge syn"' in synthetic
    assert 'class="origin-note plaque syn ex"' in example          # пример формата: пунктирная рамка
    assert re.search(r"\.plaque\.ex \.badge\{[^}]*dashed", CSS)    # синтетика — штриховка, пример — пунктир
    assert re.search(r"\.badge\{[^}]*repeating-linear-gradient", CSS)


def test_series_label_fits_inside_the_chart_and_dense_series_keep_every_point_clickable():
    periods = [f"2020-{m:02d}" for m in range(1, 13)] + [f"2021-{m:02d}" for m in range(1, 13)] + ["2022-01"]
    title = "Республика Узбекистан"
    pts = {per: Num(str(i + 1), False, (Source(f"obs_{i}", "value", float(i + 1)),)) for i, per in enumerate(periods)}
    svg = line_chart(Ctx("ru"), periods, [(title, pts)], "график")
    x = float(re.search(r'<text class="end" x="([\d.]+)"', svg).group(1))
    assert x + len(title) * LABEL_CHAR <= CHART_W                     # подпись ряда не выходит за поле графика
    assert svg.count('class="num pt"') == len(periods)                # каждая точка нажимается
    assert svg.count('class="dot ') == 1                              # длинный ряд: видна только последняя метка
    assert 'class="legend single"' in svg                             # один подписанный ряд: легенда не дублирует


def test_nudged_series_labels_get_a_leader_line():
    periods = ["2022-01", "2022-02"]
    series = [(title, {per: Num("5", False, (Source(f"obs_{k}_{i}", "value", 5.0),)) for i, per in enumerate(periods)})
              for k, title in (("a", "ряд а"), ("b", "ряд б"))]   # два ряда с одинаковыми значениями: концы совпадают
    svg = line_chart(Ctx("ru"), periods, series, "график")
    assert svg.count('<text class="end"') == 2 and svg.count('<line class="lead"') == 1


def test_overlong_series_label_goes_to_the_legend_instead_of_squeezing_the_chart():
    periods = ["2022-01", "2022-02"]
    title = "Ташкентская область · retail_price_stores_extended"
    assert len(title) > LABEL_MAX
    pts = {per: Num("5", False, (Source(f"obs_{i}", "value", 5.0 + i),)) for i, per in enumerate(periods)}
    svg = line_chart(Ctx("ru"), periods, [(title, pts)], "график")
    axis = re.search(r'<line class="axis" x1="([\d.]+)" x2="([\d.]+)"', svg)
    assert '<text class="end"' not in svg and 'class="legend"' in svg
    assert float(axis.group(2)) - float(axis.group(1)) > CHART_W / 2   # ширина графика не отдана подписи


def test_uzbek_strings_use_the_official_apostrophes():
    """Узбекская латиница: oʻ/gʻ — U+02BB, разделительный знак — U+02BC; прямого апострофа в узбекских строках нет."""
    from mc_demo.i18n import ROLES_UZ, S
    uz = [v[1] for v in S.values()] + list(ROLES_UZ.values())
    assert not [x for x in uz if "'" in x]
    assert any("oʻ" in x for x in uz) and any("ʼ" in x for x in uz)
    assert all("ʻ" not in v[0] and "ʼ" not in v[0] for v in S.values())     # русские строки не тронуты


def test_owner_wording_of_28_november():
    from mc_demo.i18n import S
    assert S["nav_signals"] == S["sig_title"] == ("Сигналы передачи цен", "Narx uzatilishi signallari")
    assert S["step_next"] == S["wws"] == ("Что может помочь получить ответ", "Javob olishga nima yordam berishi mumkin")
    assert S["req_basis"][0] == "Почему это измерение может помочь"
    assert "хватило" not in "".join(v[0] for v in S.values())


def test_girih_is_decoration_without_text_digits_or_outside_references():
    from mc_demo import girih
    from mc_report.trace_check import scan_html
    for svg in (girih.HEADER, girih.HERO, girih.STAR):
        assert 'aria-hidden="true"' in svg and 'focusable="false"' in svg
        scan = scan_html(svg)
        assert not scan["untraced"] and not scan["traced"] and not scan["codes"]
        assert check.external_addresses(svg) == []
        assert set(re.findall(r'href="([^"]*)"', svg)) <= {"#mc-k", "#mc-r"}
    assert 'id="mc-k"' in girih.HEADER and 'id="mc-k"' not in girih.HERO   # фигура описана один раз, в шапке
