"""Тесты наблюдаемости: JSON-логи запросов, публичный /health-liveness,
служебные /metrics и полный /health (БД, Redis, Ollama) с Bearer-токеном."""

from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from prometheus_client.parser import text_string_to_metric_families

from lira_beaty.integrations import ai_commands
from lira_beaty.infrastructure import healthchecks, logging_setup, metrics
from lira_beaty.web.routes import observability
from lira_beaty.web.routes.observability import (
    create_observability_app,
    observability_middleware,
    setup_observability_routes,
    start_observability_server,
    stop_observability_server,
)
from lira_beaty.admin import create_admin_app
from lira_beaty.web.app import create_app

try:
    from tests._logging import capture_logs, json_lines
    from tests._pg import TestDatabase
    from tests._state import use_memory_state
except ImportError:  # discover -s tests
    from _logging import capture_logs, json_lines
    from _pg import TestDatabase
    from _state import use_memory_state

logger = logging_setup.get_logger("tests.observability")


def sample(name: str, **labels) -> float | None:
    """Значение образца метрики из последнего рендера /metrics."""
    output = metrics.render_latest().decode("utf-8")
    for family in text_string_to_metric_families(output):
        for item in family.samples:
            if item.name != name:
                continue
            if all(item.labels.get(key) == str(value) for key, value in labels.items()):
                return item.value
    return None


def counter_value(name: str, **labels) -> float:
    value = sample(name, **labels)
    return 0.0 if value is None else value


def make_middleware_app() -> web.Application:
    app = web.Application(middlewares=[observability_middleware])

    async def ping(request: web.Request) -> web.Response:
        logging_setup.bind_user_id(77)
        logger.info("handler_work")
        return web.json_response({"ok": True})

    async def whoami(request: web.Request) -> web.Response:
        logger.info("whoami_work")
        return web.json_response({"ok": True})

    async def boom(request: web.Request) -> web.Response:
        raise RuntimeError("boom")

    app.router.add_get("/ping", ping)
    app.router.add_get("/whoami", whoami)
    app.router.add_get("/boom", boom)
    return app


def make_public_app() -> web.Application:
    """Публичное приложение: только лёгкий /health."""
    app = web.Application()
    setup_observability_routes(app)
    return app


def make_observability_app(token: str | None = None) -> web.Application:
    """Служебное приложение: /metrics и полный /health."""
    return create_observability_app(token=token)


def make_service_checks():
    return {
        "database": {"ok": True, "status": "ok", "detail": "ok", "latency_ms": 1.0},
        "redis": {"ok": True, "status": "ok", "detail": "ok", "latency_ms": 1.0},
        "ollama": {"ok": True, "status": "ok", "detail": "ok", "latency_ms": 1.0},
    }


async def fetch(app, path, headers=None):
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        response = await client.get(path, headers=headers)
        body = await response.text()
        return response.status, response.headers, body
    finally:
        await client.close()


async def fetch_many(app, items):
    """Выполняет несколько GET-запросов одним TestClient в одном event loop."""
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        results = []
        for path, headers in items:
            response = await client.get(path, headers=headers)
            body = await response.text()
            results.append((response.status, response.headers, body))
        return results
    finally:
        await client.close()


