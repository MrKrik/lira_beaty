import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from lira_beaty import main
from aiogram.types import BotCommandScopeChat, BotCommandScopeDefault


class SetupCommandsTests(unittest.TestCase):
    def test_default_and_admin_scopes(self):
        bot = AsyncMock()
        with patch.object(main, "ADMINS", {111, 222}):
            asyncio.run(main.setup_commands(bot))

        calls = bot.set_my_commands.await_args_list
        self.assertEqual(len(calls), 3)

        default_commands = [c.command for c in calls[0].args[0]]
        self.assertEqual(default_commands, ["start"])
        self.assertIsInstance(calls[0].kwargs["scope"], BotCommandScopeDefault)

        scopes = set()
        for call in calls[1:]:
            scope = call.kwargs["scope"]
            self.assertIsInstance(scope, BotCommandScopeChat)
            scopes.add(scope.chat_id)
            names = [c.command for c in call.args[0]]
            self.assertIn("admin", names)
            self.assertIn("start", names)
        self.assertEqual(scopes, {111, 222})

    def test_failed_admin_chat_does_not_break_others(self):
        bot = AsyncMock()
        calls = {"n": 0}

        async def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("chat not found")

        bot.set_my_commands = AsyncMock(side_effect=flaky)
        with patch.object(main, "ADMINS", {111, 222}):
            asyncio.run(main.setup_commands(bot))
        self.assertEqual(bot.set_my_commands.await_count, 3)


if __name__ == "__main__":
    unittest.main()
