"""Случаи расследования: каталог demo/cases/<имя>/ с описанием case.json и входом ядра input.json.

    python -m mc_demo.cases --write-input demo/cases/<имя>     # пересоздать input.json из case.json

case.json объявляет базовый сценарий и белый список вариантов, которые зритель может выбрать на странице.
Сервер принимает от браузера только ключи из этого списка; значения во вход ядра подставляет сам.
Вход ядра строится функцией mc_model.scenario.build_input (формат — mc_model/README.md).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

from mc_model.declared import MEASUREMENTS
from mc_model.scenario import build_input

ROOT = Path(__file__).resolve().parent.parent
CASES_DIR = ROOT / "demo" / "cases"
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
AVAILABILITY = ("available_public", "requires_request", "requires_audit", "unavailable")
MEASUREMENT_IDS = tuple(m["id"] for m in MEASUREMENTS)
VARIABLES = tuple(m["variable"] for m in MEASUREMENTS)


class CaseError(Exception):
    """Описание случая не годится; сообщение называет файл и поле."""


class Rejected(Exception):
    """Запрос браузера вне белого списка."""


def _pair(x, where):
    if not (isinstance(x, list) and len(x) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in x)):
        raise CaseError(f"{where}: нужны два числа [t0, t1]")
    return float(x[0]), float(x[1])


class Case:
    """Один случай: базовый сценарий и объявленные варианты."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.id = folder.name
        if not NAME.fullmatch(self.id):
            raise CaseError(f"{folder}: имя каталога случая — строчные латинские буквы, цифры и подчёркивания")
        path = folder / "case.json"
        raw = path.read_bytes()
        self.sha256 = hashlib.sha256(raw).hexdigest()
        self.rel = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name
        try:
            self.doc = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise CaseError(f"{path}: не читается как JSON ({exc})") from exc
        d = self.doc
        try:
            self.scenario_id = d["scenario_id"]
            self.title, self.summary = d["title"], d["summary"]
            self.observed = {v: _pair(d["observed"][v], f"observed.{v}") for v in VARIABLES}
            c = d["controls"]
            self.availability = {m: list(c["availability"][m]) for m in MEASUREMENT_IDS}
            self.budgets, self.observations, self.noises = c["budget"], c["observations"], c["noise"]
        except (KeyError, TypeError) as exc:
            raise CaseError(f"{path}: нет обязательного поля {exc}") from exc
        if not NAME.fullmatch(str(self.scenario_id)):
            raise CaseError(f"{path}: scenario_id — строчные латинские буквы, цифры и подчёркивания")
        for m, options in self.availability.items():
            if not options or any(o not in AVAILABILITY for o in options) or len(set(options)) != len(options):
                raise CaseError(f"{path}: controls.availability.{m} — непустой список разных значений из {AVAILABILITY}")
        for name, options in (("budget", self.budgets), ("observations", self.observations), ("noise", self.noises)):
            keys = [o.get("key") for o in options] if isinstance(options, list) else []
            if not keys or any(not NAME.fullmatch(str(k)) for k in keys) or len(set(keys)) != len(keys):
                raise CaseError(f"{path}: controls.{name} — непустой список вариантов с разными ключами key")
            for o in options:
                if not all(isinstance(o.get("title", {}).get(lang), str) and o["title"][lang] for lang in ("ru", "uz")):
                    raise CaseError(f"{path}: controls.{name}.{o['key']} — нужен title на ru и uz")
        texts = [("title", self.title), ("summary", self.summary)]
        texts += [(f"controls.{o['key']}.title", o["title"]) for g in (self.budgets, self.observations, self.noises) for o in g]
        for where, pair in texts:
            for lang in ("ru", "uz"):
                value = pair.get(lang) if isinstance(pair, dict) else None
                if not isinstance(value, str) or not value:
                    raise CaseError(f"{path}: {where} — нужен текст на ru и uz")
                if any(ch.isdigit() for ch in value):
                    raise CaseError(f"{path}: {where}.{lang} — в тексте описания не должно быть цифр: "
                                    "число на экране появляется только из записей")
        for o in self.budgets:
            a = o.get("amount")
            if a is not None and (isinstance(a, bool) or not isinstance(a, (int, float)) or a < 0):
                raise CaseError(f"{path}: controls.budget.{o['key']}.amount — неотрицательное число или null")
        for o in self.observations:
            for v, pair in o.get("observed", {}).items():
                if v not in VARIABLES:
                    raise CaseError(f"{path}: controls.observations.{o['key']}: неизвестная переменная {v}")
                _pair(pair, f"controls.observations.{o['key']}.{v}")
        for o in self.noises:
            for m, e in o.get("noise_halfwidth", {}).items():
                if m not in MEASUREMENT_IDS or isinstance(e, bool) or not isinstance(e, (int, float)) or e < 0:
                    raise CaseError(f"{path}: controls.noise.{o['key']}: {m} — объявленное измерение и неотрицательное число")

    # --- белый список ---

    def controls(self) -> dict[str, list[str]]:
        """Имя параметра запроса -> допустимые значения; первое значение — базовое."""
        out = {f"av.{m}": list(options) for m, options in self.availability.items()}
        out["budget"] = [o["key"] for o in self.budgets]
        out["obs"] = [o["key"] for o in self.observations]
        out["noise"] = [o["key"] for o in self.noises]
        return out

    def selection(self, query: dict[str, str]) -> dict[str, str]:
        """Проверяет параметры запроса по белому списку и дополняет базовыми значениями."""
        allowed = self.controls()
        for key, value in query.items():
            if key not in allowed:
                raise Rejected(f"параметр {key!r} не объявлен в случае {self.id}")
            if value not in allowed[key]:
                raise Rejected(f"значение параметра {key!r} вне объявленного списка")
        return {key: query.get(key, options[0]) for key, options in allowed.items()}

    def option(self, group: str, key: str) -> dict:
        items = {"budget": self.budgets, "obs": self.observations, "noise": self.noises}[group]
        return next(o for o in items if o["key"] == key)

    def option_index(self, group: str, key: str) -> int:
        items = {"budget": self.budgets, "obs": self.observations, "noise": self.noises}[group]
        return [o["key"] for o in items].index(key)

    # --- вход ядра ---

    def build(self, selection: dict[str, str]) -> dict:
        """Вход ядра для выбранного варианта. selection уже проверен методом selection()."""
        observed = dict(self.observed)
        for v, pair in self.option("obs", selection["obs"]).get("observed", {}).items():
            observed[v] = _pair(pair, v)
        availability = {m: selection[f"av.{m}"] for m in MEASUREMENT_IDS}
        noise = {m: float(e) for m, e in self.option("noise", selection["noise"]).get("noise_halfwidth", {}).items()}
        amount = self.option("budget", selection["budget"]).get("amount")
        return build_input(self.scenario_id, observed, availability, noise, None if amount is None else float(amount))

    def base_input(self) -> dict:
        return self.build(self.selection({}))


def load_cases(folder: Path = CASES_DIR) -> dict[str, Case]:
    """Все случаи каталога, по имени. Каталог без case.json пропускается."""
    out = {}
    if folder.is_dir():
        for sub in sorted(p for p in folder.iterdir() if p.is_dir() and (p / "case.json").is_file()):
            out[sub.name] = Case(sub)
    return out


def dump_input(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] != "--write-input":
        print(__doc__)
        return 2
    case = Case(Path(argv[1]).resolve())
    (case.folder / "input.json").write_text(dump_input(case.base_input()), encoding="utf-8")
    print(f"OK {case.id}: input.json записан, вариантов управления {sum(len(v) for v in case.controls().values())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
