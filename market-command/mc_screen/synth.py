"""Генератор синтетических миров для разработки и собственных тестов W9.

Это НЕ независимая оценка процедуры: её выполняет поток W2 своим закрытым набором. Миры этого файла
используются только для разработки, выбора объявленной конфигурации и измерений в evidence/w9/.
Все данные, созданные здесь, помечаются synthetic: true.

Мир: прирост ln цены входа — AR(1) со сдвигом; прирост ln цены товара
    dp_t = output_drift + Σ_k b_up[k]·max(x_{t−k}, 0) + Σ_k b_down[k]·min(x_{t−k}, 0) + common_t + e_t,
где x — собственное изменение цены входа, а наблюдаемое изменение цены входа равно x_t + common_t.
"""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, replace

SYM = (0.30, 0.20, 0.10, 0.05)


@dataclass(frozen=True)
class World:
    name: str
    months: int = 72
    b_up: tuple[float, ...] = SYM
    b_down: tuple[float, ...] = SYM
    input_drift: float = 0.004
    input_ar: float = 0.3
    input_sd: float = 0.03
    output_drift: float = 0.002
    noise_sd: float = 0.01
    noise_ar: float = 0.0
    noise_kind: str = "gauss"        # gauss | heavy (Стьюдент, 3 степени свободы) | hetero (разброс растёт с |x_t|)
    common_sd: float = 0.0           # общий скошенный фактор (полунормальный) в обеих ценах
    missing_share: float = 0.0       # доля пропущенных значений в каждом ряду

    @property
    def symmetric(self) -> bool:
        return self.b_up == self.b_down

    def but(self, name: str, **changes) -> "World":
        return replace(self, name=name, **changes)


