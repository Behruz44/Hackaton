"""Проверки сборки публичной версии: что именно считается находкой."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("public_export", ROOT / "scripts" / "public_export.py")
pe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe)


def _tree(tmp_path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def test_clean_tree_has_no_findings(tmp_path):
    out = _tree(tmp_path, {"a/readme.md": "sha256 870ecff6c7efc86d99812345678987654321, доля 0.998123456789, test@example.com"})
    assert pe.scan(out) == []


def test_email_and_phone_are_findings(tmp_path):
    mail = "@".join(("ivan.petrov", "stat-office.uz"))   # синтетический адрес собирается без склейки литералов
    phone = "+998 00" + " 000-00-00"   # синтетический образец формата (код оператора 00 не выдаётся), не номер из источника
    out = _tree(tmp_path, {"meta.json": f'{{"contact": "{mail}", "phone": "{phone}"}}'})
    found = "\n".join(pe.scan(out))
    assert "адрес электронной почты" in found and "телефонный номер" in found


def test_raw_source_file_and_private_dir_are_findings(tmp_path):
    out = _tree(tmp_path, {"data/raw/siat_1329_20261125/sdmx_data_1329.json": "{}", "private/w2_eval/salt.txt": "x"})
    found = "\n".join(pe.scan(out))
    assert "сырой файл источника" in found and "закрытый каталог" in found