class HttpObservabilityMiddlewareTests(unittest.TestCase):
    def test_request_id_user_id_access_log_and_metrics(self):
        app = make_middleware_app()

        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                before_total = counter_value(
                    "lira_http_requests_total",
                    method="GET",
                    route="/ping",
                    status="200",
                )
                before_count = counter_value(
                    "lira_http_request_duration_seconds_count",
                    method="GET",
                    route="/ping",
                )
                response = await client.get(
                    "/ping", headers={"X-Request-ID": "client-req-1"}
                )
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["X-Request-ID"], "client-req-1")
                await response.json()
                after_total = counter_value(
                    "lira_http_requests_total",
                    method="GET",
                    route="/ping",
                    status="200",
                )
                after_count = counter_value(
                    "lira_http_request_duration_seconds_count",
                    method="GET",
                    route="/ping",
                )
            finally:
                await client.close()
            self.assertEqual(after_total - before_total, 1.0)
            self.assertEqual(after_count - before_count, 1.0)
            self.assertEqual(
                sample("lira_http_requests_in_progress", method="GET"), 0.0
            )

        with capture_logs() as buf:
            asyncio.run(flow())

        records = json_lines(buf)
        access = [
            item
            for item in records
            if item.get("event") == "http_request" and item.get("route") == "/ping"
        ]
        self.assertEqual(len(access), 1)
        record = access[0]
        self.assertEqual(record["request_id"], "client-req-1")
        self.assertEqual(record["user_id"], 77)
        self.assertEqual(record["method"], "GET")
        self.assertEqual(record["status"], 200)
        self.assertEqual(record["level"], "info")
        self.assertIn("duration_ms", record)
        self.assertIn("timestamp", record)

        inner = [item for item in records if item.get("event") == "handler_work"]
        self.assertEqual(len(inner), 1)
        self.assertEqual(inner[0]["request_id"], "client-req-1")
        self.assertEqual(inner[0]["user_id"], 77)

    def test_generated_and_invalid_request_id(self):
        app = make_middleware_app()

        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                generated = await client.get("/ping")
                self.assertEqual(generated.status, 200)
                first = generated.headers["X-Request-ID"]
                self.assertRegex(first, r"^req-[0-9a-f]{16}$")
                await generated.json()

                replaced = await client.get(
                    "/ping", headers={"X-Request-ID": "bad id with spaces"}
                )
                self.assertEqual(replaced.status, 200)
                second = replaced.headers["X-Request-ID"]
                self.assertRegex(second, r"^req-[0-9a-f]{16}$")
                self.assertNotEqual(first, second)
                await replaced.json()
            finally:
                await client.close()

        with capture_logs() as buf:
            asyncio.run(flow())
        access = [
            item for item in json_lines(buf) if item.get("event") == "http_request"
        ]
        self.assertEqual(len(access), 2)
        self.assertRegex(access[0]["request_id"], r"^req-[0-9a-f]{16}$")
        self.assertRegex(access[1]["request_id"], r"^req-[0-9a-f]{16}$")

    def test_http_error_response_keeps_request_id_and_is_logged_as_warning(self):
        app = make_middleware_app()

        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                response = await client.get(
                    "/no-such-route", headers={"X-Request-ID": "req-missing"}
                )
                self.assertEqual(response.status, 404)
                self.assertEqual(response.headers["X-Request-ID"], "req-missing")
                await response.text()
            finally:
                await client.close()

        with capture_logs() as buf:
            asyncio.run(flow())
        access = [
            item
            for item in json_lines(buf)
            if item.get("event") == "http_request"
            and item.get("route") == "unmatched"
        ]
        self.assertEqual(len(access), 1)
        self.assertEqual(access[0]["status"], 404)
        self.assertEqual(access[0]["level"], "warning")
        self.assertEqual(access[0]["request_id"], "req-missing")

    def test_unhandled_error_is_logged_and_counted_as_500(self):
        app = make_middleware_app()

        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                before = counter_value(
                    "lira_http_requests_total",
                    method="GET",
                    route="/boom",
                    status="500",
                )
                response = await client.get("/boom")
                self.assertEqual(response.status, 500)
                self.assertIn("X-Request-ID", response.headers)
                request_id = response.headers["X-Request-ID"]
                self.assertRegex(request_id, r"^req-[0-9a-f]{16}$")
                await response.text()
                after = counter_value(
                    "lira_http_requests_total",
                    method="GET",
                    route="/boom",
                    status="500",
                )
            finally:
                await client.close()
            self.assertEqual(after - before, 1.0)
            self.assertEqual(
                sample("lira_http_requests_in_progress", method="GET"), 0.0
            )

        with capture_logs() as buf:
            asyncio.run(flow())
        records = json_lines(buf)
        failed = [
            item for item in records if item.get("event") == "http_request_failed"
        ]
        self.assertEqual(len(failed), 1)
        self.assertIn("RuntimeError: boom", failed[0]["exception"])
        self.assertIn("request_id", failed[0])
        access = [
            item
            for item in records
            if item.get("event") == "http_request" and item.get("route") == "/boom"
        ]
        self.assertEqual(len(access), 1)
        self.assertEqual(access[0]["status"], 500)
        self.assertEqual(access[0]["level"], "error")

    def test_verified_init_data_binds_user_id_for_get_requests(self):
        app = make_middleware_app()

        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                with patch.object(
                    observability, "verify_init_data", return_value={"id": 555}
                ):
                    response = await client.get("/whoami?initData=verified")
                    self.assertEqual(response.status, 200)
                    await response.json()
            finally:
                await client.close()

        with capture_logs() as buf:
            asyncio.run(flow())
        records = json_lines(buf)
        inner = [item for item in records if item.get("event") == "whoami_work"]
        self.assertEqual(len(inner), 1)
        self.assertEqual(inner[0]["user_id"], 555)
        access = [
            item for item in records if item.get("event") == "http_request"
        ]
        self.assertEqual(access[0]["user_id"], 555)

    def test_invalid_init_data_does_not_bind_user(self):
        app = make_middleware_app()

        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                with patch.object(
                    observability, "verify_init_data", return_value=None
                ):
                    response = await client.get("/whoami?initData=broken")
                    self.assertEqual(response.status, 200)
                    await response.json()
            finally:
                await client.close()

        with capture_logs() as buf:
            asyncio.run(flow())
        inner = [
            item
            for item in json_lines(buf)
            if item.get("event") == "whoami_work"
        ]
        self.assertEqual(len(inner), 1)
        self.assertNotIn("user_id", inner[0])


