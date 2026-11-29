import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from handlers import ai as ai_handler

PARSED = {
    "action": "publish",
    "item_type": "service",
    "category": "ногти",
    "name": "Маникюр",
    "price": 2000,
}


class FakeBot:
    async def send_chat_action(self, *args, **kwargs):
        return None


class FakeMessage:
    def __init__(self, text="Добавь услугу маникюр за 2000"):
        self.text = text
        self.from_user = SimpleNamespace(id=1)
        self.chat = SimpleNamespace(id=1)
        self.bot = FakeBot()
        self.sent = []

    async def answer(self, text, **kwargs):
        self.sent.append((text, kwargs))


class TelegramAiConfirmationTests(unittest.TestCase):
    def test_confirmation_is_sent_as_html(self):
        message = FakeMessage()
        with patch.object(ai_handler, "parse_command", return_value=dict(PARSED)):
            asyncio.run(ai_handler.ai_text(message))

        self.assertEqual(len(message.sent), 1)
        text, kwargs = message.sent[0]
        self.assertEqual(kwargs.get("parse_mode"), "HTML")
        self.assertIn("Подтвердить изменение каталога?", text)
        self.assertIn("<b>Услуга</b>", text)
        self.assertIn("<pre>", text)
        self.assertIsNotNone(kwargs.get("reply_markup"))

    def test_unknown_action_is_sent_as_html(self):
        message = FakeMessage("что-то непонятное")
        unknown = dict(PARSED, action="unknown")
        with patch.object(ai_handler, "parse_command", return_value=unknown):
            asyncio.run(ai_handler.ai_text(message))

        self.assertEqual(len(message.sent), 1)
        text, kwargs = message.sent[0]
        self.assertEqual(kwargs.get("parse_mode"), "HTML")
        self.assertIn("изменения не применены", text)

    def test_parsed_block_escapes_html(self):
        block = ai_handler._parsed_block({"name": "<b>&\"'", "price": 1})
        self.assertTrue(block.startswith("<pre>"))
        self.assertNotIn("<b>", block)
        self.assertIn("&lt;b&gt;", block)
        self.assertIn("&amp;", block)

    def test_callback_data_fits_telegram_limit(self):
        keyboard = ai_handler._keyboard("a" * 12)
        for row in keyboard.inline_keyboard:
            for button in row:
                self.assertLessEqual(len(button.callback_data.encode()), 64)


if __name__ == "__main__":
    unittest.main()
