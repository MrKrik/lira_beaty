import asyncio
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from lira_beaty.infrastructure import storage
from lira_beaty.integrations.ai_commands import (
    cancel_pending,
    create_pending,
    get_pending,
)
from lira_beaty.bot.handlers import ai as ai_handler

try:
    from tests._pg import run
    from tests._state import use_memory_state
except ImportError:  # discover -s tests
    from _pg import run
    from _state import use_memory_state

PARSED = {
    "action": "publish",
    "item_type": "service",
    "category": "ногти",
    "name": "Маникюр",
    "price": 2000,
}


def make_analysis(candidates=None, confidence=100, can_apply=True):
    return {
        "candidates": candidates or [],
        "confidence": confidence,
        "can_apply": can_apply,
    }


CANDIDATE = {
    "id": 3,
    "kind": "service",
    "name": "Маникюр + покрытие",
    "category": "ногти",
    "price": 2800,
    "active": True,
    "score": 95,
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


class FakeCallbackMessage:
    def __init__(self):
        self.edits = []

    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))


class FakeCallbackQuery:
    def __init__(self, data, user_id=1):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id)
        self.message = FakeCallbackMessage()
        self.answers = []

    async def answer(self, text, **kwargs):
        self.answers.append((text, kwargs))


class TelegramAiConfirmationTests(unittest.TestCase):
    def setUp(self):
        use_memory_state(self)

    def test_confirmation_is_sent_as_html(self):
        message = FakeMessage()
        with (
            patch.object(ai_handler, "build_system_prompt", return_value="sys"),
            patch.object(ai_handler, "parse_command", return_value=dict(PARSED)),
            patch.object(
                ai_handler,
                "analyze_command",
                return_value=make_analysis([{**CANDIDATE, "id": 1, "name": "Маникюр", "score": 100}], 100),
            ),
        ):
            asyncio.run(ai_handler.ai_text(message))

        self.assertEqual(len(message.sent), 1)
        text, kwargs = message.sent[0]
        self.assertEqual(kwargs.get("parse_mode"), "HTML")
        self.assertIn("Подтвердить изменение каталога?", text)
        self.assertIn("<b>Услуга</b>", text)
        self.assertIn("<pre>", text)
        self.assertIsNotNone(kwargs.get("reply_markup"))
        callbacks = [
            button.callback_data
            for row in kwargs["reply_markup"].inline_keyboard
            for button in row
        ]
        # 100% — кандидаты не навязываются, только подтверждение и отмена.
        self.assertIn("ai:confirm:", callbacks[0])
        self.assertTrue(all(not cb.startswith("ai:pick:") for cb in callbacks))

    def test_low_confidence_shows_candidates_with_confirm(self):
        message = FakeMessage("Убери маникбр")
        parsed = {**PARSED, "action": "delete", "price": 0}
        analysis = make_analysis([CANDIDATE], confidence=75, can_apply=True)
        with (
            patch.object(ai_handler, "build_system_prompt", return_value="sys"),
            patch.object(ai_handler, "parse_command", return_value=parsed),
            patch.object(ai_handler, "analyze_command", return_value=analysis),
        ):
            asyncio.run(ai_handler.ai_text(message))

        text, kwargs = message.sent[0]
        self.assertEqual(kwargs.get("parse_mode"), "HTML")
        self.assertIn("Совпадение с каталогом", text)
        self.assertIn("Маникюр + покрытие", text)
        keyboard = kwargs.get("reply_markup")
        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        pick = [cb for cb in callbacks if cb.startswith("ai:pick:")]
        self.assertEqual(len(pick), 1)
        self.assertIn(":s:", pick[0])
        self.assertTrue(any(cb.startswith("ai:confirm:") for cb in callbacks))
        # Очищаем pending, созданный обработчиком.
        run(cancel_pending(pick[0].split(":")[2]))

    def test_not_confident_with_candidates_offers_pick_without_confirm(self):
        message = FakeMessage("Убери маникбр")
        parsed = {**PARSED, "action": "delete", "price": 0}
        analysis = make_analysis([CANDIDATE], confidence=75, can_apply=False)
        with (
            patch.object(ai_handler, "build_system_prompt", return_value="sys"),
            patch.object(ai_handler, "parse_command", return_value=parsed),
            patch.object(ai_handler, "analyze_command", return_value=analysis),
        ):
            asyncio.run(ai_handler.ai_text(message))

        text, kwargs = message.sent[0]
        self.assertIn("выберите подходящую позицию", text)
        keyboard = kwargs.get("reply_markup")
        callbacks = [
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
        ]
        pick = [cb for cb in callbacks if cb.startswith("ai:pick:")]
        self.assertEqual(len(pick), 1)
        self.assertTrue(all(not cb.startswith("ai:confirm:") for cb in callbacks))
        self.assertTrue(any(cb.startswith("ai:cancel:") for cb in callbacks))
        run(cancel_pending(pick[0].split(":")[2]))

    def test_not_confident_without_candidates_does_not_ask_confirm(self):
        message = FakeMessage("Убери педикюр")
        parsed = {**PARSED, "action": "delete", "name": "педикюр", "price": 0}
        with (
            patch.object(ai_handler, "build_system_prompt", return_value="sys"),
            patch.object(ai_handler, "parse_command", return_value=parsed),
            patch.object(
                ai_handler,
                "analyze_command",
                return_value=make_analysis([], confidence=0, can_apply=False),
            ),
        ):
            asyncio.run(ai_handler.ai_text(message))

        text, kwargs = message.sent[0]
        self.assertIn("Похожих позиций в каталоге не найдено", text)
        self.assertNotIn("reply_markup", kwargs)

    def test_unknown_action_is_sent_as_html(self):
        message = FakeMessage("что-то непонятное")
        unknown = dict(PARSED, action="unknown")
        with (
            patch.object(ai_handler, "build_system_prompt", return_value="sys"),
            patch.object(ai_handler, "parse_command", return_value=unknown),
        ):
            asyncio.run(ai_handler.ai_text(message))

        self.assertEqual(len(message.sent), 1)
        text, kwargs = message.sent[0]
        self.assertEqual(kwargs.get("parse_mode"), "HTML")
        self.assertIn("изменения не применены", text)

    def test_pick_callback_applies_chosen_candidate(self):
        pending_id = run(
            create_pending(
                dict(PARSED, action="update", name="маникбр"),
                source="telegram",
                user_id=1,
                text="подними цену на маникбр",
            )
        )
        cq = FakeCallbackQuery(f"ai:pick:{pending_id}:s:4")
        chosen = dict(PARSED, name="Маникюр + покрытие", category="ногти")
        result = {"ok": True, "message": "Цена услуги изменена."}
        with (
            patch.object(ai_handler, "ADMINS", {1}),
            patch.object(ai_handler, "with_candidate", return_value=chosen) as pick,
            patch.object(ai_handler, "apply_command", return_value=result) as apply,
        ):
            asyncio.run(ai_handler.ai_decision(cq))

        pick.assert_called_once()
        self.assertEqual(pick.call_args.args[1:], ("service", "4"))
        apply.assert_called_once_with(chosen)
        self.assertEqual(cq.answers[-1][0], "Выбрано и применено")
        edited, kwargs = cq.message.edits[0]
        self.assertEqual(kwargs.get("parse_mode"), "HTML")
        self.assertIn("Цена услуги изменена.", edited)

    def test_confirm_callback_applies_parsed(self):
        pending_id = run(
            create_pending(
                dict(PARSED), source="telegram", user_id=1, text="добавь маникюр"
            )
        )
        cq = FakeCallbackQuery(f"ai:confirm:{pending_id}")
        with (
            patch.object(ai_handler, "ADMINS", {1}),
            patch.object(
                ai_handler,
                "apply_command",
                return_value={"ok": True, "message": "Готово"},
            ) as apply,
        ):
            asyncio.run(ai_handler.ai_decision(cq))

        apply.assert_called_once_with(PARSED)
        self.assertEqual(cq.answers[-1][0], "Готово")
        self.assertEqual(cq.message.edits[0][1].get("parse_mode"), "HTML")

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

    def test_candidate_keyboard_fits_limits(self):
        candidate = {
            **CANDIDATE,
            "name": "Очень длинное название услуги " * 4,
            "id": 123456789,
        }
        keyboard = ai_handler._keyboard("a" * 12, [candidate])
        for row in keyboard.inline_keyboard:
            for button in row:
                self.assertLessEqual(len(button.callback_data.encode()), 64)
                self.assertLessEqual(len(button.text), 60)
        pick_callback = keyboard.inline_keyboard[0][0].callback_data
        self.assertEqual(pick_callback, f"ai:pick:{'a' * 12}:s:123456789")


JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32
PHOTO_PARSED = {
    "action": "update",
    "item_type": "product",
    "category": "уход",
    "name": "Крем",
    "price": 0,
    "image_action": "set",
}
PRODUCT_CANDIDATE = {
    "id": 1,
    "kind": "product",
    "name": "Крем для рук",
    "category": "уход",
    "price": 890,
    "active": True,
    "score": 100,
}


class FakePhotoBot(FakeBot):
    def __init__(self, data=JPEG, fail_download=False, fail_get=False):
        self.data = data
        self.fail_download = fail_download
        self.fail_get = fail_get
        self.calls = []

    async def get_file(self, file_id):
        self.calls.append(("get_file", file_id))
        if self.fail_get:
            raise RuntimeError("telegram error")
        return SimpleNamespace(file_path=f"photos/{file_id}.jpg")

    async def download_file(self, path):
        self.calls.append(("download_file", path))
        if self.fail_download:
            raise RuntimeError("network error")
        return io.BytesIO(self.data)


class FakePhotoMessage(FakeMessage):
    def __init__(self, caption="Добавь фото к крему", bot=None):
        super().__init__(caption or "")
        self.caption = caption
        self.photo = [SimpleNamespace(file_id="small"), SimpleNamespace(file_id="big")]
        self.bot = bot or FakePhotoBot()


