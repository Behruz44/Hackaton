"""Реальные случаи экрана «Расследование»: пары «товар — прямой вход» на данных Статкомитета.

Вход ядра строит модуль W0 mc_model.real_case по соответствию mc_model/real_pairs.json: здесь ничего не выбирается
и не отбирается по результату. Зритель выбирает пару и последний месяц годового окна из белого списка — все
полные окна всех объявленных пар. По умолчанию показывается самое свежее окно первой пары.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from mc_model import real_case

from .cases import ROOT, Rejected

OBSERVATIONS = "handoffs/w1/siat_1329_observations.json"
PAIRS = "mc_model/real_pairs.json"
WINDOWS = "evidence/integration/real_windows.json"
CREATED_AT = "2026-11-25T19:10:00Z"   # время создания кейса, если сводки прогона по всем окнам нет
REAL_ID = "real"


class RealError(Exception):
    """Реальные случаи недоступны: нет файла наблюдений или соответствия пар."""


def _load(path: Path, what: str):
    if not path.is_file():
        raise RealError(f"нет файла: {what}")
    raw = path.read_bytes()
    try:
        return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()
    except ValueError as exc:
        raise RealError(f"файл не читается как JSON: {what}") from exc


class RealCases:
    """Объявленные пары, наблюдения W1 и белый список окон."""

    id = REAL_ID

    def __init__(self, root: Path = ROOT):
        self.config, self.pairs_sha256 = _load(root / PAIRS, PAIRS)
        handoff, self.observations_sha256 = _load(root / OBSERVATIONS, OBSERVATIONS)
        self.pairs_source = {"doc": self.config, "rel": PAIRS, "sha256": self.pairs_sha256}
        try:
            self.observations = real_case.index_observations(handoff)
            self.pairs = {p["id"]: p for p in self.config["pairs"]}
        except (KeyError, TypeError, ValueError) as exc:
            raise RealError(f"наблюдения или соответствие пар не разобраны: {exc}") from exc
        self.windows_source = None   # сводка прогона координатора по всем окнам; её может не быть
        path = root / WINDOWS
        if path.is_file():
            try:
                doc, sha = _load(path, WINDOWS)
                if isinstance(doc, dict):
                    self.windows_source = {"doc": doc, "rel": WINDOWS, "sha256": sha}
            except RealError:
                self.windows_source = None
        declared = (self.windows_source or {}).get("doc", {}).get("created_at")
        self.created_at = declared if isinstance(declared, str) and declared else CREATED_AT
        months = sorted({m for _, m in self.observations})
        back = int(self.config["window_months"])
        self.windows: dict[str, list[str]] = {}
        for pid, pair in self.pairs.items():   # окно полное, если есть цена товара и цена входа в оба месяца
            self.windows[pid] = [t1 for t1 in months if all(
                (name, m) in self.observations for name in (pair["product"], pair["input"])
                for m in (t1, real_case._shift(t1, back)))]
        self.windows = {pid: w for pid, w in self.windows.items() if w}
        if not self.windows:
            raise RealError("ни у одной объявленной пары нет полного окна")

    def controls(self) -> dict[str, list[str]]:
        first = next(iter(self.windows))
        return {"pair": list(self.windows), "t1": list(reversed(self.windows[first]))}

    def selection(self, query: dict[str, str]) -> dict[str, str]:
        """Пара и последний месяц окна из белого списка; по умолчанию — первая пара и её самое свежее окно."""
        unknown = set(query) - {"pair", "t1"}
        if unknown:
            raise Rejected(f"неизвестные параметры: {sorted(unknown)}")
        pair = query.get("pair", next(iter(self.windows)))
        if pair not in self.windows:
            raise Rejected("pair: значение вне объявленного списка")
        t1 = query.get("t1", self.windows[pair][-1])
        if t1 not in self.windows[pair]:
            raise Rejected("t1: значение вне списка полных окон пары")
        return {"pair": pair, "t1": t1}

    def build(self, selection: dict[str, str]) -> dict:
        doc = real_case.build_case(self.observations, self.pairs[selection["pair"]], selection["t1"], self.created_at,
                                   self.config)
        if doc is None:   # белый список составлен из полных окон; сюда попасть нельзя, но молчать не будем
            raise Rejected("окно неполное")
        return doc