class PublicAppTests(unittest.TestCase):
    def _assert_liveness_only(self, app):
        db_check = AsyncMock(side_effect=AssertionError("check_database called"))
        redis_check = AsyncMock(side_effect=AssertionError("check_redis called"))
        ollama_check = AsyncMock(side_effect=AssertionError("check_ollama called"))
        refresh = AsyncMock(side_effect=AssertionError("refresh called"))
        with (
            patch.object(healthchecks, "check_database", db_check),
            patch.object(healthchecks, "check_redis", redis_check),
            patch.object(healthchecks, "check_ollama", ollama_check),
            patch.object(observability, "refresh_dependency_metrics", refresh),
        ):
            health, metrics = asyncio.run(
                fetch_many(app, [("/health", None), ("/metrics", None)])
            )
        status, headers, body = health
        metrics_status = metrics[0]
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok"})
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(metrics_status, 404)
        for mock in (db_check, redis_check, ollama_check, refresh):
            mock.assert_not_awaited()

    def test_public_routes_app_health_is_liveness_only_and_metrics_hidden(self):
        self._assert_liveness_only(make_public_app())

    def test_real_public_apps_hide_metrics_and_use_liveness_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            mini_app = create_app(None, Path(tmp))
            for app in (mini_app, create_admin_app()):
                paths = {
                    route.resource.canonical
                    for route in app.router.routes()
                    if route.resource is not None
                }
                self.assertIn("/health", paths)
                self.assertNotIn("/metrics", paths)
                self._assert_liveness_only(app)


