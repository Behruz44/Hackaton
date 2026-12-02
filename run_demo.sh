#!/usr/bin/env bash
# MARKET COMMAND — рабочее место специалиста, запуск без сети (Linux, macOS). Нужен Python 3.12 или 3.13.
# Интернет не нужен: зависимость (jsonschema) ставится из папки wheels. Порт: PORT=8765 (по умолчанию).
# CHECK=1 bash run_demo.sh — перед запуском ещё прогнать проверку чисел (mc_demo.check --sample 12, около минуты).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-python3}"
PORT="${PORT:-8765}"
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
if [ ! -x "$HERE/.venv/bin/python" ]; then
  "$PY" -m venv "$HERE/.venv"
  "$HERE/.venv/bin/python" -m pip install --quiet --no-index --find-links "$HERE/wheels" jsonschema==4.26.0
fi
cd "$HERE/market-command"
if [ "${CHECK:-0}" = "1" ]; then
  "$HERE/.venv/bin/python" -m mc_demo.check --sample 12
fi
echo "Рабочее место: http://127.0.0.1:${PORT}/   (раздел «Состояние и журнал» — самопроверка; остановить: Ctrl+C)"
exec "$HERE/.venv/bin/python" -m mc_demo.serve --port "$PORT"
