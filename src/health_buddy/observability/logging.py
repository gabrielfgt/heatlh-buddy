"""Logging estruturado (structlog quando disponível; senão stdlib JSON-ish).

Em contexto clínico é essencial reconstruir POR QUE um alerta foi gerado. Logs
estruturados com correlation_id + a trilha de auditoria (store/audit.py) cobrem
depuração e auditoria.
"""

from __future__ import annotations

import json
import logging
import sys

_CONFIGURED = False


def _configure() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    try:  # pragma: no cover - dependência opcional
        import structlog

        structlog.configure(
            processors=[
                structlog.processors.add_log_level,
                structlog.processors.TimeStamper(fmt="iso"),
                structlog.processors.JSONRenderer(),
            ]
        )
    except ImportError:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root = logging.getLogger("health_buddy")
        if not root.handlers:
            root.addHandler(handler)
            root.setLevel(logging.INFO)
    _CONFIGURED = True


class _StdLogger:
    def __init__(self, name: str) -> None:
        self._log = logging.getLogger(f"health_buddy.{name}")

    def _emit(self, level: int, event: str, **kw) -> None:
        self._log.log(level, f"{event} {json.dumps(kw, default=str, ensure_ascii=False)}" if kw else event)

    def info(self, event: str, **kw) -> None:
        self._emit(logging.INFO, event, **kw)

    def warning(self, event: str, **kw) -> None:
        self._emit(logging.WARNING, event, **kw)

    def error(self, event: str, **kw) -> None:
        self._emit(logging.ERROR, event, **kw)


def get_logger(name: str = "app"):
    _configure()
    try:  # pragma: no cover
        import structlog

        return structlog.get_logger(name)
    except ImportError:
        return _StdLogger(name)