class HealthEndpointTests(unittest.TestCase):
    def _get(self, app):
        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                response = await client.get("/health")
                body = await response.json()
                return response.status, body
            finally:
                await client.close()

        return asyncio.run(flow())

    def test_health_ok_reports_all_dependencies_and_metrics(self):
        app = make_observability_app()
        ok_checks = {
            "check_database": AsyncMock(
                return_value={"ok": True, "status": "ok", "detail": "db ok"}
            ),
            "check_redis": AsyncMock(
                return_value={"ok": True, "status": "ok", "detail": "redis ok"}
            ),
            "check_ollama": AsyncMock(
                return_value={"ok": True, "status": "ok", "detail": "ollama ok"}
            ),
        }
        with (
            patch.object(healthchecks, "check_database", ok_checks["check_database"]),
            patch.object(healthchecks, "check_redis", ok_checks["check_redis"]),
            patch.object(healthchecks, "check_ollama", ok_checks["check_ollama"]),
        ):
            status, body = self._get(app)

        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["ok"])
        self.assertEqual(set(body["checks"]), {"database", "redis", "ollama"})
        for name in ("database", "redis", "ollama"):
            self.assertTrue(body["checks"][name]["ok"])
            self.assertEqual(body["checks"][name]["status"], "ok")
            self.assertIn("latency_ms", body["checks"][name])
            self.assertEqual(
                sample("lira_dependency_up", dependency=name), 1.0
            )
        self.assertEqual(sample("lira_health_status"), 1.0)
        self.assertRegex(body["checked_at"], r"Z$")

    def test_health_degraded_when_ollama_unavailable(self):
        app = make_observability_app()
        with (
            patch.object(
                healthchecks,
                "check_database",
                AsyncMock(
                    return_value={"ok": True, "status": "ok", "detail": "db ok"}
                ),
            ),
            patch.object(
                healthchecks,
                "check_redis",
                AsyncMock(
                    return_value={"ok": True, "status": "ok", "detail": "redis ok"}
                ),
            ),
            patch.object(
                healthchecks,
                "check_ollama",
                AsyncMock(
                    return_value={
                        "ok": False,
                        "status": "degraded",
                        "detail": "Ollama недоступна",
                    }
                ),
            ),
        ):
            status, body = self._get(app)

        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "degraded")
        self.assertTrue(body["ok"])
        self.assertFalse(body["checks"]["ollama"]["ok"])
        self.assertEqual(sample("lira_dependency_up", dependency="ollama"), 0.0)
        self.assertEqual(sample("lira_dependency_up", dependency="database"), 1.0)
        self.assertEqual(sample("lira_health_status"), 0.5)

    def test_health_unhealthy_returns_503_when_database_fails(self):
        app = make_observability_app()
        with (
            patch.object(
                healthchecks,
                "check_database",
                AsyncMock(side_effect=RuntimeError("db down")),
            ),
            patch.object(
                healthchecks,
                "check_redis",
                AsyncMock(
                    return_value={"ok": True, "status": "ok", "detail": "redis ok"}
                ),
            ),
            patch.object(
                healthchecks,
                "check_ollama",
                AsyncMock(
                    return_value={"ok": True, "status": "ok", "detail": "ollama ok"}
                ),
            ),
        ):
            status, body = self._get(app)

        self.assertEqual(status, 503)
        self.assertEqual(body["status"], "unhealthy")
        self.assertFalse(body["ok"])
        self.assertFalse(body["checks"]["database"]["ok"])
        self.assertIn("RuntimeError: db down", body["checks"]["database"]["detail"])
        self.assertEqual(sample("lira_dependency_up", dependency="database"), 0.0)
        self.assertEqual(sample("lira_health_status"), 0.0)

    def test_health_unhealthy_returns_503_when_redis_fails(self):
        app = make_observability_app()
        with (
            patch.object(
                healthchecks,
                "check_database",
                AsyncMock(
                    return_value={"ok": True, "status": "ok", "detail": "db ok"}
                ),
            ),
            patch.object(
                healthchecks,
                "check_redis",
                AsyncMock(
                    return_value={
                        "ok": False,
                        "status": "unhealthy",
                        "detail": "Redis недоступен",
                    }
                ),
            ),
            patch.object(
                healthchecks,
                "check_ollama",
                AsyncMock(
                    return_value={"ok": True, "status": "ok", "detail": "ollama ok"}
                ),
            ),
        ):
            status, body = self._get(app)

        self.assertEqual(status, 503)
        self.assertEqual(body["status"], "unhealthy")
        self.assertEqual(sample("lira_dependency_up", dependency="redis"), 0.0)

    def test_health_times_out_hanging_check(self):
        app = make_observability_app()

        async def slow_check():
            await asyncio.sleep(1)
            return {"ok": True, "status": "ok", "detail": "too late"}

        with (
            patch.object(healthchecks, "CHECK_TIMEOUT", 0.05),
            patch.object(
                healthchecks,
                "check_database",
                AsyncMock(
                    return_value={"ok": True, "status": "ok", "detail": "db ok"}
                ),
            ),
            patch.object(
                healthchecks,
                "check_redis",
                AsyncMock(
                    return_value={"ok": True, "status": "ok", "detail": "redis ok"}
                ),
            ),
            patch.object(healthchecks, "check_ollama", slow_check),
        ):
            status, body = self._get(app)

        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "degraded")
        self.assertFalse(body["checks"]["ollama"]["ok"])
        self.assertIn("таймаут", body["checks"]["ollama"]["detail"])

    def test_health_with_real_database_and_memory_state_is_degraded(self):
        use_memory_state(self)
        db = TestDatabase()
        db.start()
        self.addCleanup(db.stop)
        app = make_observability_app()
        with patch.object(
            healthchecks,
            "check_ollama",
            AsyncMock(
                return_value={"ok": True, "status": "ok", "detail": "ollama ok"}
            ),
        ):
            status, body = self._get(app)

        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "degraded")
        self.assertTrue(body["checks"]["database"]["ok"])
        self.assertEqual(body["checks"]["database"]["status"], "ok")
        self.assertIn("PostgreSQL", body["checks"]["database"]["detail"])
        self.assertTrue(body["checks"]["redis"]["ok"])
        self.assertEqual(body["checks"]["redis"]["status"], "degraded")
        self.assertTrue(body["checks"]["ollama"]["ok"])


