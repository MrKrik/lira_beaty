"""Тесты структурированного JSON-логирования и контекста запроса."""

from __future__ import annotations

import asyncio
import logging
import unittest

from lira_beaty.infrastructure import logging_setup

try:
    from tests._logging import capture_logs, json_lines
except ImportError:  # discover -s tests
    from _logging import capture_logs, json_lines


class LoggingSetupTests(unittest.TestCase):
    def test_json_log_contains_request_user_and_level(self):
        with capture_logs(level="DEBUG") as buf:
            log = logging_setup.get_logger("test.app")
            request_id = logging_setup.bind_request_context("req-client-123")
            logging_setup.bind_user_id("42")
            log.info("request_done", status=200, duration_ms=1.5)

        self.assertEqual(request_id, "req-client-123")
        records = json_lines(buf)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["event"], "request_done")
        self.assertEqual(record["level"], "info")
        self.assertEqual(record["logger"], "test.app")
        self.assertEqual(record["request_id"], "req-client-123")
        self.assertEqual(record["user_id"], 42)
        self.assertEqual(record["status"], 200)
        self.assertEqual(record["duration_ms"], 1.5)
        self.assertIn("timestamp", record)
        self.assertTrue(record["timestamp"].endswith("Z"))

    def test_foreign_stdlib_log_is_also_json(self):
        with capture_logs() as buf:
            logging.getLogger("third.party").warning("legacy message")

        records = json_lines(buf)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["event"], "legacy message")
        self.assertEqual(record["level"], "warning")
        self.assertEqual(record["logger"], "third.party")
        self.assertIn("timestamp", record)

    def test_exception_is_rendered_inside_json(self):
        with capture_logs() as buf:
            log = logging_setup.get_logger("test.app")
            try:
                raise ValueError("boom")
            except ValueError:
                log.exception("operation_failed")

        records = json_lines(buf)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["event"], "operation_failed")
        self.assertEqual(records[0]["level"], "error")
        self.assertIn("ValueError: boom", records[0]["exception"])

    def test_unsafe_or_empty_request_id_is_replaced(self):
        for incoming in (None, "", "bad id with spaces", "x" * 65, "a\nb"):
            with self.subTest(incoming=incoming):
                with capture_logs():
                    request_id = logging_setup.bind_request_context(incoming)
                self.assertRegex(request_id, r"^req-[0-9a-f]{16}$")

    def test_context_is_copied_to_worker_thread(self):
        with capture_logs() as buf:
            log = logging_setup.get_logger("test.app")

            async def scenario():
                logging_setup.bind_request_context("req-thread", user_id=7)
                await asyncio.to_thread(log.info, "from_thread")

            asyncio.run(scenario())

        records = json_lines(buf)
        self.assertEqual(records[0]["event"], "from_thread")
        self.assertEqual(records[0]["request_id"], "req-thread")
        self.assertEqual(records[0]["user_id"], 7)

    def test_context_is_cleared_between_requests(self):
        with capture_logs() as buf:
            log = logging_setup.get_logger("test.app")
            logging_setup.bind_request_context("req-first", user_id=1)
            log.info("first")
            logging_setup.clear_request_context()
            log.info("second")

        first, second = json_lines(buf)
        self.assertEqual(first["request_id"], "req-first")
        self.assertEqual(first["user_id"], 1)
        self.assertNotIn("request_id", second)
        self.assertNotIn("user_id", second)

    def test_console_format_is_human_readable(self):
        with capture_logs(fmt="console") as buf:
            logging_setup.bind_request_context("req-console", user_id=5)
            logging_setup.get_logger("test.app").info("hello_console")

        output = buf.getvalue()
        self.assertIn("hello_console", output)
        self.assertIn("req-console", output)

    def test_context_defaults_are_empty(self):
        logging_setup.clear_request_context()
        self.assertIsNone(logging_setup.current_request_id())
        self.assertIsNone(logging_setup.current_user_id())

    def test_alembic_does_not_replace_structured_logging(self):
        """Миграции при запущенном setup_logging пишутся в тот же JSON-поток."""
        from alembic import command
        from alembic.config import Config

        from lira_beaty.infrastructure import database

        try:
            from tests._pg import TEST_DATABASE_URL
        except ImportError:  # discover -s tests
            from _pg import TEST_DATABASE_URL

        def run_migrations():
            config = Config(str(database.ALEMBIC_INI))
            config.set_main_option(
                "script_location", str(database.ROOT_DIR / "migrations")
            )
            config.set_main_option(
                "sqlalchemy.url", TEST_DATABASE_URL.replace("%", "%%")
            )
            config.attributes["database_url"] = TEST_DATABASE_URL
            command.upgrade(config, "head")

        with capture_logs(level="INFO") as buf:
            self.assertTrue(logging_setup.is_logging_configured())
            root = logging.getLogger()
            level_before = root.level
            handlers_before = list(root.handlers)
            run_migrations()
            # alembic.ini не подменил обработчик и не поднял уровень до WARNING.
            self.assertEqual(root.level, level_before)
            self.assertEqual(list(root.handlers), handlers_before)
            logging_setup.get_logger("test.after").info("after_migrations")

        self.assertFalse(logging_setup.is_logging_configured())
        records = json_lines(buf)
        events = [record["event"] for record in records]
        self.assertTrue(
            any("Context impl PostgresqlImpl" in event for event in events),
            events,
        )
        self.assertIn("after_migrations", events)


if __name__ == "__main__":
    unittest.main()
