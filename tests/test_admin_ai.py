import asyncio
import importlib
import json
import unittest
from unittest.mock import AsyncMock, patch

from lira_beaty.infrastructure import storage
from lira_beaty.integrations.ai_commands import (
    AiError,
    cancel_pending,
    create_pending,
    get_pending,
)

try:
    from tests._pg import run
    from tests._state import use_memory_state
except ImportError:  # discover -s tests
    from _pg import run
    from _state import use_memory_state

ai_mod = importlib.import_module("lira_beaty.admin.ai")


class JsonRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def payload(response):
    return json.loads(response.text)


PARSED = {
    "action": "update",
    "item_type": "service",
    "category": "другое",
    "name": "маникбр",
    "price": 3100,
}

CANDIDATE = {
    "id": 4,
    "kind": "service",
    "name": "Маникюр + покрытие",
    "category": "ногти",
    "price": 2800,
    "active": True,
    "score": 75,
}


class AdminAiApiTests(unittest.TestCase):
    def setUp(self):
        use_memory_state(self)

    def test_parse_returns_candidates_confidence_and_can_apply(self):
        analysis = {
            "candidates": [CANDIDATE],
            "confidence": 75,
            "can_apply": True,
        }
        with (
            patch.object(ai_mod, "build_system_prompt", return_value="sys"),
            patch.object(ai_mod, "parse_command", return_value=dict(PARSED)),
            patch.object(ai_mod, "analyze_command", return_value=analysis),
        ):
            response = asyncio.run(
                ai_mod.ai_parse(JsonRequest({"text": "подними цену на маникбр"}))
            )

        self.assertEqual(response.status, 200)
        data = payload(response)
        self.assertTrue(data["can_apply"])
        self.assertEqual(data["confidence"], 75)
        self.assertEqual(data["candidates"], [CANDIDATE])
        self.assertEqual(data["parsed"]["name"], "маникбр")
        self.assertTrue(data["id"])
        run(cancel_pending(data["id"]))

    def test_parse_unknown_action_not_applyable(self):
        unknown = dict(PARSED, action="unknown")
        analysis = {"candidates": [], "confidence": 0, "can_apply": False}
        with (
            patch.object(ai_mod, "build_system_prompt", return_value="sys"),
            patch.object(ai_mod, "parse_command", return_value=unknown),
            patch.object(ai_mod, "analyze_command", return_value=analysis),
        ):
            response = asyncio.run(ai_mod.ai_parse(JsonRequest({"text": "что-то"})))

        data = payload(response)
        self.assertFalse(data["can_apply"])
        self.assertEqual(data["candidates"], [])
        run(cancel_pending(data["id"]))

    def test_confirm_with_choice_applies_candidate(self):
        pending_id = run(
            create_pending(dict(PARSED), source="web", text="маникбр")
        )
        chosen = dict(
            PARSED,
            item_type="service",
            name="Маникюр + покрытие",
            category="ногти",
        )
        result = {"ok": True, "action": "update", "message": "Цена изменена."}
        with (
            patch.object(ai_mod, "with_candidate", return_value=chosen) as pick,
            patch.object(ai_mod, "apply_command", return_value=result) as apply,
        ):
            response = asyncio.run(
                ai_mod.ai_confirm(
                    JsonRequest(
                        {"id": pending_id, "choice": {"kind": "service", "id": 4}}
                    )
                )
            )

        self.assertEqual(response.status, 200)
        self.assertEqual(payload(response), result)
        self.assertEqual(pick.call_args.args[1:], ("service", 4))
        apply.assert_called_once_with(chosen)
        self.assertIsNone(run(get_pending(pending_id)))

    def test_confirm_invalid_choice_keeps_pending(self):
        pending_id = run(
            create_pending(dict(PARSED), source="web", text="маникбр")
        )
        try:
            with patch.object(
                ai_mod, "with_candidate", side_effect=AiError("Кандидат не найден")
            ):
                response = asyncio.run(
                    ai_mod.ai_confirm(
                        JsonRequest(
                            {"id": pending_id, "choice": {"kind": "service", "id": 999}}
                        )
                    )
                )

            self.assertEqual(response.status, 400)
            self.assertIn("Кандидат не найден", payload(response)["error"])
            self.assertIsNotNone(run(get_pending(pending_id)))
        finally:
            run(cancel_pending(pending_id))

    def test_confirm_without_choice_uses_parsed(self):
        pending_id = run(
            create_pending(dict(PARSED), source="web", text="маникбр")
        )
        result = {"ok": True, "action": "update", "message": "Готово."}
        with patch.object(ai_mod, "apply_command", return_value=result) as apply:
            response = asyncio.run(
                ai_mod.ai_confirm(JsonRequest({"id": pending_id}))
            )

        self.assertEqual(response.status, 200)
        apply.assert_called_once_with(PARSED)
        self.assertIsNone(run(get_pending(pending_id)))


JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32
IMAGE_PARSED = {
    "action": "update",
    "item_type": "product",
    "category": "мебель",
    "name": "стол",
    "price": 0,
    "image_action": "set",
}


class FakePart:
    def __init__(self, name, data):
        self.name = name
        self._data = data
        self._pos = 0

    async def read_chunk(self, size=65536):
        chunk = self._data[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk


class FakeMultipart:
    def __init__(self, parts):
        self._parts = list(parts)

    async def next(self):
        return self._parts.pop(0) if self._parts else None


class MultipartRequest:
    def __init__(self, parts, content_type="multipart/form-data"):
        self.parts = parts
        self.content_type = content_type

    async def multipart(self):
        return FakeMultipart(self.parts)


class AdminAiImageTests(unittest.TestCase):
    def setUp(self):
        use_memory_state(self)

    def test_parse_multipart_with_image_stores_temp_key(self):
        analysis = {"candidates": [CANDIDATE], "confidence": 100, "can_apply": True}
        with (
            patch.object(ai_mod, "build_system_prompt", return_value="sys"),
            patch.object(ai_mod, "parse_command", return_value=dict(IMAGE_PARSED)),
            patch.object(ai_mod, "analyze_command", return_value=analysis),
            patch.object(
                ai_mod,
                "store_image_temp",
                return_value=("pending/tmp.jpg", "image/jpeg"),
            ) as store,
        ):
            response = asyncio.run(
                ai_mod.ai_parse(
                    MultipartRequest(
                        [
                            FakePart("text", "Замени фото у стола".encode()),
                            FakePart("image", JPEG),
                        ]
                    )
                )
            )

        self.assertEqual(response.status, 200)
        data = payload(response)
        self.assertEqual(data["image_action"], "set")
        self.assertTrue(data["image_attached"])
        self.assertEqual(data["action_label"], "Добавить / заменить изображение")
        self.assertEqual(data["parsed"]["image_action"], "set")
        store.assert_awaited_once_with(JPEG)
        pending = run(get_pending(data["id"]))
        self.assertEqual(pending["image_key"], "pending/tmp.jpg")
        self.assertEqual(pending["image_content_type"], "image/jpeg")
        run(cancel_pending(data["id"]))

    def test_parse_multipart_empty_file_means_no_image(self):
        analysis = {"candidates": [], "confidence": 0, "can_apply": False}
        with (
            patch.object(ai_mod, "build_system_prompt", return_value="sys"),
            patch.object(ai_mod, "parse_command", return_value=dict(PARSED)),
            patch.object(ai_mod, "analyze_command", return_value=analysis),
            patch.object(ai_mod, "store_image_temp") as store,
        ):
            response = asyncio.run(
                ai_mod.ai_parse(
                    MultipartRequest(
                        [
                            FakePart("text", "подними цену".encode()),
                            FakePart("image", b""),
                        ]
                    )
                )
            )
        self.assertEqual(response.status, 200)
        data = payload(response)
        self.assertEqual(data["image_action"], "none")
        self.assertFalse(data["image_attached"])
        store.assert_not_awaited()
        pending = run(get_pending(data["id"]))
        self.assertNotIn("image_key", pending)
        run(cancel_pending(data["id"]))

    def test_parse_multipart_validates_text(self):
        response = asyncio.run(
            ai_mod.ai_parse(MultipartRequest([FakePart("image", JPEG)]))
        )
        self.assertEqual(response.status, 400)
        self.assertIn("Введите текст", payload(response)["error"])

        long_text = ("а" * 1001).encode()
        response = asyncio.run(
            ai_mod.ai_parse(MultipartRequest([FakePart("text", long_text)]))
        )
        self.assertEqual(response.status, 400)
        self.assertIn("слишком длинная", payload(response)["error"])

        response = asyncio.run(
            ai_mod.ai_parse(
                MultipartRequest([FakePart("text", b"\xff\xfe")])
            )
        )
        self.assertEqual(response.status, 400)
        self.assertIn("UTF-8", payload(response)["error"])

    def test_parse_multipart_image_errors(self):
        cases = [
            (storage.ImageValidationError("не картинка"), 400),
            (storage.ImageTooLarge("слишком большой"), 413),
            (storage.StorageUnavailable("S3 недоступно"), 503),
            (storage.StorageError("S3 ошибка"), 502),
        ]
        for error, status in cases:
            with self.subTest(error=type(error).__name__):
                with (
                    patch.object(ai_mod, "build_system_prompt", return_value="sys"),
                    patch.object(
                        ai_mod,
                        "parse_command",
                        return_value=dict(IMAGE_PARSED),
                    ),
                    patch.object(
                        ai_mod, "analyze_command", return_value={}
                    ) as analyze,
                    patch.object(
                        ai_mod, "store_image_temp", side_effect=error
                    ),
                ):
                    response = asyncio.run(
                        ai_mod.ai_parse(
                            MultipartRequest(
                                [
                                    FakePart("text", "Замени фото".encode()),
                                    FakePart("image", JPEG),
                                ]
                            )
                        )
                    )
                self.assertEqual(response.status, status)
                self.assertIn(str(error), payload(response)["error"])
                analyze.assert_not_called()

    def test_parse_image_set_without_file_returns_400(self):
        with (
            patch.object(ai_mod, "build_system_prompt", return_value="sys"),
            patch.object(ai_mod, "parse_command", return_value=dict(IMAGE_PARSED)),
            patch.object(ai_mod, "analyze_command", return_value={}) as analyze,
            patch.object(ai_mod, "store_image_temp") as store,
        ):
            response = asyncio.run(
                ai_mod.ai_parse(
                    MultipartRequest([FakePart("text", "Замени фото".encode())])
                )
            )
        self.assertEqual(response.status, 400)
        self.assertIn("файл изображения", payload(response)["error"])
        store.assert_not_awaited()
        analyze.assert_not_called()

    def test_parse_multipart_too_large_image_returns_413(self):
        with (
            patch.object(ai_mod, "build_system_prompt", return_value="sys"),
            patch.object(ai_mod, "parse_command", return_value=dict(IMAGE_PARSED)),
            patch.object(ai_mod.storage, "max_image_bytes", return_value=8),
        ):
            response = asyncio.run(
                ai_mod.ai_parse(
                    MultipartRequest(
                        [
                            FakePart("text", "Замени фото".encode()),
                            FakePart("image", JPEG),
                        ]
                    )
                )
            )
        self.assertEqual(response.status, 413)
        self.assertIn("8 байт", payload(response)["error"])

    def test_parse_drops_temp_image_when_parse_fails(self):
        delete = AsyncMock()
        with (
            patch.object(ai_mod, "build_system_prompt", return_value="sys"),
            patch.object(ai_mod, "parse_command", side_effect=AiError("нет связи")),
            patch.object(
                ai_mod,
                "store_image_temp",
                return_value=("pending/tmp.jpg", "image/jpeg"),
            ),
            patch.object(ai_mod.storage, "delete_image_quiet", delete),
        ):
            response = asyncio.run(
                ai_mod.ai_parse(
                    MultipartRequest(
                        [
                            FakePart("text", "Замени фото".encode()),
                            FakePart("image", JPEG),
                        ]
                    )
                )
            )
        self.assertEqual(response.status, 503)
        delete.assert_awaited_once_with("pending/tmp.jpg")

    def test_confirm_passes_image_key_and_cleans_unused_key(self):
        pending_id = run(
            create_pending(
                dict(IMAGE_PARSED),
                source="web",
                text="замени фото",
                image_key="pending/tmp.jpg",
                image_content_type="image/jpeg",
            )
        )
        result = {"ok": False, "action": "update", "message": "Не вышло."}
        delete = AsyncMock()
        with (
            patch.object(ai_mod, "apply_command", return_value=result) as apply,
            patch.object(ai_mod.storage, "delete_image_quiet", delete),
        ):
            response = asyncio.run(
                ai_mod.ai_confirm(JsonRequest({"id": pending_id}))
            )
        self.assertEqual(response.status, 200)
        self.assertEqual(payload(response), result)
        apply.assert_awaited_once_with(
            IMAGE_PARSED,
            image_key="pending/tmp.jpg",
            image_content_type="image/jpeg",
        )
        delete.assert_awaited_once_with("pending/tmp.jpg")
        self.assertIsNone(run(get_pending(pending_id)))

    def test_confirm_with_consumed_image_keeps_object(self):
        pending_id = run(
            create_pending(
                dict(IMAGE_PARSED),
                source="web",
                text="замени фото",
                image_key="pending/tmp.jpg",
                image_content_type="image/jpeg",
            )
        )
        result = {"ok": True, "action": "update", "message": "Готово."}
        delete = AsyncMock()
        with (
            patch.object(ai_mod, "apply_command", return_value=result),
            patch.object(ai_mod.storage, "delete_image_quiet", delete),
        ):
            response = asyncio.run(
                ai_mod.ai_confirm(JsonRequest({"id": pending_id}))
            )
        self.assertEqual(response.status, 200)
        delete.assert_not_awaited()

    def test_confirm_failure_deletes_temp_image(self):
        pending_id = run(
            create_pending(
                dict(IMAGE_PARSED),
                source="web",
                text="замени фото",
                image_key="pending/tmp.jpg",
                image_content_type="image/jpeg",
            )
        )
        delete = AsyncMock()
        with (
            patch.object(ai_mod, "logger"),
            patch.object(
                ai_mod, "apply_command", side_effect=RuntimeError("boom")
            ),
            patch.object(ai_mod.storage, "delete_image_quiet", delete),
        ):
            response = asyncio.run(
                ai_mod.ai_confirm(JsonRequest({"id": pending_id}))
            )
        self.assertEqual(response.status, 500)
        self.assertFalse(payload(response)["ok"])
        delete.assert_awaited_once_with("pending/tmp.jpg")

    def test_cancel_deletes_temp_image(self):
        pending_id = run(
            create_pending(
                dict(IMAGE_PARSED),
                source="web",
                text="замени фото",
                image_key="pending/tmp.jpg",
                image_content_type="image/jpeg",
            )
        )
        delete = AsyncMock()
        with patch.object(ai_mod.storage, "delete_image_quiet", delete):
            response = asyncio.run(
                ai_mod.ai_cancel(JsonRequest({"id": pending_id}))
            )
        self.assertEqual(response.status, 200)
        delete.assert_awaited_once_with("pending/tmp.jpg")
        self.assertIsNone(run(get_pending(pending_id)))


if __name__ == "__main__":
    unittest.main()
