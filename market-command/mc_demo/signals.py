"""Сигналы переноса издержек: чтение файла формата mc_screen.signal/0.1 (интерфейс скрининга, версия 0.1).

Рабочее место только читает файл; кода потока скрининга оно не импортирует. Откуда берётся файл:

    1. файл, названный оператором:  python -m mc_demo.serve --signals путь/к/файлу.json
    2. все файлы handoffs/w9/*.json этого формата (появятся после сдачи потока скрининга)
    3. если ни того ни другого нет — demo/sample/signals_example.json: пример формата с вымышленными значениями,
       на экране он подписан «ПРИМЕР ФОРМАТА»

У каждого файла пересчитывается content_hash (mc_contracts.hashing, документ без поля content_hash); экран
показывает, сошёлся ли он с записанным.

    python -m mc_demo.signals --make-example demo/sample/signals_example.json
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from mc_contracts.hashing import content_hash

from .cases import ROOT

SCHEMA = "mc_screen.signal/0.1"
EXAMPLE = "demo/sample/signals_example.json"
HANDOFF_DIR = "handoffs/w9"
STATUSES = ("signal", "no_signal", "insufficient_data")


class SignalFile:
    """Один файл сигналов: документ, хеш файла и результат пересчёта content_hash."""

    def __init__(self, path: Path, rel: str, key: str, example: bool = False):
        self.path, self.rel, self.key, self.example = path, rel, key, example
        self.error: str | None = None
        self.doc: dict = {}
        self.sha256 = ""
        self.recorded_hash: str | None = None
        self.computed_hash: str | None = None
        try:
            raw = path.read_bytes()
            self.sha256 = hashlib.sha256(raw).hexdigest()
            doc = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError) as exc:
            self.error = f"файл не читается: {type(exc).__name__}"
            return
        problem = shape_problem(doc)
        if problem:
            self.error = problem
            return
        self.doc = doc
        self.recorded_hash = doc.get("content_hash") if isinstance(doc.get("content_hash"), str) else None
        try:
            self.computed_hash = content_hash(doc)
        except (TypeError, ValueError):
            self.computed_hash = None   # не канонизируется (например, NaN): хеш не сошёлся

    @property
    def hash_ok(self) -> bool:
        return self.recorded_hash is not None and self.recorded_hash == self.computed_hash

    @property
    def source(self) -> dict:
        return {"doc": self.doc, "rel": self.rel, "sha256": self.sha256}


def shape_problem(doc) -> str | None:
    """Минимум, без которого таблицу нельзя построить. Остальное показывается как есть."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return f"ожидался документ формата {SCHEMA}"
    signals = doc.get("signals")
    if not isinstance(signals, list):
        return "нет списка signals"
    for i, s in enumerate(signals):
        if not isinstance(s, dict) or not isinstance(s.get("pair_id"), str) or s.get("status") not in STATUSES:
            return f"signals[{i}]: нужны pair_id и status из {STATUSES}"
    return None


def discover(root: Path = ROOT, explicit: Path | None = None) -> list[tuple[Path, str, bool]]:
    """Какие файлы показывать: (путь, имя для экрана, это пример формата). Порядок описан в начале модуля."""
    if explicit is not None:
        return [(explicit, explicit.name, False)]
    found = []
    folder = root / HANDOFF_DIR
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and doc.get("schema") == SCHEMA:
            found.append((path, f"{HANDOFF_DIR}/{path.name}", False))
    if found:
        return found
    example = root / EXAMPLE
    return [(example, EXAMPLE, True)] if example.is_file() else []


def load(root: Path = ROOT, explicit: Path | None = None) -> list[SignalFile]:
    return [SignalFile(path, rel, f"sig{i}", example) for i, (path, rel, example) in enumerate(discover(root, explicit))]


# ---------- пример формата ----------

def example() -> dict:
    """Пример формата с вымышленными значениями. Это не результат процедуры скрининга и не оценка рынка."""
    note = "Пример формата: значение вымышлено и ничего не говорит о рынке."
    doc = {
        "schema": SCHEMA,
        "procedure": {"name": "pts_adl_asymmetry", "version": "format-example", "config_sha256": None},
        "synthetic": True,
        "source": {"name": "пример формата (W6): значения вымышлены", "ref": EXAMPLE, "sha256": None,
                   "viewed_before_declaration": False},
        "input_sha256": None,
        "family": {"alpha": 0.05, "method": "holm", "size": 3},
        "not_a_legal_finding": True,
        "signals": [
            {"pair_id": "example_pair_a", "status": "signal", "n_months_used": 48, "n_input_up": 21, "n_input_down": 17,
             "lag_k": 3, "cpt_up": 0.82, "cpt_down": 0.31, "asymmetry": 0.51, "p_value": 0.004, "p_adjusted": 0.012,
             "explanation": {
                 "by_lag": [{"lag": 0, "b_up": 0.41, "b_down": 0.12}, {"lag": 1, "b_up": 0.23, "b_down": 0.1},
                            {"lag": 2, "b_up": 0.11, "b_down": 0.06}, {"lag": 3, "b_up": 0.07, "b_down": 0.03}],
                 "episodes": [{"month": "2030-03", "input_change": -0.06, "output_change": 0.0},
                              {"month": "2030-09", "input_change": 0.05, "output_change": 0.04}],
                 "text": "Пример текста объяснения: рост цены входа переносился в цену товара сильнее, чем снижение."},
             "limits": [note, "Пример ограничения: ряд короткий, лаги длиннее объявленного не проверялись."],
             "needed_data": ["Пример: закупочные цены производителя за те же месяцы."], "details": {}},
            {"pair_id": "example_pair_b", "status": "no_signal", "n_months_used": 52, "n_input_up": 24,
             "n_input_down": 20, "lag_k": 3, "cpt_up": 0.44, "cpt_down": 0.47, "asymmetry": -0.03, "p_value": 0.61,
             "p_adjusted": 1.0,
             "explanation": {"by_lag": [{"lag": 0, "b_up": 0.3, "b_down": 0.29}, {"lag": 1, "b_up": 0.14, "b_down": 0.18}],
                             "episodes": [], "text": "Пример текста объяснения: асимметрии не видно."},
             "limits": [note], "needed_data": [], "details": {}},
            {"pair_id": "example_pair_c", "status": "insufficient_data", "n_months_used": 9, "n_input_up": 6,
             "n_input_down": 1, "lag_k": 3, "cpt_up": None, "cpt_down": None, "asymmetry": None, "p_value": None,
             "p_adjusted": None,
             "explanation": {"by_lag": [], "episodes": [],
                             "text": "Пример текста объяснения: месяцев со снижением цены входа меньше объявленного минимума."},
             "limits": [note], "needed_data": ["Пример: более длинный ряд цен входа."], "details": {}},
        ],
    }
    doc["content_hash"] = content_hash(doc)
    return doc


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] == "--make-example":
        Path(args[1]).write_text(json.dumps(example(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"OK {args[1]}: пример формата {SCHEMA}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
