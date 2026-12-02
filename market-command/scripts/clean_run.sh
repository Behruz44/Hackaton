#!/usr/bin/env bash
# Запуск на чистой машине: свежий клон репозитория, окружение из офлайн-колёс, без сети (unshare -n).
#   bash scripts/clean_run.sh <репозиторий> [--as-of 2026-12-02] [--out-dir <каталог>]
# Колёса: $WHEELS или --wheels <каталог>, только чтение (пакет защиты: каталог wheels рядом с run_demo.sh).
# Итог — evidence/mvp/integration/clean_run_<head>.json; код возврата 0, если все шаги прошли.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec "${PYTHON:-python3}" "$HERE/clean_run.py" "$@"
