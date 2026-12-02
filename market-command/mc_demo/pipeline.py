"""Живой пересчёт: вход варианта -> ядро -> сборщик -> два проверяющих.

Заранее записанных ответов нет: каждый вызов run_variant запускает настоящее ядро (mc_core.engine.run_case),
сборщик пакета (mc_report.assemble) и обе проверки (mc_contracts.validate и mc_verify.checker) на том входе,
который построен из выбранных значений белого списка. Файлы не создаются: всё в памяти процесса.
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

from mc_contracts.validate import validate
from mc_core.engine import run_case
from mc_report.assemble import AssemblyError, assemble_docs
from mc_verify.checker import check_document

from .cases import ROOT, Case

STATIC_INPUTS = ("handoffs/w3/base.json", "handoffs/w4/price_rise.json", "handoffs/w5/detector_supported.json")
_LOCK = threading.Lock()  # ядро и проверяющие вызываются по одному: сервер многопоточный


@dataclass
class Checked:
    """Пакет и результат двух независимых проверок."""
    bundle: dict | None
    contracts: list[str] = field(default_factory=list)   # нарушения по mc_contracts.validate
    verify: list[str] = field(default_factory=list)      # нарушения по mc_verify.check
    error: str | None = None                             # этап и причина, если пакет не получен
    stage: str | None = None
    input_doc: dict | None = None
    sources: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.bundle is not None and not self.contracts and not self.verify


def _check(bundle: dict) -> tuple[list[str], list[str]]:
    return [str(i) for i in validate(bundle)], [f.line() for f in check_document(bundle).findings]


def run_variant(case: Case, selection: dict[str, str]) -> Checked:
    """Запускает ядро на входе выбранного варианта и проверяет собранный пакет двумя реализациями."""
    with _LOCK:
        doc = case.build(selection)
        try:
            out = run_case(doc)
        except Exception as exc:  # отказ ядра — результат, который показывается зрителю, а не падение сервера
            return Checked(None, error=f"{type(exc).__name__}: {exc}", stage="core", input_doc=doc)
        try:
            bundle = assemble_docs([("ядро mc_core", out)])
        except AssemblyError as exc:
            return Checked(None, error="; ".join(exc.problems), stage="assemble", input_doc=doc)
        contracts, verify = _check(bundle)
        return Checked(bundle, contracts, verify, input_doc=doc)


def load_files(files: list[tuple[str, Path]]) -> Checked:
    """Пакет из файлов передач: (имя для экрана, путь). Сборщик добавляет журнал, пакет проверяют оба проверяющих."""
    sources, docs = [], []
    for rel, path in files:
        if not path.is_file():
            return Checked(None, error=f"нет файла передачи {rel}", stage="read", sources=sources)
        raw = path.read_bytes()
        sources.append({"file": rel, "sha256": hashlib.sha256(raw).hexdigest()})
        try:
            docs.append((rel, json.loads(raw.decode("utf-8"))))
        except ValueError:
            return Checked(None, error=f"файл передачи {rel} не читается как JSON", stage="read", sources=sources)
    with _LOCK:
        try:
            bundle = assemble_docs(docs)
        except AssemblyError as exc:
            return Checked(None, error="; ".join(exc.problems), stage="assemble", sources=sources)
        except (KeyError, TypeError, ValueError) as exc:   # передача не того вида: это сообщение, а не падение сервера
            return Checked(None, error=f"передача не разобрана: {type(exc).__name__}", stage="assemble", sources=sources)
        contracts, verify = _check(bundle)
    return Checked(bundle, contracts, verify, sources=sources)


def load_static(root: Path = ROOT, inputs: tuple[str, ...] = STATIC_INPUTS) -> Checked:
    """Пакет из передач потоков W3, W4, W5 в репозитории: для экранов PROOF ENGINE и BLINDSPOT."""
    return load_files([(rel, root / rel) for rel in inputs])


REAL_CLAIMS_GLOB = "handoffs/w4/real_claims*.json"
REAL_CASE_GLOB = "handoffs/w3/real_*.json"


def claim_files(root: Path = ROOT, explicit: tuple = ()) -> list[tuple[str, Path]]:
    """Передачи с реальными утверждениями: названные оператором (--claims) и handoffs/w4/real_claims*.json."""
    found = [(Path(x).name, Path(x)) for x in explicit]
    found += [(f"handoffs/w4/{x.name}", x) for x in sorted(root.glob(REAL_CLAIMS_GLOB))]
    return found


def real_case_file(root: Path = ROOT) -> tuple[str, Path] | None:
    """Передача W3 с реальным case: у передачи утверждений W4 своего case нет (вопрос W4 к W0), его прикладывает W3."""
    for x in sorted(root.glob(REAL_CASE_GLOB)):
        return f"handoffs/w3/{x.name}", x
    return None


def load_claims(root: Path = ROOT, explicit: tuple = ()) -> list[Checked]:
    """Каждая передача реальных утверждений собирается в свой пакет вместе с case из передачи W3 о реальных данных;
    с синтетическим примером она не смешивается."""
    items = claim_files(root, explicit)
    case = real_case_file(root)
    if items and case is None:
        return [Checked(None, error="нет передачи W3 с реальным case (handoffs/w3/real_*.json): у передачи утверждений "
                                    "своего case нет", stage="assemble") for _ in items]
    return [load_files([case, item]) for item in items]
