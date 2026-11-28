"""Регистрация Telegram-роутеров в диспетчере."""

from aiogram import Dispatcher

from handlers import admin, ai, payments, start


def setup_routers(dp: Dispatcher) -> None:
    dp.include_router(start.router)
    dp.include_router(payments.router)
    dp.include_router(admin.router)
    dp.include_router(ai.router)