def _rng(world: World, seed: int) -> random.Random:
    digest = hashlib.sha256(f"{world.name}|{seed}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _month_label(i: int, start_year: int = 2019) -> str:
    return f"{start_year + i // 12:04d}-{i % 12 + 1:02d}"


def generate_pair(world: World, seed: int, pair_id: str | None = None) -> dict:
    """Одна пара mc_screen.input/0.1; результат зависит только от (world, seed)."""
    rng = _rng(world, seed)
    burn = 24 + max(len(world.b_up), len(world.b_down))
    total = world.months + burn
    x, prev = [], 0.0
    for _ in range(total):
        prev = world.input_ar * prev + world.input_sd * math.sqrt(1 - world.input_ar ** 2) * rng.gauss(0, 1)
        x.append(world.input_drift + prev)
    common = [world.common_sd * abs(rng.gauss(0, 1)) if world.common_sd else 0.0 for _ in range(total)]
    noise, e = [], 0.0
    for t in range(total):
        if world.noise_kind == "heavy":
            shock = rng.gauss(0, 1) / math.sqrt(sum(rng.gauss(0, 1) ** 2 for _ in range(3)) / 3) / math.sqrt(3)
        else:
            shock = rng.gauss(0, 1)
        if world.noise_kind == "hetero":
            shock *= 0.5 + abs(x[t] - world.input_drift) / world.input_sd
        e = world.noise_ar * e + math.sqrt(1 - world.noise_ar ** 2) * shock
        noise.append(world.noise_sd * e)
    ln_out, ln_in, out_prices, in_prices = math.log(100.0), math.log(50.0), [], []
    for t in range(burn, total):
        dp = world.output_drift + common[t] + noise[t]
        dp += sum(b * max(x[t - k], 0.0) for k, b in enumerate(world.b_up))
        dp += sum(b * min(x[t - k], 0.0) for k, b in enumerate(world.b_down))
        ln_out += dp
        ln_in += x[t] + common[t]
        out_prices.append(math.exp(ln_out))
        in_prices.append(math.exp(ln_in))
    if world.missing_share:
        out_prices = [None if rng.random() < world.missing_share else v for v in out_prices]
        in_prices = [None if rng.random() < world.missing_share else v for v in in_prices]
    return {"pair_id": pair_id or f"{world.name}_{seed}", "output_name": f"синтетический товар ({world.name})",
            "input_name": "синтетический вход", "months": [_month_label(i) for i in range(world.months)],
            "output_price": out_prices, "input_price": in_prices}


def make_input(pairs: list[dict], name: str = "синтетические миры W9") -> dict:
    return {"schema": "mc_screen.input/0.1", "synthetic": True,
            "source": {"name": name, "ref": "mc_screen/synth.py", "sha256": None, "viewed_before_declaration": False},
            "pairs": pairs}


# ---------- объявленные миры для разработки ----------

BASE = World("null_base")
ASYM_MAGNITUDE = (0.10, 0.07, 0.03, 0.02)       # сумма 0,22 против 0,65 у роста: A = 0,43

NULL_WORLDS = (
    BASE,
    BASE.but("null_noise_ar_pos", noise_ar=0.5),
    BASE.but("null_noise_ar_neg", noise_ar=-0.4),
    BASE.but("null_trend", input_drift=0.010, output_drift=0.008),
    BASE.but("null_heavy_noise", noise_kind="heavy"),
    BASE.but("null_hetero_noise", noise_kind="hetero"),
    BASE.but("null_long_lag", b_up=(0.15, 0.10, 0.10, 0.10, 0.10, 0.10), b_down=(0.15, 0.10, 0.10, 0.10, 0.10, 0.10)),
    BASE.but("null_no_passthrough", b_up=(0.0,), b_down=(0.0,)),
    BASE.but("null_missing", missing_share=0.03),
    BASE.but("null_noisy", noise_sd=0.03),
    BASE.but("null_few_declines", input_drift=0.020),
)
# Мир вне допущений метода: общий скошенный фактор в обеих ценах (номинальные цены). Измеряется отдельно.
STRESS_NULL_WORLDS = (
    BASE.but("stress_common_factor", common_sd=0.015),
)
ALT_WORLDS = (
    BASE.but("alt_magnitude", b_down=ASYM_MAGNITUDE),
    BASE.but("alt_magnitude_small", b_down=(0.20, 0.13, 0.07, 0.03)),            # A = 0,22
    BASE.but("alt_magnitude_noisy", b_down=ASYM_MAGNITUDE, noise_sd=0.03),
    BASE.but("alt_magnitude_quiet", b_down=ASYM_MAGNITUDE, noise_sd=0.003),
    BASE.but("alt_magnitude_ar", b_down=ASYM_MAGNITUDE, noise_ar=0.5),
    BASE.but("alt_magnitude_trend", b_down=ASYM_MAGNITUDE, input_drift=0.010, output_drift=0.008),
    BASE.but("alt_magnitude_missing", b_down=ASYM_MAGNITUDE, missing_share=0.03),
    BASE.but("alt_lag0_only", b_up=(0.65,), b_down=(0.22,)),
    BASE.but("alt_lag3_only", b_up=(0.0, 0.0, 0.0, 0.65), b_down=(0.0, 0.0, 0.0, 0.22)),
    BASE.but("alt_speed_inside_k", b_up=(0.65, 0.0, 0.0, 0.0), b_down=(0.0, 0.0, 0.0, 0.65)),   # A = 0 в пределах K
    BASE.but("alt_speed_beyond_k", b_up=(0.65,), b_down=(0.05, 0.05, 0.05, 0.05, 0.15, 0.15, 0.15)),
    BASE.but("alt_few_declines", b_down=ASYM_MAGNITUDE, input_drift=0.020),
    BASE.but("alt_short_series", b_down=ASYM_MAGNITUDE, months=36),
    BASE.but("alt_long_series", b_down=ASYM_MAGNITUDE, months=120),
)
WORLDS = {w.name: w for w in (*NULL_WORLDS, *STRESS_NULL_WORLDS, *ALT_WORLDS)}
