"""Подъём lo в mc_demo.offline: те же вызовы ioctl с теми же аргументами и в том же порядке, на любой ОС.

Настоящий fcntl есть только на Linux, поэтому он подменяется записывающим модулем."""
from __future__ import annotations

import struct
import sys
import types

from mc_demo import offline


def test_loopback_up_issues_same_ioctls(monkeypatch):
    calls = []

    def ioctl(fd, request, arg):
        calls.append((request, arg))
        if request == 0x8913:   # SIOCGIFFLAGS: ядро возвращает текущие флаги (выключен, IFF_RUNNING)
            return struct.pack("16sH22x", b"lo", 0x40)
        return arg

    monkeypatch.setitem(sys.modules, "fcntl", types.SimpleNamespace(ioctl=ioctl))
    offline.loopback_up()
    assert calls == [
        (0x8913, struct.pack("16sH22x", b"lo", 0)),
        (0x8914, struct.pack("16sH22x", b"lo", 0x40 | 0x1)),
    ]


def test_module_does_not_import_fcntl_at_top_level():
    assert not hasattr(offline, "fcntl")
