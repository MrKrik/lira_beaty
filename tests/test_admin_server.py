import asyncio
import importlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from lira_beaty.admin import create_admin_app

try:
    from tests._pg import TestDatabase, run
    from tests._state import use_memory_state
except ImportError:  # discover -s tests
    from _pg import TestDatabase, run
    from _state import use_memory_state

from lira_beaty.admin import create_admin_app
from lira_beaty.infrastructure import healthchecks
from lira_beaty.web.app import create_app

admin_auth = importlib.import_module("lira_beaty.admin.auth")
admin_health = importlib.import_module("lira_beaty.admin.health")


class AdminRoutesTests(unittest.TestCase):
    def test_admin_app_does_not_expose_mini_app_api(self):
        app = create_admin_app()
        paths = {
            route.resource.canonical
            for route in app.router.routes()
            if route.resource is not None
        }
        self.assertIn("/admin", paths)
        self.assertIn("/admin/api/overview", paths)
        self.assertIn("/health", paths)
        self.assertNotIn("/metrics", paths)
        self.assertNotIn("/api/services", paths)
        self.assertNotIn("/api/products", paths)
        self.assertNotIn("/api/book", paths)

    def test_admin_public_health_is_liveness_only_and_metrics_hidden(self):
        app = create_admin_app()
        db_check = AsyncMock(side_effect=AssertionError("check_database called"))
        redis_check = AsyncMock(side_effect=AssertionError("check_redis called"))
        ollama_check = AsyncMock(side_effect=AssertionError("check_ollama called"))
        with (
            patch.object(healthchecks, "check_database", db_check),
            patch.object(healthchecks, "check_redis", redis_check),
            patch.object(healthchecks, "check_ollama", ollama_check),
            patch(
                "lira_beaty.web.routes.observability.refresh_dependency_metrics",
                AsyncMock(side_effect=AssertionError("refresh called")),
            ),
        ):

            async def flow():
                client = TestClient(TestServer(app))
                await client.start_server()
                try:
                    health = await client.get("/health")
                    health_body = await health.json()
                    metrics = await client.get("/metrics")
                    await metrics.text()
                    return health.status, health_body, metrics.status
                finally:
                    await client.close()

            status, body, metrics_status = asyncio.run(flow())

        self.assertEqual(status, 200)
        self.assertEqual(body, {"status": "ok"})
        self.assertEqual(metrics_status, 404)
        for mock in (db_check, redis_check, ollama_check):
            mock.assert_not_awaited()

    def test_admin_server_does_not_start_shared_metrics_port_by_default(self):
        import admin_server

        args = admin_server.build_parser().parse_args([])
        self.assertEqual(args.metrics_port, 0)
        self.assertIsNone(admin_server.build_parser().parse_args([]).port)


class AdminStandaloneFlowTests(unittest.TestCase):
    def setUp(self):
        use_memory_state(self)

    def test_login_and_session_on_standalone_app(self):
        app = create_admin_app()

        with (
            patch.object(admin_auth, "ADMIN_PASSWORD", "test-pass"),
            patch.object(admin_auth, "API_BASE_URL", "http://localhost:8081"),
        ):

            async def flow():
                client = TestClient(TestServer(app))
                await client.start_server()
                try:
                    response = await client.get("/admin")
                    self.assertEqual(response.status, 200)
                    await response.text()

                    response = await client.get("/admin/api/session")
                    self.assertEqual(response.status, 401)

                    response = await client.post(
                        "/admin/api/login", json={"password": "test-pass"}
                    )
                    self.assertEqual(response.status, 200)

                    response = await client.get("/admin/api/session")
                    self.assertEqual(response.status, 200)

                    response = await client.get("/api/services")
                    self.assertEqual(response.status, 404)
                finally:
                    await client.close()

            asyncio.run(flow())

    def test_login_is_blocked_after_too_many_failures(self):
        app = create_admin_app()

        with patch.object(admin_auth, "ADMIN_PASSWORD", "test-pass"):

            async def flow():
                client = TestClient(TestServer(app))
                await client.start_server()
                try:
                    for _ in range(admin_auth.MAX_FAILS):
                        response = await client.post(
                            "/admin/api/login", json={"password": "wrong"}
                        )
                        self.assertEqual(response.status, 401)

                    response = await client.post(
                        "/admin/api/login", json={"password": "wrong"}
                    )
                    self.assertEqual(response.status, 429)

                    # Даже верный пароль не обходит блокировку по IP.
                    response = await client.post(
                        "/admin/api/login", json={"password": "test-pass"}
                    )
                    self.assertEqual(response.status, 429)
                finally:
                    await client.close()

            asyncio.run(flow())

    def test_successful_login_clears_failures(self):
        app = create_admin_app()

        with patch.object(admin_auth, "ADMIN_PASSWORD", "test-pass"):

            async def flow():
                client = TestClient(TestServer(app))
                await client.start_server()
                try:
                    for _ in range(admin_auth.MAX_FAILS - 1):
                        response = await client.post(
                            "/admin/api/login", json={"password": "wrong"}
                        )
                        self.assertEqual(response.status, 401)

                    response = await client.post(
                        "/admin/api/login", json={"password": "test-pass"}
                    )
                    self.assertEqual(response.status, 200)

                    # Счётчик неудач сброшен, блокировки больше нет.
                    response = await client.post(
                        "/admin/api/login", json={"password": "wrong"}
                    )
                    self.assertEqual(response.status, 401)
                finally:
                    await client.close()

            asyncio.run(flow())


class AdminWithoutBotTests(unittest.TestCase):
    def setUp(self):
        use_memory_state(self)

    def test_invoice_check_returns_503_without_bot(self):
        request = SimpleNamespace(app={"bot": None})
        response = run(admin_health.invoice_check(request))
        self.assertEqual(response.status, 503)
        payload = json.loads(response.text)
        self.assertFalse(payload["ok"])
        self.assertIn("BOT_TOKEN", payload["error"])

    def test_health_reports_missing_bot(self):
        db = TestDatabase()
        db.start()
        self.addCleanup(db.stop)
        db.seed(
            "insert into services(id, name, duration, price, category, active) "
            "values (1, 'Тест', 60, 1000, 'другое', 1)"
        )
        with (
            patch.object(
                admin_health,
                "check_ollama",
                return_value={"ok": True, "detail": "ok"},
            ),
            patch.object(
                admin_health,
                "free_slots",
                AsyncMock(return_value=["10:00"]),
            ),
        ):
            report = run(admin_health.collect_health(None))

        checks = {check["id"]: check for check in report["checks"]}
        self.assertFalse(checks["telegram"]["ok"])
        self.assertFalse(checks["updates"]["ok"])
        self.assertTrue(checks["database"]["ok"])
        self.assertTrue(checks["catalog"]["ok"])
        self.assertFalse(report["ok"])
        self.assertEqual(
            report["server"]["db_path"],
            admin_health.DATABASE_LABEL,
        )


if __name__ == "__main__":
    unittest.main()