class MetricsEndpointTests(unittest.TestCase):
    def test_metrics_endpoint_renders_prometheus_text_and_refreshes_gauges(self):
        app = make_observability_app()
        checks = {
            "database": {"ok": True, "status": "ok", "detail": "ok", "latency_ms": 1.0},
            "redis": {"ok": True, "status": "ok", "detail": "ok", "latency_ms": 1.0},
            "ollama": {"ok": True, "status": "ok", "detail": "ok", "latency_ms": 1.0},
        }
        refresh = AsyncMock(return_value=(checks, "ok"))

        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                response = await client.get("/metrics")
                body = await response.text()
                return response, body
            finally:
                await client.close()

        with patch.object(observability, "refresh_dependency_metrics", refresh):
            response, body = asyncio.run(flow())

        self.assertEqual(response.status, 200)
        self.assertTrue(
            response.headers["Content-Type"].startswith("text/plain; version=")
        )
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        refresh.assert_awaited_once()
        self.assertIn("lira_http_requests_total", body)
        self.assertIn("lira_http_request_duration_seconds", body)
        self.assertIn("lira_dependency_up", body)
        self.assertIn("lira_health_status", body)
        self.assertIn("python_info", body)

    def test_metrics_still_returns_body_when_refresh_fails(self):
        app = make_observability_app()

        async def flow():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                response = await client.get("/metrics")
                body = await response.text()
                return response, body
            finally:
                await client.close()

        with capture_logs() as buf:
            with patch.object(
                observability,
                "refresh_dependency_metrics",
                AsyncMock(side_effect=RuntimeError("refresh boom")),
            ):
                response, body = asyncio.run(flow())

        self.assertEqual(response.status, 200)
        self.assertIn("lira_http_requests_total", body)
        events = [
            item
            for item in json_lines(buf)
            if item.get("event") == "metrics_dependency_refresh_failed"
        ]
        self.assertEqual(len(events), 1)
        self.assertIn("RuntimeError: refresh boom", events[0]["exception"])

    def test_ai_parse_and_apply_record_metrics_and_logs(self):
        class FailingClient:
            def chat(self, **kwargs):
                raise RuntimeError("connection refused")

        before_parse_error = counter_value(
            "lira_ai_parse_total", result="error"
        )
        before_parse_count = counter_value("lira_ai_parse_duration_seconds_count")
        before_apply = counter_value(
            "lira_ai_apply_total", action="unknown", ok="false"
        )
        with capture_logs() as buf:
            logging_setup.bind_request_context("req-ai-1", user_id=99)
            with patch.object(
                ai_commands, "_get_ollama_client", return_value=FailingClient()
            ):
                with self.assertRaises(ai_commands.AiUnavailable):
                    ai_commands.parse_command(
                        "добавь товар", system_prompt="prompt"
                    )
            result = asyncio.run(ai_commands.apply_command({"action": "unknown"}))

        self.assertFalse(result["ok"])
        after_parse_error = counter_value("lira_ai_parse_total", result="error")
        after_parse_count = counter_value("lira_ai_parse_duration_seconds_count")
        after_apply = counter_value(
            "lira_ai_apply_total", action="unknown", ok="false"
        )
        self.assertEqual(after_parse_error - before_parse_error, 1.0)
        self.assertEqual(after_parse_count - before_parse_count, 1.0)
        self.assertEqual(after_apply - before_apply, 1.0)

        records = json_lines(buf)
        failed = [
            item
            for item in records
            if item.get("event") == "ai_command_parse_failed"
        ]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["request_id"], "req-ai-1")
        self.assertEqual(failed[0]["user_id"], 99)
        self.assertEqual(failed[0]["level"], "warning")
        applied = [
            item for item in records if item.get("event") == "ai_command_applied"
        ]
        self.assertEqual(len(applied), 1)
        self.assertEqual(applied[0]["action"], "unknown")
        self.assertFalse(applied[0]["ok"])
        self.assertEqual(applied[0]["request_id"], "req-ai-1")

    def test_ai_parse_success_records_metric(self):
        payload = {
            "action": "publish",
            "item_type": "product",
            "category": "электроника",
            "name": "кабель",
            "price": 450,
        }

        class OkClient:
            def chat(self, **kwargs):
                return SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(payload))
                )

        before = counter_value("lira_ai_parse_total", result="ok")
        with capture_logs() as buf:
            logging_setup.bind_request_context("req-ai-ok")
            with patch.object(
                ai_commands, "_get_ollama_client", return_value=OkClient()
            ):
                parsed = ai_commands.parse_command("кабель", system_prompt="p")
        self.assertEqual(parsed, payload)
        self.assertEqual(
            counter_value("lira_ai_parse_total", result="ok") - before, 1.0
        )
        parsed_logs = [
            item
            for item in json_lines(buf)
            if item.get("event") == "ai_command_parsed"
        ]
        self.assertEqual(len(parsed_logs), 1)
        self.assertEqual(parsed_logs[0]["action"], "publish")
        self.assertEqual(parsed_logs[0]["request_id"], "req-ai-ok")


