"""Структурированное (JSON) логирование: контекст request_id и user_id.

Все записи приложения и сторонних библиотек (aiohttp, aiogram, SQLAlchemy)
проходят через structlog + ``ProcessorFormatter`` и выводятся в stderr
по одной JSON-строке на запись. Поля ``request_id`` и ``user_id`` берутся
из contextvars, поэтому автоматически попадают и в логи, написанные внутри
``asyncio.to_thread`` (контекст копируется в рабочий поток).
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import uuid
from functools import partial
from typing import Any

import structlog

from .config import LOG_FORMAT, LOG_LEVEL

_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "lira_request_id", default=None
)
_user_id: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "lira_user_id", default=None
)

_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_LEVELS = {
    "CRITICAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
}
_FORMATS = ("json", "console")
_HANDLER_MARKER = "_lira_structured_handler"


def normalize_request_id(value: str | None) -> str | None:
    """Пропускает только безопасный идентификатор из заголовка X-Request-ID."""
    candidate = (value or "").strip()
    if candidate and _SAFE_REQUEST_ID.match(candidate):
        return candidate
    return None


def new_request_id() -> str:
    return "req-" + uuid.uuid4().hex[:16]


def bind_request_context(
    request_id: str | None = None, *, user_id: Any = None
) -> str:
    """Начинает контекст запроса/обновления и возвращает его request_id.

    Если ``request_id`` не передан или небезопасен, генерируется новый.
    ``user_id`` можно не указывать: тогда контекст пользователя сбрасывается.
    """
    current = normalize_request_id(request_id) or new_request_id()
    _request_id.set(current)
    _user_id.set(user_id)
    return current


def bind_user_id(user_id: Any) -> None:
    """Привязывает пользователя к текущему контексту (после проверки initData)."""
    if isinstance(user_id, str) and user_id.isdigit():
        user_id = int(user_id)
    _user_id.set(user_id)


def current_request_id() -> str | None:
    return _request_id.get()


def current_user_id() -> Any:
    return _user_id.get()


def clear_request_context() -> None:
    _request_id.set(None)
    _user_id.set(None)


def _add_request_context(_logger, _method_name, event_dict: dict) -> dict:
    request_id = _request_id.get()
    if request_id and "request_id" not in event_dict:
        event_dict["request_id"] = request_id
    user_id = _user_id.get()
    if user_id is not None and "user_id" not in event_dict:
        event_dict["user_id"] = user_id
    return event_dict


def _resolve_level(level: str | int | None) -> int:
    if isinstance(level, int):
        return level
    name = str(level or LOG_LEVEL or "INFO").strip().upper()
    return _LEVELS.get(name, logging.INFO)


def _resolve_format(fmt: str | None) -> str:
    value = str(fmt or LOG_FORMAT or "json").strip().lower()
    return value if value in _FORMATS else "json"


def setup_logging(
    level: str | int | None = None,
    *,
    fmt: str | None = None,
    stream=None,
) -> None:
    """Настраивает structlog и корневой stdlib-логгер на JSON (или console).

    Идемпотентна: повторный вызов заменяет только собственный обработчик,
    не затрагивая обработчики, добавленные другими инструментами.
    """
    level_no = _resolve_level(level)
    log_format = _resolve_format(fmt)

    shared_processors = [
        _add_request_context,
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True, key="timestamp"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
    ]
    if log_format == "console":
        renderer = structlog.dev.ConsoleRenderer(colors=False)
    else:
        renderer = structlog.processors.JSONRenderer(
            serializer=partial(json.dumps, ensure_ascii=False, default=str)
        )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARKER, False):
            root.removeHandler(handler)
    handler = logging.StreamHandler(stream or sys.stderr)
    setattr(handler, _HANDLER_MARKER, True)
    handler.setFormatter(formatter)
    root.addHandler(handler)
    root.setLevel(level_no)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )


def is_logging_configured() -> bool:
    """True, если корневой логгер уже обслуживает обработчик setup_logging."""
    root = logging.getLogger()
    return any(getattr(handler, _HANDLER_MARKER, False) for handler in root.handlers)


def get_logger(name: str | None = None):
    """Возвращает structlog-логгер (после setup_logging пишет JSON)."""
    return structlog.get_logger(name)


__all__ = [
    "bind_request_context",
    "bind_user_id",
    "clear_request_context",
    "current_request_id",
    "current_user_id",
    "get_logger",
    "is_logging_configured",
    "new_request_id",
    "normalize_request_id",
    "setup_logging",
]
