"""Резервное видео MARKET COMMAND: запись настоящей работы рабочего места (режим демонстрации, шаги 1–6, /case.html).

Сервер mc_demo.serve запускается из репозитория, Chrome без расширений; весь процесс — под `unshare -n` (сеть отключена,
поднят только loopback). Кадры — снимки экрана реальной вкладки после реальных щелчков; ничего не рисуется поверх,
кроме подписи шага при сборке видео. Сборка видео — scripts/build_demo_video.py.

    unshare -n python3 scripts/record_demo_video.py . /tmp/demo_frames
"""
from __future__ import annotations

import base64
import json
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO, OUT = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
sys.path.insert(0, str(REPO / "scripts"))
import browser_e2e as be  # noqa: E402
import clean_run as cr  # noqa: E402

W, H = 1920, 1080
CAPTIONS = {
    "s1": "Шаг 1. Реальный товар из каталога: хлеб пшеничный, цены Статкомитета (набор 1329), запуск без интернета",
    "s2": "Шаг 2. Ценовой сигнал F3: передача цены муки в цену хлеба. Это сигнал для проверки, не доказательство",
    "s2p": "Откуда число: у каждого числа есть источник, расчёт и хеш",
    "s3": "Шаг 3. Расследование F4: ядро не делает вывода, называет оставшиеся гипотезы и нужные данные",
    "s4": "Шаг 4. Данные специалиста: объём продаж и маржа. Введённое отделено от наблюдённого, вывода нет",
    "s5": "Шаг 5. Утверждение текстом F5: разбор полей и пересчёт по снимку данных",
    "s6": "Шаг 6. Дело: все шаги с хешами, выгрузка в HTML и JSON",
    "case": "Выгрузка дела /case.html: открывается без сервера и без интернета",
}


def main() -> int:
    cr.loopback_up()
    try:
        socket.create_connection(("93.184.216.34", 80), timeout=3).close()
        isolation = "ОШИБКА: внешний адрес достижим"
    except OSError:
        isolation = "сеть отключена (unshare -n): внешний адрес недостижим"
    head = subprocess.run(["git", "rev-parse", "--short=10", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="mc_video_"))
    port = be.free_port()
    srv = subprocess.Popen([sys.executable, "-m", "mc_demo.serve", "--port", str(port), "--quiet", "--journal",
                            str(tmp / "runs.jsonl")], cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(180):
        try:
            be.OPENER.open(base + "/health", timeout=2).read()
            break
        except Exception:
            time.sleep(0.5)
    br = be.Browser("/usr/bin/google-chrome", tmp, tmp / "dl")
    br.set_size(W, H)
    scenes: list[dict] = []

    def shot() -> bytes:
        br.drain(0.05)
        r = br.cdp.call("Page.captureScreenshot", {"format": "jpeg", "quality": 92, "captureBeyondViewport": False})
        return base64.b64decode(r["data"])

    def scene(key: str, hold_top: float, scroll_s: float, hold_end: float, max_screens: float = 2.6, fps: int = 12):
        """Кадры сцены: задержка вверху, плавная прокрутка вниз (каждый кадр — снимок), задержка внизу."""
        d = OUT / key
        d.mkdir(parents=True, exist_ok=True)
        frames = []
        br.js("window.scrollTo(0,0)")
        time.sleep(0.3)
        n = 0

        def put(data: bytes, dur: float):
            nonlocal n
            f = d / f"{n:04d}.jpg"
            f.write_bytes(data)
            frames.append({"file": f.name, "dur": round(dur, 4)})
            n += 1

        put(shot(), hold_top)
        height = br.js("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)") or H
        dist = max(0, min(height - H, int(H * max_screens)))
        steps = int(scroll_s * fps) if dist > 0 else 0
        for i in range(1, steps + 1):
            t = i / steps
            y = int(dist * (t * t * (3 - 2 * t)))          # плавный старт и остановка
            br.js(f"window.scrollTo(0,{y})")
            put(shot(), 1 / fps)
        if hold_end > 0:
            put(shot(), hold_end)
        scenes.append({"key": key, "caption": CAPTIONS[key], "url": br.url(), "frames": frames,
                       "seconds": round(sum(x["dur"] for x in frames), 2)})

    br.open(base + "/?screen=workbench&lang=ru&w.fn=demo&w.step=1")
    scene("s1", 6.0, 12.0, 3.0, max_screens=2.0)
    nxt = "document.querySelector('a[data-go=\"demo-next\"]')"
    br.click_where(nxt, "Далее → шаг 2")
    scene("s2", 7.0, 14.0, 3.0)
    # число с источником: щелчок по p-значению открывает панель «Откуда число»
    try:
        br.js("window.scrollTo(0,0)")
        br.click_where("document.querySelector('button.num[data-src=\"json:wbscr:p_value\"]')", "p-значение", wait=False)
        time.sleep(0.8)
        d = OUT / "s2p"
        d.mkdir(parents=True, exist_ok=True)
        (d / "0000.jpg").write_bytes(shot())
        scenes.append({"key": "s2p", "caption": CAPTIONS["s2p"], "url": br.url(), "frames": [{"file": "0000.jpg", "dur": 9.0}],
                       "seconds": 9.0})
    except Exception as e:  # панель не открылась — в видео её не будет, это видно в манифесте
        scenes.append({"key": "s2p", "error": str(e)[:200]})
    for k in ("s3", "s4", "s5", "s6"):
        br.click_where(nxt, f"Далее → {k}")
        scene(k, 7.0, 15.0, 4.0)
    br.click_where("document.querySelector('a[data-go=\"case-html\"]')", "дело HTML")
    scene("case", 5.0, 14.0, 4.0, max_screens=3.0)
    report = {"head": head, "isolation": isolation, "browser": br.version, "viewport": f"{W}x{H}",
              "console_errors": br.console_errors, "external_requests": br.external, "requests": br.requests,
              "scenes": scenes}
    br.close()
    srv.terminate()
    (OUT / "record.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("head", "isolation", "console_errors", "external_requests", "requests")},
                     ensure_ascii=False))
    print({s["key"]: s.get("seconds", s.get("error")) for s in scenes})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
