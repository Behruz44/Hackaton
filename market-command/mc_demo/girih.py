"""Гирих страницы: сетка «звезда и крест» из восьмиконечных звёзд хатам — то же построение, что в презентации
(docs/pitch_deck/tools/charts.py: star_points и girih), чтобы демо и колода были одной системой.

Звёзды {8/2} стоят на квадратной решётке и касаются лучами, промежутки между ними — кресты цвета фона; в каждой
второй клетке — малая звезда-розетка. Узор строится кодом, это общественное достояние. В разметке только фигуры:
ни текста, ни цифр в содержимом элементов, ни внешних ссылок; цвета задают классы a, b, r и переменные стилей.

Фигура звезды описана один раз (<path id="mc-k">, <path id="mc-r"> в шапке страницы), полосы ссылаются на неё
через <use href="#…">: полоса шапки — около ста звёзд, без повторения координат каждой вершины.
"""
from __future__ import annotations

import math

PITCH = 40           # шаг решётки в единицах рисунка: звезда радиусом 20 касается соседей лучами
ROSETTE = 0.34       # радиус розетки от радиуса звезды (как в презентации)


def star_points(cx: float, cy: float, R: float) -> list[tuple[float, float]]:
    """Восьмиконечная звезда хатам {8/2}: два квадрата; внутренние вершины на R·cos45°/cos22,5°."""
    r = R * math.cos(math.pi / 4) / math.cos(math.pi / 8)
    return [(cx + (R if k % 2 == 0 else r) * math.cos(k * math.pi / 8),
             cy + (R if k % 2 == 0 else r) * math.sin(k * math.pi / 8)) for k in range(16)]


def _path(R: float) -> str:
    return "M" + "L".join(f"{x:.2f} {y:.2f}" for x, y in star_points(0.0, 0.0, R)) + "Z"


DEFS = (f'<defs><path id="mc-k" d="{_path(PITCH / 2)}"/><path id="mc-r" d="{_path(PITCH / 2 * ROSETTE)}"/></defs>')


def tiles(W: float, H: float, ox: float, oy: float) -> str:
    """Звёзды решётки, видимые в поле W×H; начало решётки — (ox, oy). Цвет звезды чередуется по клеткам."""
    R = PITCH / 2
    out = []
    for j in range(-1, int(H / PITCH) + 2):
        for i in range(-1, int(W / PITCH) + 2):
            cx, cy = ox + i * PITCH, oy + j * PITCH
            if cx < -R or cx > W + R or cy < -R or cy > H + R:
                continue
            kind = "a" if (i + j) % 2 == 0 else "b"
            out.append(f'<use href="#mc-k" x="{cx:g}" y="{cy:g}" class="{kind}"/>')
            if kind == "a":
                out.append(f'<use href="#mc-r" x="{cx:g}" y="{cy:g}" class="r"/>')
    return "".join(out)


def band(cls: str, W: int, H: int, ox: float, oy: float, defs: bool = False, align: str = "xMaxYMid") -> str:
    """Полоса узора: украшение, скрытое от программ чтения; рисунок обрезается по рамке элемента (slice)."""
    return (f'<svg class="girih {cls}" viewBox="0 0 {W} {H}" preserveAspectRatio="{align} slice" aria-hidden="true" '
            f'focusable="false">' + (DEFS if defs else "") + tiles(W, H, ox, oy) + "</svg>")


# шапка страницы: широкая полоса в три ряда звёзд (средний целиком), справа налево гаснет в цвет шапки
HEADER = band("g-head", 1440, 64, 20, 32, defs=True)
# край крупного блока итога: вертикальная полоса в три звезды шириной, высоты хватает на любой блок
HERO = band("g-hero", 120, 400, 20, 20, align="xMinYMin")
# пустое состояние панели «Откуда число»: одна звезда с розеткой
STAR = ('<svg class="girih g-star" viewBox="-22 -22 44 44" aria-hidden="true" focusable="false">'
        '<use href="#mc-k" x="0" y="0" class="a"/><use href="#mc-r" x="0" y="0" class="r"/></svg>')
