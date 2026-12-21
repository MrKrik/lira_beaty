import asyncio
import os
import queue
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

import api_server
import launcher


def wait_for(predicate, timeout=10.0, interval=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class LauncherSettingsTests(unittest.TestCase):
    def test_component_scripts_exist(self):
        for key in ("main", "api", "bot", "admin"):
            self.assertIn(key, launcher.COMPONENTS)
        for spec in launcher.COMPONENTS.values():
            self.assertTrue(
                (launcher.ROOT / spec.script).is_file(), spec.script
            )

    def test_read_settings_from_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                'PORT=9000\nADMIN_PORT=9001\n'
                'API_BASE_URL="https://example.test/"\n'
                "WEBAPP_URL='https://app.test'\n"
                "# comment\nBOT_TOKEN=x\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                settings = launcher.read_settings(root)
        self.assertEqual(settings["port"], 9000)
        self.assertEqual(settings["admin_port"], 9001)
        self.assertEqual(settings["api_base_url"], "https://example.test")
        self.assertEqual(settings["webapp_url"], "https://app.test")

    def test_admin_port_and_api_base_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("PORT=8123\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                settings = launcher.read_settings(root)
        self.assertEqual(settings["port"], 8123)
        self.assertEqual(settings["admin_port"], 8124)
        self.assertEqual(settings["metrics_host"], "127.0.0.1")
        self.assertEqual(settings["metrics_port"], 9090)
        self.assertEqual(settings["api_base_url"], "http://localhost:8123")

    def test_metrics_settings_can_be_overridden_and_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                "METRICS_HOST=0.0.0.0\nMETRICS_PORT=\n", encoding="utf-8"
            )
            with patch.dict(os.environ, {}, clear=True):
                settings = launcher.read_settings(root)
        self.assertEqual(settings["metrics_host"], "0.0.0.0")
        self.assertEqual(settings["metrics_port"], 0)

    def test_metrics_settings_are_normalized_and_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".env"
            env_path.write_text(
                "BOT_TOKEN=123:abc\n"
                "WEBAPP_URL=https://app.test\n"
                "PORT=8080\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                normalized, changed = launcher.save_settings(
                    root,
                    {
                        "METRICS_HOST": " 0.0.0.0 ",
                        "METRICS_PORT": " 9095 ",
                        "OBSERVABILITY_TOKEN": " secret-token ",
                    },
                )
                values = launcher.read_dotenv(env_path)
            self.assertEqual(normalized["METRICS_HOST"], "0.0.0.0")
            self.assertEqual(normalized["METRICS_PORT"], "9095")
            self.assertEqual(normalized["OBSERVABILITY_TOKEN"], "secret-token")
            self.assertEqual(values["METRICS_HOST"], "0.0.0.0")
            self.assertEqual(values["METRICS_PORT"], "9095")
            self.assertEqual(values["OBSERVABILITY_TOKEN"], "secret-token")
            self.assertEqual(
                set(changed),
                {"METRICS_HOST", "METRICS_PORT", "OBSERVABILITY_TOKEN"},
            )

    def test_read_settings_without_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=True):
                settings = launcher.read_settings(Path(tmp))
        self.assertEqual(settings["port"], 8080)
        self.assertEqual(settings["admin_port"], 8081)
        self.assertEqual(settings["dotenv"], {})

    def test_resolve_python_falls_back_to_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(launcher.resolve_python(Path(tmp)), sys.executable)

    def test_resolve_python_prefers_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = (
                root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            )
            sub.parent.mkdir(parents=True)
            sub.write_bytes(b"")
            self.assertEqual(launcher.resolve_python(root), str(sub))

    def test_command_uses_project_python_and_script(self):
        manager = launcher.ProcessManager(launcher.ROOT, python="C:/fake/python.exe")
        cmd = manager.command_for("api")
        self.assertEqual(cmd[0], "C:/fake/python.exe")
        self.assertIn("-u", cmd)
        self.assertTrue(cmd[-1].endswith("api_server.py"))

    def test_write_dotenv_preserves_comments_and_unknown_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_bytes(
                (
                    "# заголовок\r\n"
                    "BOT_TOKEN=old\r\n"
                    "export PORT=8080\r\n"
                    "CUSTOM_KEY=keep\r\n"
                    "SALON_NAME=Старое имя\r\n"
                ).encode("utf-8")
            )
            launcher.write_dotenv(
                path,
                {
                    "BOT_TOKEN": "new:token",
                    "PORT": "9000",
                    "SALON_NAME": "Студия Лира",
                    "ADMIN_IDS": "1,2",
                },
            )
            raw = path.read_bytes()
            self.assertIn(b"\r\n", raw)
            self.assertNotIn(b"\r\r\n", raw)
            text = raw.decode("utf-8")
            self.assertIn("# заголовок", text)
            self.assertIn("CUSTOM_KEY=keep", text)
            self.assertIn("export PORT=9000", text)
            self.assertIn('SALON_NAME="Студия Лира"', text)
            self.assertNotIn("BOT_TOKEN=old", text)
            values = launcher.read_dotenv(path)
            self.assertEqual(values["BOT_TOKEN"], "new:token")
            self.assertEqual(values["PORT"], "9000")
            self.assertEqual(values["SALON_NAME"], "Студия Лира")
            self.assertEqual(values["ADMIN_IDS"], "1,2")
            self.assertEqual(values["CUSTOM_KEY"], "keep")

    def test_save_settings_updates_env_and_normalizes_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".env"
            env_path.write_text(
                "# комментарий\n"
                "BOT_TOKEN=123:abc\n"
                "WEBAPP_URL=https://app.test\n"
                "PORT=8080\n"
                "CUSTOM=keep\n"
                "SALON_NAME=Старое имя\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                normalized, changed = launcher.save_settings(
                    root,
                    {
                        "PORT": "9000",
                        "ADMIN_PORT": "9001",
                        "SALON_NAME": "Новая студия",
                        "CURRENCY": "usd",
                        "ADMIN_IDS": " 1, 2 ",
                    },
                )
                settings = launcher.read_settings(root)
            self.assertEqual(normalized["CURRENCY"], "USD")
            self.assertEqual(normalized["ADMIN_IDS"], "1,2")
            self.assertEqual(
                set(changed),
                {"PORT", "ADMIN_PORT", "SALON_NAME", "CURRENCY", "ADMIN_IDS"},
            )
            text = env_path.read_text(encoding="utf-8")
            self.assertIn("# комментарий", text)
            self.assertIn("CUSTOM=keep", text)
            self.assertIn("BOT_TOKEN=123:abc", text)
            self.assertIn("PORT=9000", text)
            self.assertIn("ADMIN_PORT=9001", text)
            self.assertIn('SALON_NAME="Новая студия"', text)
            values = launcher.read_dotenv(env_path)
            self.assertEqual(values["SALON_NAME"], "Новая студия")
            self.assertEqual(values["CURRENCY"], "USD")
            self.assertEqual(settings["port"], 9000)
            self.assertEqual(settings["admin_port"], 9001)
            self.assertEqual(settings["api_base_url"], "http://localhost:9000")
            self.assertEqual(settings["webapp_url"], "https://app.test")

            before = env_path.read_bytes()
            with patch.dict(os.environ, {}, clear=True):
                _normalized, changed_again = launcher.save_settings(
                    root, launcher.load_settings_form(root)
                )
            self.assertEqual(changed_again, [])
            self.assertEqual(env_path.read_bytes(), before)

    def test_save_settings_creates_env_from_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env.example").write_text(
                "# пример\n"
                "BOT_TOKEN=place\n"
                "WEBAPP_URL=https://example.test\n"
                "PORT=8080\n"
                "CUSTOM=1\n",
                encoding="utf-8",
            )
            env_path = root / ".env"
            self.assertFalse(env_path.exists())
            _normalized, changed = launcher.save_settings(root, {"PORT": "9100"})
            self.assertEqual(changed, ["PORT"])
            self.assertTrue(env_path.is_file())
            text = env_path.read_text(encoding="utf-8")
            self.assertIn("# пример", text)
            self.assertIn("CUSTOM=1", text)
            self.assertIn("BOT_TOKEN=place", text)
            self.assertIn("PORT=9100", text)
            values = launcher.read_dotenv(env_path)
            self.assertEqual(values["PORT"], "9100")
            self.assertNotIn("ADMIN_PORT", values)
            with patch.dict(os.environ, {}, clear=True):
                settings = launcher.read_settings(root)
            self.assertEqual(settings["port"], 9100)
            self.assertEqual(settings["admin_port"], 9101)
            self.assertEqual(settings["api_base_url"], "http://localhost:9100")

    def test_validate_settings_rejects_bad_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".env"
            env_path.write_text(
                "BOT_TOKEN=123:abc\n"
                "WEBAPP_URL=https://app.test\n"
                "PORT=8080\n",
                encoding="utf-8",
            )
            original = env_path.read_text(encoding="utf-8")
            cases = [
                ({"PORT": "abc"}, "PORT"),
                ({"PORT": "0"}, "PORT"),
                ({"ADMIN_PORT": "8080"}, "ADMIN_PORT"),
                ({"CLOSE_HOUR": "10"}, "CLOSE_HOUR"),
                ({"WEBAPP_URL": "ftp://app.test"}, "WEBAPP_URL"),
                ({"API_BASE_URL": "localhost:8080"}, "API_BASE_URL"),
                ({"OLLAMA_TIMEOUT": "0"}, "OLLAMA_TIMEOUT"),
                ({"OLLAMA_CONNECT_TIMEOUT": "0"}, "OLLAMA_CONNECT_TIMEOUT"),
                ({"OLLAMA_POOL_SIZE": "0"}, "OLLAMA_POOL_SIZE"),
                ({"REDIS_URL": "http://localhost:6379/0"}, "REDIS_URL"),
                ({"REDIS_URL": "redis://localhost:abc/0"}, "REDIS_URL"),
                ({"REDIS_TIMEOUT": "0"}, "REDIS_TIMEOUT"),
                ({"LOG_LEVEL": "verbose"}, "LOG_LEVEL"),
                ({"LOG_FORMAT": "xml"}, "LOG_FORMAT"),
                ({"METRICS_HOST": "bad host"}, "METRICS_HOST"),
                ({"METRICS_PORT": "abc"}, "METRICS_PORT"),
                ({"METRICS_PORT": "70000"}, "METRICS_PORT"),
                ({"METRICS_PORT": "-1"}, "METRICS_PORT"),
                ({"METRICS_PORT": "8080"}, "METRICS_PORT"),
                ({"METRICS_PORT": "8081"}, "METRICS_PORT"),
                ({"ADMIN_IDS": "1,abc"}, "ADMIN_IDS"),
                ({"BOT_TOKEN": "   "}, "BOT_TOKEN"),
                ({"SALON_NAME": "x\ny"}, "SALON_NAME"),
            ]
            for updates, fragment in cases:
                with self.subTest(updates=updates):
                    with self.assertRaises(ValueError) as ctx:
                        launcher.save_settings(root, updates)
                    self.assertIn(fragment, str(ctx.exception))
            self.assertEqual(env_path.read_text(encoding="utf-8"), original)

    def test_validate_settings_rejects_bad_database_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".env"
            env_path.write_text(
                "BOT_TOKEN=123:abc\n"
                "WEBAPP_URL=https://app.test\n"
                "PORT=8080\n"
                "DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/lira_beauty\n",
                encoding="utf-8",
            )
            original = env_path.read_text(encoding="utf-8")
            cases = [
                ({"DATABASE_URL": ""}, "DATABASE_URL"),
                ({"DATABASE_URL": "sqlite:///salon.db"}, "PostgreSQL"),
                ({"DATABASE_URL": "mysql://user:pass@localhost/db"}, "PostgreSQL"),
                ({"DATABASE_URL": "postgresql+psycopg://user:pass@localhost/db"}, "PostgreSQL"),
                ({"DATABASE_URL": "postgresql+asyncpg:///lira_beauty"}, "DATABASE_URL"),
                ({"DATABASE_URL": "postgresql+asyncpg://user:pass@/lira_beauty"}, "DATABASE_URL"),
                ({"DATABASE_URL": "postgresql+asyncpg://user:pass@localhost:5432/"}, "DATABASE_URL"),
                ({"DATABASE_URL": "postgresql+asyncpg://user:pass@localhost:99999/db"}, "порт"),
                ({"DATABASE_URL": "postgresql+asyncpg://user:pass@localhost:abc/db"}, "порт"),
            ]
            for updates, fragment in cases:
                with self.subTest(updates=updates):
                    with self.assertRaises(ValueError) as ctx:
                        launcher.save_settings(root, updates)
                    self.assertIn(fragment, str(ctx.exception))
                    self.assertIn("DATABASE_URL", str(ctx.exception))
            self.assertEqual(env_path.read_text(encoding="utf-8"), original)

    def test_database_url_is_normalized_to_asyncpg(self):
        for raw in (
            "postgres://user:pass@localhost:5432/lira_beauty",
            "postgresql://user:pass@localhost:5432/lira_beauty",
            "postgresql+asyncpg://user:pass@localhost:5432/lira_beauty",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(
                    launcher.normalize_database_url(raw),
                    "postgresql+asyncpg://user:pass@localhost:5432/lira_beauty",
                )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                "BOT_TOKEN=123:abc\n"
                "WEBAPP_URL=https://app.test\n"
                "PORT=8080\n"
                "CUSTOM=keep\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                normalized, changed = launcher.save_settings(
                    root,
                    {"DATABASE_URL": "postgres://user:pass@localhost:5432/lira_beauty"},
                )
            self.assertEqual(
                normalized["DATABASE_URL"],
                "postgresql+asyncpg://user:pass@localhost:5432/lira_beauty",
            )
            self.assertEqual(changed, ["DATABASE_URL"])
            values = launcher.read_dotenv(root / ".env")
            self.assertEqual(
                values["DATABASE_URL"],
                "postgresql+asyncpg://user:pass@localhost:5432/lira_beauty",
            )
            self.assertEqual(values["CUSTOM"], "keep")

    def test_settings_form_uses_database_url_instead_of_db_path(self):
        self.assertIn("DATABASE_URL", launcher.SETTING_KEYS)
        self.assertNotIn("DB_PATH", launcher.SETTING_KEYS)
        with tempfile.TemporaryDirectory() as tmp:
            form = launcher.load_settings_form(Path(tmp))
        self.assertIn("DATABASE_URL", form)
        self.assertNotIn("DB_PATH", form)
        self.assertTrue(
            form["DATABASE_URL"].startswith("postgresql+asyncpg://"),
            form["DATABASE_URL"],
        )