class ObservabilityTokenTests(unittest.TestCase):
    def test_empty_token_leaves_service_app_open(self):
        app = create_observability_app(token="")
        refresh = AsyncMock(return_value=(make_service_checks(), "ok"))
        with patch.object(observability, "refresh_dependency_metrics", refresh):
            results = asyncio.run(
                fetch_many(app, [("/metrics", None), ("/health", None)])
            )
        self.assertEqual([status for status, _, _ in results], [200, 200])
        self.assertEqual(refresh.await_count, 2)

    def test_token_required_for_metrics_and_health(self):
        app = create_observability_app(token="top-secret")
        rejected_headers = [
            None,
            {"Authorization": "Bearer wrong"},
            {"Authorization": "Basic top-secret"},
            {"Authorization": "top-secret"},
            {"Authorization": "Bearer "},
            {"Authorization": "Bearer top-secre"},
        ]
        requests = []
        for path in ("/health", "/metrics"):
            requests.extend((path, headers) for headers in rejected_headers)
            requests.append((path, {"Authorization": "Bearer top-secret"}))
        refresh = AsyncMock(return_value=(make_service_checks(), "ok"))
        with patch.object(observability, "refresh_dependency_metrics", refresh):
            results = asyncio.run(fetch_many(app, requests))

        # refresh вызывается только для двух успешных (авторизованных) запросов.
        self.assertEqual(refresh.await_count, 2)
        for index, (path, headers) in enumerate(requests):
            status, response_headers, body = results[index]
            with self.subTest(path=path, headers=headers):
                if headers in rejected_headers:
                    self.assertEqual(status, 401)
                    self.assertEqual(
                        response_headers["WWW-Authenticate"], "Bearer"
                    )
                    continue
                self.assertEqual(status, 200)
                if path == "/metrics":
                    self.assertIn("lira_http_requests_total", body)
                else:
                    payload = json.loads(body)
                    self.assertEqual(payload["status"], "ok")
                    self.assertEqual(
                        set(payload["checks"]),
                        {"database", "redis", "ollama"},
                    )

    def test_bearer_scheme_is_case_insensitive_and_extra_spaces_allowed(self):
        app = create_observability_app(token="top-secret")
        refresh = AsyncMock(return_value=(make_service_checks(), "ok"))
        headers = [
            {"Authorization": "bearer top-secret"},
            {"Authorization": "Bearer   top-secret  "},
        ]
        with patch.object(observability, "refresh_dependency_metrics", refresh):
            results = asyncio.run(
                fetch_many(app, [("/metrics", item) for item in headers])
            )
        for item, (status, _, _) in zip(headers, results):
            with self.subTest(headers=item):
                self.assertEqual(status, 200)

    def test_token_default_is_taken_from_config(self):
        refresh = AsyncMock(return_value=(make_service_checks(), "ok"))
        with (
            patch.object(observability, "OBSERVABILITY_TOKEN", "env-token"),
            patch.object(observability, "refresh_dependency_metrics", refresh),
        ):
            app = create_observability_app()
            results = asyncio.run(
                fetch_many(
                    app,
                    [
                        ("/metrics", None),
                        (
                            "/metrics",
                            {"Authorization": "Bearer env-token"},
                        ),
                    ],
                )
            )
        self.assertEqual([status for status, _, _ in results], [401, 200])
        self.assertEqual(refresh.await_count, 1)

    def test_auth_failure_is_logged_with_request_id_and_counted(self):
        app = create_observability_app(token="top-secret")
        refresh = AsyncMock(return_value=(make_service_checks(), "ok"))
        with (
            capture_logs() as buf,
            patch.object(observability, "refresh_dependency_metrics", refresh),
        ):
            status, headers, _ = asyncio.run(
                fetch(app, "/metrics", headers={"X-Request-ID": "req-auth"})
            )
        self.assertEqual(status, 401)
        self.assertEqual(headers["X-Request-ID"], "req-auth")
        refresh.assert_not_awaited()

        records = json_lines(buf)
        failed = [
            item
            for item in records
            if item.get("event") == "observability_auth_failed"
        ]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["request_id"], "req-auth")
        self.assertEqual(failed[0]["level"], "warning")
        access = [item for item in records if item.get("event") == "http_request"]
        self.assertEqual(len(access), 1)
        self.assertEqual(access[0]["route"], "/metrics")
        self.assertEqual(access[0]["status"], 401)
        self.assertEqual(access[0]["request_id"], "req-auth")


