"""Фильтры доступа для Telegram-хендлеров."""

from aiogram.types import Message

from ...infrastructure.config import ADMINS


def admin_only(m: Message) -> bool:
    return bool(m.from_user) and m.from_user.id in ADMINS
