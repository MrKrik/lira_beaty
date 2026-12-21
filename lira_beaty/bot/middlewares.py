"""Middleware наблюдаемости для Telegram-обновлений aiogram.

Для каждого обновления создаёт request_id (``tg-<update_id>``), привязывает
user_id автора и пишет структурированный лог обработки с длительностью.
"""

from __future__ import annotations

import time

from aiogram import BaseMiddleware
from aiogram.types import Update

from ..infrastructure.logging_setup import (
    bind_request_context,
    clear_request_context,
    get_logger,
)

logger = get_logger(__name__)

_EVENT_FIELDS = (
    "message",
    "edited_message",
    "callback_query",
    "inline_query",
    "pre_checkout_query",
    "shipping_query",
    "my_chat_member",
    "chat_member",
)


def _update_details(event):
    """Возвращает (update_id, тип обновления, user_id) для Update или события."""
    update = event if isinstance(event, Update) else None
    if update is not None:
        try:
            update_type = update.event_type
        except Exception:
            update_type = "unknown"
        inner = None
        for field in _EVENT_FIELDS:
            inner = getattr(update, field, None)
            if inner is not None:
                break
        update_id = update.update_id
    else:
        inner = event
        update_type = type(event).__name__
        update_id = None
    from_user = getattr(inner, "from_user", None)
    return update_id, update_type, getattr(from_user, "id", None)


class ObservabilityMiddleware(BaseMiddleware):
    """Внешний middleware диспетчера: request_id и user_id для логов."""

    async def __call__(self, handler, event, data):
        update_id, update_type, user_id = _update_details(event)
        request_id = bind_request_context(
            f"tg-{update_id}" if update_id is not None else None,
            user_id=user_id,
        )
        data["request_id"] = request_id
        started = time.perf_counter()
        ok = False
        try:
            result = await handler(event, data)
            ok = True
            return result
        except Exception as exc:
            logger.exception(
                "telegram_update_failed",
                update_id=update_id,
                update_type=update_type,
                error=str(exc),
            )
            raise
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            if ok:
                logger.info(
                    "telegram_update_handled",
                    update_id=update_id,
                    update_type=update_type,
                    duration_ms=duration_ms,
                )
            clear_request_context()


__all__ = ["ObservabilityMiddleware"]
