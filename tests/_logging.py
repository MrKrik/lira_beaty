"""Вспомогательное окружение для тестов структурированного логирования."""

from __future__ import annotations

import io
import json
import logging
from contextlib import contextmanager

import structlog

from lira_beaty.infrastructure import logging_setup


@contextmanager
def capture_logs(level: str = "INFO", fmt: str = "json"):
    """Включает structlog-логирование в StringIO и восстанавливает окружение."""
    buf = io.StringIO()
    root = logging.getLogger()
    old_level = root.level
    old_handlers = list(root.handlers)
    old_config = structlog.get_config()
    logging_setup.setup_logging(level, fmt=fmt, stream=buf)
    try:
        yield buf
    finally:
        for handler in list(root.handlers):
            if getattr(handler, "_lira_structured_handler", False):
                root.removeHandler(handler)
        for handler in old_handlers:
            if handler not in root.handlers:
                root.addHandler(handler)
        root.setLevel(old_level)
        structlog.configure(**old_config)
        logging_setup.clear_request_context()


def json_lines(buf: io.StringIO) -> list[dict]:
    return [
        json.loads(line)
        for line in buf.getvalue().splitlines()
        if line.strip()
    ]
