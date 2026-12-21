"""Тесты middleware наблюдаемости для Telegram-обновлений aiogram."""

from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timezone

from aiogram.types import Chat, Message, Update, User

from lira_beaty.bot.middlewares import ObservabilityMiddleware
from lira_beaty.infrastructure import logging_setup

try:
    from tests._logging import capture_logs, json_lines
except ImportError:  # discover -s tests
    from _logging import capture_logs, json_lines

logger = logging_setup.get_logger("tests.bot")


def make_update(update_id: int = 123, user_id: int = 77) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=1,
            date=datetime.now(timezone.utc),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="Тест"),
            text="привет",
        ),
    )


class AiogramObservabilityMiddlewareTests(unittest.TestCase):
    def test_update_binds_request_id_and_user_id_and_logs_handler(self):
        middleware = ObservabilityMiddleware()
        data = {}
        seen = {}

        async def handler(event, handler_data):
            seen["request_id"] = handler_data.get("request_id")
            seen["context_request_id"] = logging_setup.current_request_id()
            seen["context_user_id"] = logging_setup.current_user_id()
            logger.info("inside_handler")
            return "handled"

        with capture_logs() as buf:
            result = asyncio.run(middleware(handler, make_update(123, 77), data))
            after_request_id = logging_setup.current_request_id()
            after_user_id = logging_setup.current_user_id()

        self.assertEqual(result, "handled")
        self.assertEqual(seen["request_id"], "tg-123")
        self.assertEqual(seen["context_request_id"], "tg-123")
        self.assertEqual(seen["context_user_id"], 77)
        self.assertIsNone(after_request_id)
        self.assertIsNone(after_user_id)
        records = json_lines(buf)
        inner = [item for item in records if item.get("event") == "inside_handler"]
        self.assertEqual(len(inner), 1)
        self.assertEqual(inner[0]["request_id"], "tg-123")
        self.assertEqual(inner[0]["user_id"], 77)

    def test_update_exception_is_logged_with_context_and_cleared(self):
        middleware = ObservabilityMiddleware()

        async def handler(event, handler_data):
            raise RuntimeError("handler boom")

        with capture_logs() as buf:
            with self.assertRaises(RuntimeError):
                asyncio.run(middleware(handler, make_update(456, 88), {}))
            self.assertIsNone(logging_setup.current_request_id())
            self.assertIsNone(logging_setup.current_user_id())

        records = json_lines(buf)
        failed = [
            item
            for item in records
            if item.get("event") == "telegram_update_failed"
        ]
        self.assertEqual(len(failed), 1)
        record = failed[0]
        self.assertEqual(record["request_id"], "tg-456")
        self.assertEqual(record["user_id"], 88)
        self.assertEqual(record["update_id"], 456)
        self.assertEqual(record["update_type"], "message")
        self.assertEqual(record["level"], "error")
        self.assertIn("RuntimeError: handler boom", record["exception"])


if __name__ == "__main__":
    unittest.main()
