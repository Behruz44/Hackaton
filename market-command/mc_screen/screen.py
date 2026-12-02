"""Скрининг асимметрии переноса издержек: вход mc_screen.input/0.1 -> выход mc_screen.signal/0.1.

Результат — сигнал для исследования. Он не является доказательством нарушения (решение владельца 26.11.2026).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from jsonschema import Draft202012Validator

from mc_contracts.hashing import canonical, content_hash, sha256_hex

from . import PROCEDURE_NAME, PROCEDURE_VERSION, baselines, explain
from .linalg import CollinearError
from .model import bootstrap_pvalue, fit, holm, pair_seed
from .prep import SCHEMA_DIR, prepare, validate_input

CONFIG_SCHEMA = json.loads((SCHEMA_DIR / "config.schema.json").read_text(encoding="utf-8"))
SIGNAL_SCHEMA = json.loads((SCHEMA_DIR / "signal.schema.json").read_text(encoding="utf-8"))
_CONFIG_VALIDATOR = Draft202012Validator(CONFIG_SCHEMA)
_SIGNAL_VALIDATOR = Draft202012Validator(SIGNAL_SCHEMA)
ROUND_DIGITS = 10


class ConfigError(ValueError):
    """Конфигурация не соответствует mc_screen.config/0.1."""


class OutputError(RuntimeError):
    """Собранный выход не проходит собственную схему: это дефект реализации, а не входа."""


def validate_config(config) -> None:
    errors = sorted(_CONFIG_VALIDATOR.iter_errors(config), key=lambda e: list(map(str, e.absolute_path)))
    if errors:
        raise ConfigError("; ".join(f"{'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}" for e in errors[:10]))
    need = 2 * config["lag_k"] + 4          # хотя бы одна степень свободы остатков полной модели
    if config["min_data"]["rows"] < need:
        raise ConfigError(f"min_data.rows меньше 2K+4 = {need}")
    if config["bootstrap"]["block_length"] > config["min_data"]["rows"]:
        raise ConfigError("bootstrap.block_length больше min_data.rows")


def validate_output(doc) -> None:
    errors = sorted(_SIGNAL_VALIDATOR.iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    if errors:
        raise OutputError("; ".join(f"{'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}" for e in errors[:10]))
    if doc["content_hash"] != content_hash(doc):
        raise OutputError("content_hash не совпадает с содержимым")
    if doc["family"]["size"] != len(doc["signals"]):
        raise OutputError("размер семейства не равен числу пар")


def _r(x):
    """Округление чисел выходного документа; None, целые и нечисла проходят как есть (±inf заменяется на None)."""
    if isinstance(x, float):
        return round(x, ROUND_DIGITS) + 0.0 if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _r(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_r(v) for v in x]
    return x


def _analyse(pair: dict, config: dict) -> dict:
    """Всё, что считается по одной паре до поправки на семейство."""
    lag_k, zone, need = config["lag_k"], config["dead_zone"], config["min_data"]
    s = prepare(pair, lag_k)
    counts = {"n": len(s.rows),
              "up": sum(1 for t in s.rows if s.dc[t] > zone),
              "down": sum(1 for t in s.rows if s.dc[t] < -zone)}
    reasons = [name for name, short in (("too_few_rows", counts["n"] < need["rows"]),
                                        ("too_few_input_up", counts["up"] < need["input_up"]),
                                        ("too_few_input_down", counts["down"] < need["input_down"])) if short]
    f = None
    if not reasons:
        try:
            f = fit(s)
        except CollinearError:
            reasons = ["collinear_design"]
    boot = None
    if f is not None:
        b = config["bootstrap"]
        boot = bootstrap_pvalue(f, b["replicates"], b["block_length"], pair_seed(b["seed"], pair["pair_id"]))
    return {"pair": pair, "series": s, "counts": counts, "reasons": reasons, "fit": f, "boot": boot,
            "b1": baselines.b1_window_count(s, config["baselines"]["b1"]),
            "b2_p": None if f is None else baselines.b2_p_value(f.t_stat, f.n - f.p)}


def _status(p_adjusted: float | None, alpha: float) -> str:
    if p_adjusted is None:
        return "insufficient_data"
    return "signal" if p_adjusted <= alpha else "no_signal"


def _signal(a: dict, p_adjusted, b2_adjusted, family_size: int, config: dict, viewed: bool) -> dict:
    pair, s, f, boot, counts = a["pair"], a["series"], a["fit"], a["boot"], a["counts"]
    alpha, lag_k = config["family"]["alpha"], config["lag_k"]
    status = _status(p_adjusted, alpha)
    details = {
        "reasons": a["reasons"],
        "n_months_total": len(s.months),
        "n_missing_output": sum(v is None for v in s.lp),
        "n_missing_input": sum(v is None for v in s.lc),
        "first_month_used": s.months[s.rows[0]] if s.rows else None,
        "last_month_used": s.months[s.rows[-1]] if s.rows else None,
        "baselines": {"b1": a["b1"],
                      "b2": {"status": _status(b2_adjusted, alpha), "p_value": a["b2_p"], "p_adjusted": b2_adjusted}},
    }
    if f is None:
        text = explain.text_insufficient(pair, a["reasons"], counts, config["min_data"], viewed)
        numbers = dict.fromkeys(("cpt_up", "cpt_down", "asymmetry", "p_value", "p_adjusted"))
        lags, shown = [], []
    else:
        lags = explain.by_lag(f, lag_k)
        shown, total, evaluated = [], 0, 0
        if status == "signal":
            found, evaluated = explain.episodes(s, f, config["dead_zone"], config["explanation"]["episode_min_gap"])
            total, shown = len(found), found[:config["explanation"]["max_episodes"]]
            details["episodes_found"], details["decline_months_evaluated"] = total, evaluated
        text = explain.text_tested(pair, status, s, f, counts, boot.p_value, p_adjusted, family_size, alpha,
                                   lags, shown, total, evaluated, viewed,
                                   config["explanation"]["episode_min_gap"])
        numbers = {"cpt_up": f.cpt_up, "cpt_down": f.cpt_down, "asymmetry": f.asymmetry,
                   "p_value": boot.p_value, "p_adjusted": p_adjusted}
        details.update({
            "n_parameters": f.p, "degrees_of_freedom": f.n - f.p, "t_stat": f.t_stat, "intercept": f.beta[0],
            "rss": f.rss, "rss_symmetric": f.rss_sym, "degenerate": f.degenerate, "min_tau": f.min_tau,
            "symmetric_model": {"intercept": f.beta_sym[0], "b": f.beta_sym[1:], "cpt": math.fsum(f.beta_sym[1:])},
            "bootstrap": {"replicates": boot.replicates, "block_length": config["bootstrap"]["block_length"],
                          "seed_int": None if boot.seed_int is None else str(boot.seed_int),
                          "count_ge": boot.count_ge, "near_ties": boot.near_ties, "skipped": boot.skipped},
        })
    return _r({
        "pair_id": pair["pair_id"], "status": status,
        "n_months_used": counts["n"], "n_input_up": counts["up"], "n_input_down": counts["down"], "lag_k": lag_k,
        **numbers,
        "explanation": {"by_lag": lags, "episodes": shown, "text": text},
        "limits": explain.limits(viewed, status), "needed_data": explain.needed_data(status, config["min_data"]),
        "details": details,
    })


def screen(doc: dict, config: dict) -> dict:
    """Возвращает документ mc_screen.signal/0.1. Поднимает ConfigError или prep.InputError при негодных аргументах."""
    validate_config(config)
    validate_input(doc)
    analysed = [_analyse(pair, config) for pair in doc["pairs"]]
    family_size = len(analysed)
    p_adjusted = holm([None if a["boot"] is None else a["boot"].p_value for a in analysed], family_size)
    b2_adjusted = holm([a["b2_p"] for a in analysed], family_size)
    viewed = doc["source"]["viewed_before_declaration"]
    out = {
        "schema": "mc_screen.signal/0.1",
        "procedure": {"name": PROCEDURE_NAME, "version": PROCEDURE_VERSION,
                      "config_sha256": "sha256:" + sha256_hex(canonical(config))},
        "synthetic": doc["synthetic"],
        "source": doc["source"],
        "input_sha256": "sha256:" + sha256_hex(canonical(doc)),
        "family": {"alpha": config["family"]["alpha"], "method": "holm", "size": family_size},
        "not_a_legal_finding": True,
        "signals": [_signal(a, pa, pb, family_size, config, viewed)
                    for a, pa, pb in zip(analysed, p_adjusted, b2_adjusted)],
    }
    out["content_hash"] = content_hash(out)
    validate_output(out)
    return out


def load_json(path: str | Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dump_json(doc: dict) -> str:
    """Каноническая запись файла: ключи по алфавиту, отступ 2, перевод строки в конце."""
    return json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
