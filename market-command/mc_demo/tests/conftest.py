"""Общие заготовки тестов рабочего места: состояние сервера и независимо прочитанные источники."""
from __future__ import annotations

import pytest

from mc_demo import check
from mc_demo.views import State


@pytest.fixture(scope="session")
def loaded() -> tuple[State, check.Sources]:
    """Состояние сервера и независимо прочитанные источники создаются подряд: если файл данных перепишут между
    двумя чтениями, проверка честно сообщит об устаревшем хеше на экране (см. тест ниже), а не о дефекте экрана."""
    st = State()
    return st, check.Sources(st)


@pytest.fixture(scope="session")
def state(loaded) -> State:
    return loaded[0]


@pytest.fixture(scope="session")
def sources(loaded) -> check.Sources:
    return loaded[1]
