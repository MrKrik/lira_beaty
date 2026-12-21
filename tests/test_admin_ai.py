import asyncio
import importlib
import json
import unittest
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