class ProcessManagerTests(unittest.TestCase):
    def test_start_streams_output_and_stop(self):
        manager = launcher.ProcessManager(launcher.ROOT)
        script = "import time; print('ready-line', flush=True); time.sleep(30)"
        items = []

        def drain():
            while True:
                try:
                    items.append(manager.queue.get_nowait())
                except queue.Empty:
                    break

        try:
            with patch.object(
                manager,
                "command_for",
                return_value=[sys.executable, "-u", "-c", script],
            ):
                self.assertTrue(manager.start("bot"))

            def has_ready():
                drain()
                return any(
                    item[0] == "line" and "ready-line" in item[2]
                    for item in items
                )

            self.assertTrue(wait_for(has_ready))
            self.assertTrue(manager.is_running("bot"))
            self.assertEqual(manager.state("bot"), "running")
            self.assertTrue(any(item[0] == "event" and item[2] == "running" for item in items))
        finally:
            self.assertTrue(manager.stop("bot"))
            self.assertFalse(manager.is_running("bot"))
            self.assertEqual(manager.state("bot"), "stopped")
            manager.stop_all()
            # фоновый процесс не должен остаться после остановки
            self.assertEqual(manager.processes, {})

    def test_nonzero_exit_is_reported_as_error(self):
        manager = launcher.ProcessManager(launcher.ROOT)
        cmd = [
            sys.executable,
            "-u",
            "-c",
            "import sys; print('bye', flush=True); sys.exit(3)",
        ]
        events = []
        try:
            with patch.object(manager, "command_for", return_value=cmd):
                self.assertTrue(manager.start("api"))

            def done():
                events.extend(manager.poll())
                return bool(events)

            self.assertTrue(wait_for(done))
        finally:
            manager.stop_all()

        self.assertEqual(events[0][0], "api")
        self.assertEqual(events[0][1], "error")
        self.assertEqual(events[0][2], 3)
        self.assertEqual(manager.state("api"), "error")
        self.assertFalse(manager.is_running("api"))

    def test_start_failure_sets_error_state(self):
        manager = launcher.ProcessManager(launcher.ROOT)
        missing = str(launcher.ROOT / "no-such-python.exe")
        with patch.object(manager, "command_for", return_value=[missing, "x"]):
            self.assertFalse(manager.start("admin"))
        self.assertEqual(manager.state("admin"), "error")
        self.assertFalse(manager.is_running("admin"))
        events = []
        while True:
            try:
                events.append(manager.queue.get_nowait())
            except queue.Empty:
                break
        self.assertTrue(
            any(item[0] == "event" and item[2] == "error" for item in events)
        )


