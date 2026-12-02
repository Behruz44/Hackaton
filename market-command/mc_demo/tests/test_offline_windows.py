"""Совместимость с Windows: модуль mc_demo.offline импортируется без fcntl (на Windows его нет)."""
import importlib
import sys

import pytest


def test_offline_imports_without_fcntl(monkeypatch):
    monkeypatch.setitem(sys.modules, "fcntl", None)          # import fcntl -> ImportError, как на Windows
    sys.modules.pop("mc_demo.offline", None)
    mod = importlib.import_module("mc_demo.offline")
    assert callable(mod.run) and callable(mod.interfaces)
    with pytest.raises(RuntimeError, match="только в Linux"):
        mod.loopback_up()
    sys.modules.pop("mc_demo.offline", None)                 # следующий импорт — с настоящим fcntl
