"""Точка входа: HTTP API и Telegram-бот в одном процессе."""

import asyncio
import json
import logging
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.types import MenuButtonWebApp, WebAppInfo

from api import create_app
from config import API_BASE_URL, PORT, TOKEN, WEBAPP_URL
from database import init_db
from handlers import setup_routers


def write_client_config(static_dir: Path) -> None:
    """Передаёт браузерной странице адрес API из .env через config.js."""
    config = {"API_BASE": API_BASE_URL}
    (static_dir / "config.js").write_text(
        "window.APP_CONFIG = " + json.dumps(config, ensure_ascii=False) + ";",
        encoding="utf-8",
    )


async def main() -> None:
    init_db()
    bot = Bot(TOKEN)
    dp = Dispatcher()
    setup_routers(dp)

    static_dir = Path(__file__).parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    write_client_config(static_dir)

    app = create_app(bot, static_dir)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    await bot.set_chat_menu_button(
        menu_button=MenuButtonWebApp(text="Записаться", web_app=WebAppInfo(url=WEBAPP_URL))
    )
    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()


def run() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())


if __name__ == "__main__":
    run()
