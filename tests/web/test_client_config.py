import json
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from lira_beaty.infrastructure import config
from lira_beaty.web import app as web_app
from lira_beaty.web.app import create_app

try:
    from tests._pg import run
except ImportError:  # discover -s tests
    from _pg import run

STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "lira_beaty" / "web" / "static"


class ClientConfigTests(unittest.TestCase):
    def test_config_js_is_served_from_env_without_cache(self):
        async def scenario():
            app = create_app(None, STATIC_DIR)
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                with patch.object(
                    web_app, "API_BASE_URL", "https://new-tunnel.example"
                ):
                    response = await client.get("/config.js")
                    return (
                        response.status,
                        response.content_type,
                        response.headers.get("Cache-Control"),
                        await response.text(),
                    )
            finally:
                await client.close()

        status, content_type, cache, body = run(scenario())
        self.assertEqual(status, 200)
        self.assertIn("javascript", content_type)
        self.assertEqual(cache, "no-store")
        self.assertIn(
            'window.APP_CONFIG = {"API_BASE": "https://new-tunnel.example"};',
            body,
        )

    def test_env_public_urls_are_allowed_for_cors(self):
        for value in (config.WEBAPP_URL, config.API_BASE_URL):
            origin = config._http_origin(value)
            if origin:
                with self.subTest(value=value):
                    self.assertIn(origin, config.CORS_ALLOWED_ORIGINS)

    def test_index_uses_active_api_base_and_same_origin_image_fallback(self):
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn("activeApiBase", html)
        self.assertIn("useNextImage", html)
        self.assertIn("data-fallback", html)
        self.assertIn("location.origin+path", html)

    def test_config_js_contains_valid_javascript(self):
        async def scenario():
            app = create_app(None, STATIC_DIR)
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                response = await client.get("/config.js")
                return response.status, await response.text()
            finally:
                await client.close()

        status, body = run(scenario())
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith("window.APP_CONFIG = "))
        payload = body[len("window.APP_CONFIG = "):].rstrip(";")
        parsed = json.loads(payload)
        self.assertEqual(parsed["API_BASE"], config.API_BASE_URL)


if __name__ == "__main__":
    unittest.main()