class ObservabilityServerTests(unittest.TestCase):
    def test_port_zero_disables_service_server(self):
        async def flow():
            self.assertIsNone(await start_observability_server("127.0.0.1", 0))
            await stop_observability_server(None)

        with capture_logs() as buf:
            asyncio.run(flow())
        events = [item.get("event") for item in json_lines(buf)]
        self.assertNotIn("observability_server_started", events)

    def test_starts_on_loopback_with_token_and_stops(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        refresh = AsyncMock(return_value=(make_service_checks(), "ok"))

        async def flow():
            with patch.object(
                observability, "refresh_dependency_metrics", refresh
            ):
                runner = await start_observability_server(
                    "127.0.0.1", port, token="tok"
                )
                self.assertIsNotNone(runner)
                try:
                    async with aiohttp.ClientSession() as session:
                        url = f"http://127.0.0.1:{port}/metrics"
                        async with session.get(url) as response:
                            self.assertEqual(response.status, 401)
                            await response.text()
                        auth = {"Authorization": "Bearer tok"}
                        async with session.get(url, headers=auth) as response:
                            self.assertEqual(response.status, 200)
                            body = await response.text()
                        self.assertIn("lira_http_requests_total", body)

                        health_url = f"http://127.0.0.1:{port}/health"
                        async with session.get(
                            health_url, headers=auth
                        ) as response:
                            self.assertEqual(response.status, 200)
                            payload = await response.json()
                        self.assertEqual(payload["status"], "ok")
                        self.assertEqual(
                            set(payload["checks"]),
                            {"database", "redis", "ollama"},
                        )
                finally:
                    await stop_observability_server(runner)

                async with aiohttp.ClientSession() as session:
                    with self.assertRaises(aiohttp.ClientError):
                        async with session.get(
                            f"http://127.0.0.1:{port}/health"
                        ) as response:
                            await response.text()

        with capture_logs() as buf:
            asyncio.run(flow())
        records = json_lines(buf)
        events = [item.get("event") for item in records]
        self.assertIn("observability_server_started", events)
        self.assertIn("observability_server_stopped", events)
        started = next(
            item
            for item in records
            if item.get("event") == "observability_server_started"
        )
        self.assertEqual(started["host"], "127.0.0.1")
        self.assertEqual(started["port"], port)
        self.assertTrue(started["auth"])


if __name__ == "__main__":
    unittest.main()
