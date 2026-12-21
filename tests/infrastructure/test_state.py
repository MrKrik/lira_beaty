"""Тесты хранилища временного состояния (Redis и fallback в память)."""

from __future__ import annotations

import os
import unittest
import uuid
from unittest.mock import patch

from redis.exceptions import RedisError

from lira_beaty.infrastructure import state

try:
    from tests._pg import run
except ImportError:  # discover -s tests
    from _pg import run


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class MemoryStateTests(unittest.TestCase):
    def test_json_value_expires_by_ttl(self):
        clock = FakeClock()
        store = state.MemoryState(clock=clock)
        run(store.set_json("key", {"a": 1}, 5))
        self.assertEqual(run(store.get_json("key")), {"a": 1})
        clock.advance(4.9)
        self.assertEqual(run(store.get_json("key")), {"a": 1})
        clock.advance(0.1)
        self.assertIsNone(run(store.get_json("key")))

    def test_pop_returns_value_once(self):
        store = state.MemoryState()
        run(store.set_json("key", {"a": 1}, 60))
        self.assertEqual(run(store.pop_json("key")), {"a": 1})
        self.assertIsNone(run(store.pop_json("key")))
        self.assertIsNone(run(store.get_json("key")))

    def test_delete_reports_whether_key_existed(self):
        store = state.MemoryState()
        run(store.set_json("key", "value", 60))
        self.assertTrue(run(store.delete("key")))
        self.assertFalse(run(store.delete("key")))

    def test_login_failures_are_counted_within_window(self):
        clock = FakeClock()
        store = state.MemoryState(clock=clock)
        for _ in range(3):
            run(store.record_login_failure("10.0.0.1", window=10))
        self.assertEqual(run(store.login_failures("10.0.0.1", 10)), 3)
        clock.advance(10)
        self.assertEqual(run(store.login_failures("10.0.0.1", 10)), 0)

        run(store.record_login_failure("10.0.0.1", window=10))
        run(store.clear_login_failures("10.0.0.1"))
        self.assertEqual(run(store.login_failures("10.0.0.1", 10)), 0)

    def test_check_reports_memory_fallback(self):
        report = run(state.MemoryState().check())
        self.assertFalse(report["ok"])
        self.assertIn("памяти процесса", report["detail"])


class RedisLabelTests(unittest.TestCase):
    def test_label_hides_password(self):
        label = state.redis_label("redis://user:secret@example.test:6380/2")
        self.assertNotIn("secret", label)
        self.assertIn("example.test:6380", label)

    def test_empty_url_means_memory(self):
        self.assertEqual(state.redis_label(""), "память процесса")


class _FailingClient:
    def __init__(self, exc):
        self.exc = exc

    async def ping(self):
        raise self.exc

    async def set(self, *args, **kwargs):
        raise self.exc


class RedisStateErrorTests(unittest.TestCase):
    def test_check_returns_unavailable_instead_of_raising(self):
        store = state.RedisState(
            "redis://127.0.0.1:6399/0",
            client=_FailingClient(RedisError("connection refused")),
        )
        report = run(store.check())
        self.assertFalse(report["ok"])
        self.assertIn("connection refused", report["detail"])

    def test_commands_raise_state_unavailable(self):
        store = state.RedisState(
            "redis://127.0.0.1:6399/0",
            client=_FailingClient(RedisError("connection refused")),
        )
        with self.assertRaises(state.StateUnavailable):
            run(store.set_json("key", {"a": 1}, 60))


class StateFactoryTests(unittest.TestCase):
    def tearDown(self):
        state.set_state_store(None)

    def test_redis_url_selects_redis_store(self):
        state.set_state_store(None)
        with patch.object(state, "REDIS_URL", "redis://127.0.0.1:6399/0"):
            store = state.get_state_store()
        self.assertIsInstance(store, state.RedisState)
        run(state.close_state())


@unittest.skipUnless(
    os.getenv("REDIS_TEST_URL", "").strip(),
    "REDIS_TEST_URL не задан — интеграционный тест Redis пропущен",
)
class RedisStateIntegrationTests(unittest.TestCase):
    """Проверка на живом Redis: python -m unittest tests.infrastructure.test_state.

    Все операции теста и закрытие пула выполняются в одном цикле событий:
    асинхронный клиент Redis привязан к циклу, в котором создан.
    """

    def _run(self, scenario):
        url = os.environ["REDIS_TEST_URL"].strip()

        async def runner():
            store = state.RedisState(url, timeout=2)
            try:
                await scenario(store)
            finally:
                await store.close()

        run(runner())

    def test_pending_roundtrip_and_atomic_pop(self):
        key = state.pending_key("test-" + uuid.uuid4().hex)
        payload = {"parsed": {"name": "тест"}, "source": "web"}

        async def scenario(store):
            try:
                await store.set_json(key, payload, 60)
                self.assertEqual(await store.get_json(key), payload)
                self.assertEqual(await store.pop_json(key), payload)
                self.assertIsNone(await store.pop_json(key))
            finally:
                await store.delete(key)

        self._run(scenario)

    def test_login_failure_window(self):
        ip = "test-" + uuid.uuid4().hex

        async def scenario(store):
            try:
                for _ in range(3):
                    await store.record_login_failure(ip, window=60)
                self.assertEqual(await store.login_failures(ip, 60), 3)
                await store.clear_login_failures(ip)
                self.assertEqual(await store.login_failures(ip, 60), 0)
            finally:
                await store.clear_login_failures(ip)

        self._run(scenario)

    def test_health_check(self):
        async def scenario(store):
            report = await store.check()
            self.assertTrue(report["ok"], report)

        self._run(scenario)


if __name__ == "__main__":
    unittest.main()