def callback_buttons(kwargs):
    keyboard = kwargs.get("reply_markup")
    return [
        button.callback_data
        for row in keyboard.inline_keyboard
        for button in row
    ]


class TelegramAiImageTests(unittest.TestCase):
    def setUp(self):
        use_memory_state(self)

    def test_photo_with_caption_uploads_temp_image_and_attaches_it(self):
        message = FakePhotoMessage()
        analysis = make_analysis([PRODUCT_CANDIDATE], confidence=100)
        with (
            patch.object(ai_handler, "build_system_prompt", return_value="sys"),
            patch.object(
                ai_handler, "parse_command", return_value=dict(PHOTO_PARSED)
            ),
            patch.object(ai_handler, "analyze_command", return_value=analysis),
            patch.object(
                ai_handler,
                "store_image_temp",
                new=AsyncMock(return_value=("pending/tmp.jpg", "image/jpeg")),
            ) as store,
        ):
            asyncio.run(ai_handler.ai_photo(message))

        store.assert_awaited_once_with(JPEG)
        self.assertEqual(
            message.bot.calls,
            [("get_file", "big"), ("download_file", "photos/big.jpg")],
        )
        self.assertEqual(len(message.sent), 1)
        text, kwargs = message.sent[0]
        self.assertEqual(kwargs.get("parse_mode"), "HTML")
        self.assertIn("Изображение приложено", text)
        self.assertIn("Добавить / заменить изображение", text)
        self.assertIn("Подтвердить изменение каталога?", text)
        callbacks = callback_buttons(kwargs)
        confirm = next(cb for cb in callbacks if cb.startswith("ai:confirm:"))
        pending_id = confirm.split(":")[2]
        item = run(get_pending(pending_id))
        self.assertEqual(item["image_key"], "pending/tmp.jpg")
        self.assertEqual(item["image_content_type"], "image/jpeg")
        self.assertEqual(item["parsed"]["image_action"], "set")
        run(cancel_pending(pending_id))

    def test_photo_without_caption_asks_for_caption(self):
        message = FakePhotoMessage(caption="   ")
        with patch.object(ai_handler, "store_image_temp", new=AsyncMock()) as store:
            asyncio.run(ai_handler.ai_photo(message))
        store.assert_not_awaited()
        self.assertIn("подписью", message.sent[0][0])
        # Фото не скачивается, если нет подписи-команды.
        self.assertEqual(message.bot.calls, [])

    def test_photo_download_failure_reports_error(self):
        message = FakePhotoMessage()
        message.bot = FakePhotoBot(fail_download=True)
        with patch.object(ai_handler, "store_image_temp", new=AsyncMock()) as store:
            asyncio.run(ai_handler.ai_photo(message))
        store.assert_not_awaited()
        self.assertIn("скачать фото", message.sent[0][0])

    def test_photo_storage_and_validation_errors_are_reported(self):
        cases = [
            (storage.ImageValidationError("не картинка"), "не картинка"),
            (storage.ImageTooLarge("слишком большой"), "слишком большой"),
            (storage.StorageUnavailable("S3 недоступно"), "недоступно"),
            (storage.StorageError("S3 ошибка"), "S3 ошибка"),
        ]
        for error, fragment in cases:
            with self.subTest(error=type(error).__name__):
                message = FakePhotoMessage()
                with patch.object(
                    ai_handler,
                    "store_image_temp",
                    new=AsyncMock(side_effect=error),
                ):
                    asyncio.run(ai_handler.ai_photo(message))
                self.assertEqual(len(message.sent), 1)
                self.assertIn(fragment, message.sent[0][0])
                self.assertEqual(message.sent[0][1].get("parse_mode"), "HTML")

    def test_photo_parse_failure_deletes_temp_object(self):
        message = FakePhotoMessage()
        delete = AsyncMock()
        with (
            patch.object(ai_handler, "build_system_prompt", return_value="sys"),
            patch.object(
                ai_handler,
                "parse_command",
                side_effect=ai_handler.AiError("Ollama недоступна"),
            ),
            patch.object(
                ai_handler,
                "store_image_temp",
                new=AsyncMock(return_value=("pending/tmp.jpg", "image/jpeg")),
            ),
            patch.object(ai_handler.storage, "delete_image_quiet", delete),
        ):
            asyncio.run(ai_handler.ai_photo(message))
        delete.assert_awaited_once_with("pending/tmp.jpg")
        self.assertIn("Ollama недоступна", message.sent[0][0])

    def test_text_command_requiring_image_without_photo_asks_for_photo(self):
        message = FakeMessage("Замени фото у крема")
        with (
            patch.object(ai_handler, "build_system_prompt", return_value="sys"),
            patch.object(
                ai_handler, "parse_command", return_value=dict(PHOTO_PARSED)
            ),
            patch.object(ai_handler, "analyze_command", return_value={}) as analyze,
        ):
            asyncio.run(ai_handler.ai_text(message))
        analyze.assert_not_called()
        self.assertIn("нужно приложить фото", message.sent[0][0])

    def test_confirm_callback_passes_image_key_and_keeps_consumed_object(self):
        pending_id = run(
            create_pending(
                dict(PHOTO_PARSED),
                source="telegram",
                user_id=1,
                text="замени фото",
                image_key="pending/tmp.jpg",
                image_content_type="image/jpeg",
            )
        )
        cq = FakeCallbackQuery(f"ai:confirm:{pending_id}")
        delete = AsyncMock()
        result = {"ok": True, "action": "update", "message": "Готово"}
        with (
            patch.object(ai_handler, "ADMINS", {1}),
            patch.object(
                ai_handler, "apply_command", new=AsyncMock(return_value=result)
            ) as apply,
            patch.object(ai_handler.storage, "delete_image_quiet", delete),
        ):
            asyncio.run(ai_handler.ai_decision(cq))
        apply.assert_awaited_once_with(
            PHOTO_PARSED,
            image_key="pending/tmp.jpg",
            image_content_type="image/jpeg",
        )
        delete.assert_not_awaited()
        edited, kwargs = cq.message.edits[0]
        self.assertIn("Изображение приложено", edited)
        self.assertEqual(kwargs.get("parse_mode"), "HTML")

    def test_confirm_callback_deletes_unused_image(self):
        pending_id = run(
            create_pending(
                dict(PHOTO_PARSED),
                source="telegram",
                user_id=1,
                text="замени фото",
                image_key="pending/tmp.jpg",
                image_content_type="image/jpeg",
            )
        )
        cq = FakeCallbackQuery(f"ai:confirm:{pending_id}")
        delete = AsyncMock()
        result = {"ok": False, "action": "update", "message": "Не вышло"}
        with (
            patch.object(ai_handler, "ADMINS", {1}),
            patch.object(
                ai_handler, "apply_command", new=AsyncMock(return_value=result)
            ),
            patch.object(ai_handler.storage, "delete_image_quiet", delete),
        ):
            asyncio.run(ai_handler.ai_decision(cq))
        delete.assert_awaited_once_with("pending/tmp.jpg")
        self.assertIn("Не вышло", cq.message.edits[0][0])

    def test_confirm_callback_exception_deletes_image(self):
        pending_id = run(
            create_pending(
                dict(PHOTO_PARSED),
                source="telegram",
                user_id=1,
                text="замени фото",
                image_key="pending/tmp.jpg",
                image_content_type="image/jpeg",
            )
        )
        cq = FakeCallbackQuery(f"ai:confirm:{pending_id}")
        delete = AsyncMock()
        with (
            patch.object(ai_handler, "ADMINS", {1}),
            patch.object(ai_handler, "logger"),
            patch.object(
                ai_handler,
                "apply_command",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
            patch.object(ai_handler.storage, "delete_image_quiet", delete),
        ):
            asyncio.run(ai_handler.ai_decision(cq))
        delete.assert_awaited_once_with("pending/tmp.jpg")
        self.assertIn("Не удалось применить", cq.message.edits[0][0])

    def test_cancel_callback_deletes_temp_image(self):
        pending_id = run(
            create_pending(
                dict(PHOTO_PARSED),
                source="telegram",
                user_id=1,
                text="замени фото",
                image_key="pending/tmp.jpg",
                image_content_type="image/jpeg",
            )
        )
        cq = FakeCallbackQuery(f"ai:cancel:{pending_id}")
        delete = AsyncMock()
        with (
            patch.object(ai_handler, "ADMINS", {1}),
            patch.object(ai_handler.storage, "delete_image_quiet", delete),
        ):
            asyncio.run(ai_handler.ai_decision(cq))
        delete.assert_awaited_once_with("pending/tmp.jpg")
        edited, _ = cq.message.edits[0]
        self.assertIn("отменено", edited.casefold())


if __name__ == "__main__":
    unittest.main()
