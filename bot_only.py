"""Запуск только Telegram-бота (polling), без HTTP-сервера Mini App и админки.

Полезно, если веб-часть уже запущена отдельно (api_server.py) или на другом сервере.
Порт не занимает; Telegram-бот работает с тем же .env и базой данных.
"""

import asyncio

from aiogram import Bot, Dispatcher
from aiogram.types import MenuButtonWebApp, WebAppInfo

from lira_beaty.bot.handlers import setup_routers
from lira_beaty.integrations.ai_commands import close_ollama
from lira_beaty.infrastructure.config import TOKEN, WEBAPP_URL
from lira_beaty.infrastructure.database import close_db, init_db
from lira_beaty.infrastructure.logging_setup import get_logger, setup_logging
from lira_beaty.infrastructure.state import close_state
from lira_beaty.main import setup_commands

logger = get_logger(__name__)


async def main() -> None:
    await init_db()
    bot = Bot(TOKEN)
    dp = Dispatcher()
    setup_routers(dp)
    try:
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
        logger.info("telegram_bot_started")
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        close_ollama()
        await close_state()
        await close_db()


def run() -> None:
    setup_logging()
    asyncio.run(main())


if __name__ == "__main__":
    run()