class LauncherGuiSmokeTests(unittest.TestCase):
    def test_window_builds_and_reflects_running_state(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk недоступен: {exc}")
        root.withdraw()
        app = launcher.LauncherApp(root, launcher.ROOT)

        class DummyProc:
            def poll(self):
                return None

        try:
            root.update()
            self.assertEqual(
                set(app.status_widgets), {"main", "api", "bot", "admin"}
            )
            self.assertEqual(set(app.toggle_buttons), {"api", "bot", "admin"})
            self.assertIsNotNone(app.main_toggle_button)
            self.assertIn("Сервисы не запущены", app.summary_label.cget("text"))
            self.assertIn("Запустить всё приложение", app.main_toggle_button.cget("text"))

            app.manager.processes["api"] = DummyProc()
            app.manager.states["api"] = "running"
            app._refresh_component("api")
            app._refresh_summary()
            self.assertIn("Остановить", app.toggle_buttons["api"].cget("text"))
            self.assertIn("Запущено: API", app.summary_label.cget("text"))

            app.manager.states["main"] = "running"
            app.manager.processes["main"] = DummyProc()
            app._refresh_component("main")
            app._refresh_summary()
            self.assertIn("Остановить всё приложение", app.main_toggle_button.cget("text"))
            self.assertIn("Всё приложение + API", app.summary_label.cget("text"))
        finally:
            app._closing = True
            if app._after_id is not None:
                try:
                    root.after_cancel(app._after_id)
                except Exception:
                    pass
            app.manager.processes.clear()
            root.destroy()


class SettingsDialogGuiTests(unittest.TestCase):
    def test_settings_dialog_saves_and_refreshes_ui(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk недоступен: {exc}")
        root.withdraw()
        with tempfile.TemporaryDirectory() as tmp:
            root_dir = Path(tmp)
            (root_dir / ".env").write_text(
                "BOT_TOKEN=123:abc\n"
                "WEBAPP_URL=https://app.test\n"
                "PORT=8080\n"
                "ADMIN_PORT=8081\n"
                "API_BASE_URL=http://localhost:8080\n",
                encoding="utf-8",
            )
            app = launcher.LauncherApp(root, root_dir)
            dialog = None
            dialog2 = None
            try:
                root.update()
                dialog = app.open_settings()
                self.assertIs(app.settings_dialog, dialog)
                self.assertEqual(set(dialog.vars), set(launcher.SETTING_KEYS))
                self.assertEqual(dialog.vars["PORT"].get(), "8080")
                self.assertIn(
                    "8080", app.main_address_label.cget("text")
                )

                dialog.vars["PORT"].set("9000")
                dialog.vars["ADMIN_PORT"].set("9001")
                dialog.vars["API_BASE_URL"].set("http://localhost:9000")
                dialog.vars["SALON_NAME"].set("Новая студия")
                with patch.dict(os.environ, {}, clear=True):
                    dialog.save()
                root.update()

                self.assertIsNone(app.settings_dialog)
                values = launcher.read_dotenv(root_dir / ".env")
                self.assertEqual(values["PORT"], "9000")
                self.assertEqual(values["ADMIN_PORT"], "9001")
                self.assertEqual(values["API_BASE_URL"], "http://localhost:9000")
                self.assertEqual(values["SALON_NAME"], "Новая студия")
                self.assertEqual(app.settings["port"], 9000)
                self.assertEqual(app.settings["admin_port"], 9001)
                self.assertIn("9000", app.main_address_label.cget("text"))
                self.assertIn("9000", app.meta_labels["api"].cget("text"))
                self.assertIn("9001", app.meta_labels["admin"].cget("text"))

                dialog2 = app.open_settings()
                self.assertEqual(dialog2.vars["PORT"].get(), "9000")
                self.assertEqual(dialog2.vars["ADMIN_PORT"].get(), "9001")
                dialog2.close()
                self.assertIsNone(app.settings_dialog)
            finally:
                for dlg in (dialog, dialog2):
                    if dlg is not None:
                        try:
                            if dlg.winfo_exists():
                                dlg.close()
                        except tk.TclError:
                            pass
                app._closing = True
                if app._after_id is not None:
                    try:
                        root.after_cancel(app._after_id)
                    except Exception:
                        pass
                app.manager.processes.clear()
                root.destroy()


class StandaloneApiServerTests(unittest.TestCase):
    def test_build_app_exposes_api_and_admin_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            static_dir = Path(tmp)
            app = api_server.build_app(static_dir, bot=None)
            paths = {
                route.resource.canonical
                for route in app.router.routes()
                if route.resource is not None
            }
            self.assertIn("/api/services", paths)
            self.assertIn("/api/products", paths)
            self.assertIn("/admin", paths)
            self.assertIn("/admin/api/overview", paths)
            self.assertTrue((static_dir / "config.js").is_file())

    def test_bot_only_module_imports(self):
        import bot_only

        self.assertTrue(callable(bot_only.main))
        self.assertTrue(callable(bot_only.run))


if __name__ == "__main__":
    unittest.main()
