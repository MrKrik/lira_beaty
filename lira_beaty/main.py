"""Точка входа: HTTP API и Telegram-бот в одном процессе."""

import asyncio
import json
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    MenuButtonWebApp,
    WebAppInfo,
)

from .web.app import create_app
from .web.routes.observability import (
    start_observability_server,
    stop_observability_server,
)
from .integrations.ai_commands import close_ollama
from .infrastructure.config import (
    ADMINS,
    API_BASE_URL,
    METRICS_HOST,
    METRICS_PORT,
    PORT,
    TOKEN,
    WEBAPP_URL,
)
from .infrastructure.database import close_db, init_db
from .infrastructure.logging_setup import get_logger, setup_logging
from .infrastructure.state import close_state
from .bot.handlers import setup_routers

logger = get_logger(__name__)

DEFAULT_COMMANDS = [
    BotCommand(command="start", description="Записаться онлайн"),
]

# Видны только админам из ADMIN_IDS (в личном чате с ботом).
ADMIN_COMMANDS = [
    BotCommand(command="admin", description="Ссылка на админ-панель"),
    BotCommand(command="bookings", description="Активные записи"),
    BotCommand(command="health", description="Проверка сервисов"),
    BotCommand(command="addservice", description="Добавить услугу"),
    BotCommand(command="addpromo", description="Создать промокод"),
    BotCommand(command="delpromo", description="Отключить промокод"),
    BotCommand(command="promos", description="Список промокодов"),
]


async def setup_commands(bot: Bot) -> None:
    """Публикует команды в синем меню Telegram для всех и отдельно для админов."""
    await bot.set_my_commands(DEFAULT_COMMANDS, scope=BotCommandScopeDefault())
    for admin_id in ADMINS:
        try:
            await bot.set_my_commands(
                DEFAULT_COMMANDS + ADMIN_COMMANDS,
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception as exc:
            # Админ ещё ни разу не открывал чат с ботом — команды появятся
            # после следующего запуска, когда чат уже существует.
            logger.warning(
                "admin_commands_failed", admin_id=admin_id, error=str(exc)
            )


def write_client_config(static_dir: Path) -> None:
    """Передаёт браузерной странице адрес API из .env через config.js."""
    config = {"API_BASE": API_BASE_URL}
    (static_dir / "config.js").write_text(
        "window.APP_CONFIG = " + json.dumps(config, ensure_ascii=False) + ";",
        encoding="utf-8",
    )


async def main() -> None:
    await init_db()
    bot = Bot(TOKEN)
    dp = Dispatcher()
    setup_routers(dp)

    static_dir = Path(__file__).parent / "web" / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    write_client_config(static_dir)

    app = create_app(bot, static_dir)
    runner = web.AppRunner(app)
    await runner.setup()
    observability_runner = None
    try:
        await web.TCPSite(runner, "0.0.0.0", PORT).start()
        # Служебный сервер /metrics и детального /health — только на внутреннем
        # интерфейсе (METRICS_HOST:METRICS_PORT); PORT остаётся публичным.
        observability_runner = await start_observability_server(
            METRICS_HOST, METRICS_PORT
        )
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Записаться", web_app=WebAppInfo(url=WEBAPP_URL)
                )
            )
        except Exception as exc:
            logger.warning("menu_button_failed", error=str(exc))
        try:
            await setup_commands(bot)
        except Exception as exc:
            logger.warning("commands_setup_failed", error=str(exc))
        logger.info("app_started", port=PORT, webapp_url=WEBAPP_URL)
        await dp.start_polling(bot)
    finally:
        await stop_observability_server(observability_runner)
        await runner.cleanup()
        await bot.session.close()
        close_ollama()
        await close_state()
        await close_db()


def run() -> None:
    setup_logging()
    asyncio.run(main())


if __name__ == "__main__":
    run()
