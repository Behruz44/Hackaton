"""Price Transmission Screening: скрининг асимметрии переноса издержек (поток W9).

Результат — сигнал для исследования. Он не доказывает нарушение и не является юридическим выводом.
Метод целиком описан в SPEC.md; объявленная конфигурация — declared.json.
"""

PROCEDURE_NAME = "pts_adl_asymmetry"
PROCEDURE_VERSION = "0.1.1"

from .screen import screen  # noqa: E402

__all__ = ["PROCEDURE_NAME", "PROCEDURE_VERSION", "screen"]
