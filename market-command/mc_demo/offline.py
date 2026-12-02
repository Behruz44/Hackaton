"""Проверка без сети и снимки экранов.

Запускается в отдельном сетевом пространстве, где нет ни одного интерфейса, кроме петлевого:

    unshare -n python -m mc_demo.offline --out evidence/w6/demo_offline.json --shots evidence/w6/screens

Шаги: убедиться, что внешних интерфейсов нет (иначе отказ: проверка ничего бы не доказала); поднять петлевой
интерфейс; запустить сервер; запросить страницу и экраны; если найден браузер без графической оболочки —
снять экраны в обеих темах на ширине 1280 и 1920 (первые экраны — ещё на 1024 и 390) и сверить числа
в готовом дереве страницы (после работы сценария).
Браузера нет — снимки не делаются, и в записи это сказано прямо.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from mc_report.report import View

from .browsercheck import ACTIONS, MONITOR_ACTIONS, REAL_ACTIONS, interact
from .check import Sources, bundles_for, check_fragment, external_addresses, sources_for
from .i18n import LANGS, tr
from .pipeline import run_variant
from .serve import HOST, make_server
from .views import SCREENS, State

SIOCGIFFLAGS, SIOCSIFFLAGS, IFF_UP = 0x8913, 0x8914, 0x1
BROWSERS = ("google-chrome", "chromium", "chromium-browser", "chrome")
WIDTHS = ((1280, 800), (1920, 1080))
THEMES = ("light", "dark")   # каждый экран снимается в обеих темах на обеих ширинах
# узкие окна: ноутбук с маленьким экраном и телефон — для экранов, которые показываются первыми
NARROW = ((1024, 768), (390, 844))
NARROW_SHOTS = ("monitor", "investigation_real_default", "investigation_conduct_base")
# на экране расследования: заголовки, текст и коды; переменные шрифты объявлены диапазоном насыщенности
FONTS_EXPECTED = ("Unbounded 500 800 normal", "Onest 400 800 normal", "JetBrains Mono 400 normal")
def shot_list(state: State) -> list[tuple[str, str, dict]]:
    """(имя, экран, параметры). Для реальных отказов берётся самое свежее окно первой пары с нужным условием
    остановки: снимки показывают оба вида отказа; на экране по умолчанию по результату ничего не отбирается."""
    out = [("monitor", "monitor", {}), ("signals", "signals", {}), ("investigation_real_default", "investigation", {})]
    real = state.real
    if real is not None:
        pair = next(iter(real.windows))
        wanted = {"proxy_limited": "investigation_real_proxy_limited", "noise_limited": "investigation_real_noise_limited"}
        for t1 in reversed(real.windows[pair]):
            bundle = run_variant(real, {"pair": pair, "t1": t1}).bundle
            stop = View(bundle).stop if bundle is not None else None
            if stop in wanted:
                out.append((wanted.pop(stop), "investigation", {"pair": pair, "t1": t1}))
            if not wanted:
                break
    for case in state.cases.values():
        out.append((f"investigation_{case.id}_base", "investigation", {"case": case.id}))
        out.append((f"investigation_{case.id}_alarm", "investigation", {"case": case.id, "obs": "volume_margin_flat"}))
        break
    # «Качество и границы» снимается и на узбекском: итог закрытой оценки и новые строки видны в обоих языках
    return out + [("proof", "proof", {}), ("blindspot", "blindspot", {}), ("journal", "journal", {}),
                  ("limits", "limits", {}), ("limits_uz", "limits", {"lang": "uz"})]




def interfaces() -> list[str]:
    return sorted(name for _, name in socket.if_nameindex())


def loopback_up() -> None:
    """Поднимает интерфейс lo: в новом сетевом пространстве он выключен.

    Только Linux (ioctl на сетевом интерфейсе; это не блокировка файлов). fcntl импортируется здесь, а не в начале
    модуля, чтобы на Windows импорт mc_demo.offline и тесты, которые его импортируют, не падали; сама проверка
    без сети (unshare -n) на Windows не выполняется."""
    try:
        import fcntl
    except ImportError as e:  # Windows: модуля fcntl нет
        raise RuntimeError("проверка без сети (unshare -n, интерфейс lo) выполняется только в Linux") from e
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        request = struct.pack("16sH22x", b"lo", 0)
        flags = struct.unpack("16sH22x", fcntl.ioctl(s, SIOCGIFFLAGS, request))[1]
        fcntl.ioctl(s, SIOCSIFFLAGS, struct.pack("16sH22x", b"lo", flags | IFF_UP))


def browser() -> str | None:
    return next((p for p in (shutil.which(b) for b in BROWSERS) if p), None)


def chrome(binary: str, profile: str, url: str, size: tuple[int, int], *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [binary, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
         "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--disable-sync",
         "--disable-default-apps", "--no-proxy-server", "--run-all-compositor-stages-before-draw",
         f"--user-data-dir={profile}", f"--window-size={size[0]},{size[1]}", "--virtual-time-budget=4000", *extra, url],
        capture_output=True, text=True, timeout=120)


def interaction(binary: str, port: int, state: State, sources: Sources, shots: Path | None, problems: list) -> dict:
    """Действия зрителя в браузере: синтетический случай (список, «откуда», тема, сброс), реальный случай
    (кнопки пары и месяца) и мониторинг (блок «откуда» записи индекса приходит по запросу)."""
    ru = tr(LANGS[0])
    base = f"http://{HOST}:{port}/?theme=light&screen="
    out: dict = {}

    def go(name: str, url: str, script: str, ready: str, shot_name: str | None = None) -> dict | None:
        shot = shots / shot_name if shots is not None and shot_name else None
        try:
            with tempfile.TemporaryDirectory(prefix="mc_demo_", ignore_cleanup_errors=True) as tmp:
                seen = interact(binary, tmp, url, script, ready, shot)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            problems.append(f"действия в браузере ({name}) не выполнены: {exc}")
            out[name] = {"done": False}
            return None
        out[name] = {"done": True, "observed": {k: v for k, v in seen.items() if k not in ("dom", "origin_dom")}}
        if shot is not None and shot.is_file():
            out[name]["screenshot"] = {"file": shot.name, "sha256": hashlib.sha256(shot.read_bytes()).hexdigest()}
        return seen

    def expect(name: str, seen: dict, expected: dict) -> None:
        problems.extend(f"действия в браузере ({name}): неожиданное значение {k}: {seen.get(k)!r}"
                        for k, v in expected.items() if seen.get(k) != v)

    ok_line = f"{ru('verified')}: {ru('ok')}"
    case = next(iter(state.cases.values()), None)
    if case is not None:
        param, value = "av.msr_sales_volume", "requires_request"
        seen = go("synthetic", f"{base}investigation&case={case.id}", ACTIONS % {"param": param, "value": value},
                  ".hero .status", "investigation_origin_1280_light.png")
        if seen is not None:
            r = check_fragment(seen["dom"], bundles_for(state, "investigation", {"case": case.id, param: value}), sources)
            problems.extend(f"дерево страницы после пересчёта: {x}" for x in r["problems"])
            out["synthetic"]["dom_numbers_checked"] = r["numbers"]
            expect("synthetic", seen, {
                "status_before": ru("v_resolved_within_limits"), "status_after": ru("v_non_identifiable_data_unavailable"),
                "status_after_reset": ru("v_resolved_within_limits"), "check_line": ok_line,
                "origin_hidden_before_click": True, "origin_hidden_after_click": False, "theme_changed": True,
                "external_requests": []})
            if f"{param}={value}" not in seen.get("address", "") or not seen.get("origin_text_length"):
                problems.append("действия в браузере (synthetic): адрес или блок «откуда» не обновились")
            missing = [f for f in FONTS_EXPECTED if f not in seen.get("fonts_loaded", [])]
            if missing:   # шрифты страницы пришли с этого же сервера, а не подменены системными
                problems.append(f"действия в браузере (synthetic): не загрузились шрифты {missing}")
    real = state.real
    if real is not None:
        pair = list(real.windows)[-1]
        month = real.windows[pair][len(real.windows[pair]) // 2]
        seen = go("real", f"{base}investigation", REAL_ACTIONS % {"pair": pair, "month": month}, ".realnotes .badge.real")
        if seen is not None:
            r = check_fragment(seen["dom"], bundles_for(state, "investigation", {"pair": pair, "t1": month}), sources)
            problems.extend(f"дерево страницы реального случая: {x}" for x in r["problems"])
            out["real"]["dom_numbers_checked"] = r["numbers"]
            expect("real", seen, {"pair_after": pair, "month_after": month, "check_line": ok_line, "notes_shown": True,
                                  "external_requests": []})
    m = state.monitor
    if m is not None and m.handoff is not None:
        seen = go("monitor", f"{base}monitor", MONITOR_ACTIONS, "#view table .num[data-lazy]",
                  "monitor_origin_1280_light.png")
        if seen is not None:
            r = check_fragment(seen["dom"], [m.handoff], sources)
            r2 = check_fragment(seen.get("origin_dom", ""), [m.handoff], sources)
            problems.extend(f"дерево страницы мониторинга: {x}" for x in r["problems"] + r2["problems"])
            out["monitor"]["dom_numbers_checked"] = r["numbers"]
            expect("monitor", seen, {"calc_origin_loaded": True, "input_origin_loaded": True, "external_requests": []})
    return out


def run(out: Path | None, shots: Path | None) -> dict:
    names = interfaces()
    doc: dict = {"command": "unshare -n python -m mc_demo.offline", "interfaces": names}
    if names != ["lo"]:
        doc.update(result="NOT RUN", reason="в сетевом пространстве есть интерфейсы кроме lo: запуск вне изоляции "
                                            "ничего не доказывает; запустите через unshare -n")
        return doc
    loopback_up()
    state = State()
    sources = Sources(state)
    server = make_server(state, 0, quiet=True)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    opener = build_opener(ProxyHandler({}))
    problems: list[str] = []
    try:
        fetched = 0
        for lang in LANGS:
            for screen in SCREENS:
                for path in (f"/?screen={screen}&lang={lang}", f"/view/{screen}?lang={lang}"):
                    with opener.open(f"http://{HOST}:{port}{path}", timeout=60) as resp:
                        body = resp.read().decode("utf-8")
                    fetched += 1
                    problems += [f"{path}: {x}" for x in external_addresses(body)]
                    r = check_fragment(body, bundles_for(state, screen, {"lang": lang}),
                                       sources_for(state, screen, {"lang": lang}, sources))
                    problems += [f"{path}: {x}" for x in r["problems"]]
        doc["requests_answered"] = fetched
        binary = browser()
        doc["browser"] = Path(binary).name if binary else None
        if binary is None:
            doc["screenshots"] = "не сделаны: в среде нет браузера без графической оболочки"
        else:
            files, dom_numbers = [], 0
            with tempfile.TemporaryDirectory(prefix="mc_demo_", ignore_cleanup_errors=True) as tmp:
                for name, screen, params in shot_list(state):
                    query = "&".join(f"{k}={v}" for k, v in {"screen": screen, **params}.items())
                    url = f"http://{HOST}:{port}/?{query}"
                    dom = chrome(binary, tmp, url, WIDTHS[0], "--dump-dom")
                    if dom.returncode != 0 or "<main" not in dom.stdout:
                        problems.append(f"{name}: браузер не отдал дерево страницы")
                    else:
                        r = check_fragment(dom.stdout, bundles_for(state, screen, params),
                                           sources_for(state, screen, params, sources))
                        dom_numbers += r["numbers"]
                        problems += [f"{name} (дерево страницы в браузере): {x}" for x in r["problems"]]
                    if shots is None:
                        continue
                    shots.mkdir(parents=True, exist_ok=True)
                    sizes = WIDTHS + (NARROW if name in NARROW_SHOTS else ())
                    for (w, hgt), theme in ((size, theme) for size in sizes for theme in THEMES):
                        target = shots / f"{name}_{w}_{theme}.png"
                        res = chrome(binary, tmp, f"{url}&theme={theme}", (w, hgt), f"--screenshot={target}")
                        if res.returncode != 0 or not target.is_file():
                            problems.append(f"{name}: снимок {w} не получен")
                            continue
                        files.append({"file": target.name, "width": w, "height": hgt, "theme": theme,
                                      "sha256": hashlib.sha256(target.read_bytes()).hexdigest()})
            doc["dom_numbers_checked"] = dom_numbers
            doc["browser_interaction"] = interaction(binary, port, state, sources, shots, problems)
            doc["screenshots"] = files if shots is not None else "не запрошены"
    finally:
        server.shutdown()
        server.server_close()
    doc["problems"] = problems
    doc["result"] = "PASS" if not problems else "FAIL"
    return doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mc_demo.offline")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--shots", type=Path, default=None, help="каталог для снимков экранов")
    args = ap.parse_args(argv)
    doc = run(args.out, args.shots)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{doc['result']}: интерфейсы {doc['interfaces']}; " + "; ".join(doc.get("problems", [])[:8])[:900])
    return 0 if doc["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
