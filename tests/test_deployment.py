"""Проверки конфигурации развёртывания: Docker Compose, Dockerfile, CI."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class DeploymentConfigTests(unittest.TestCase):
    def test_compose_describes_full_stack_with_pinned_images(self):
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        for service in (
            "api:",
            "bot:",
            "admin:",
            "postgres:",
            "redis:",
            "ollama:",
            "ollama-warmup:",
            "minio:",
        ):
            self.assertIn(f"  {service}", text)
        self.assertIn('command: ["api_server.py"]', text)
        self.assertIn('command: ["bot_only.py"]', text)
        self.assertIn('command: ["admin_server.py", "--port", "8081"]', text)
        images = re.findall(r"^\s+image:\s+(\S+)\s*$", text, re.M)
        self.assertTrue(images)
        for image in images:
            if image.startswith("lira-beauty-app:"):
                continue
            self.assertNotIn(":latest", image)
            self.assertRegex(image, r":[^/\s]+$")

    def test_app_waits_for_model_warmup(self):
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("ollama-warmup:", text)
        self.assertIn("service_completed_successfully", text)
        self.assertIn('ollama pull "$$OLLAMA_MODEL"', text)
        self.assertIn('ollama run "$$OLLAMA_MODEL"', text)
        self.assertIn("OLLAMA_KEEP_ALIVE", text)

    def test_dockerfile_runs_as_non_root_with_read_only_code(self):
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("ARG PYTHON_IMAGE=python:3.13.2-slim-bookworm", text)
        self.assertIn("USER lira", text)
        self.assertIn("useradd --system --uid 10001", text)
        self.assertIn("chmod -R a-w /app", text)
        self.assertIn("chown lira:lira /app/lira_beaty/web/static/config.js", text)
        self.assertLess(
            text.index("chmod -R a-w /app"),
            text.index("chown lira:lira /app/lira_beaty/web/static/config.js"),
        )

    def test_ci_workflow_runs_lint_tests_and_docker_build(self):
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("push:", workflow)
        self.assertIn("pull_request:", workflow)
        for job in ("lint:", "tests:", "docker:"):
            self.assertIn(f"  {job}", workflow)
        self.assertIn("ruff check .", workflow)
        self.assertIn("python -m unittest discover -s tests", workflow)
        self.assertIn("docker/build-push-action", workflow)
        self.assertIn("docker compose config", workflow)


if __name__ == "__main__":
    unittest.main()
