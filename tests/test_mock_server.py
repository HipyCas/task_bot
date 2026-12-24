"""End to end: the real bot talking to telegram-mock-ai, a fake Telegram server. Skipped if it isn't installed.

The mock can't describe admins (python-telegram-bot rejects its answer) and doesn't speak MTProto, so admin
checks and the member list are replaced with unittest.mock; everything else goes through the fake server.
"""
import asyncio
import os
import re
import shutil
import subprocess
import time
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from telegram import Update

from bot import core, group
from bot.app import build_app

BINARY = os.getenv("TELEGRAM_MOCK_AI") or shutil.which("telegram-mock-ai")
pytestmark = pytest.mark.skipif(not BINARY, reason="telegram-mock-ai isn't installed (see README, Tests)")
ADMIN_API, BOT_API, TOKEN = "http://127.0.0.1:8082", "http://127.0.0.1:8081/bot", "777000:TESTTOKEN"
GROUP, ALICE, BOB, CAROL = -100500, 1001, 1002, 1003  # Alice is the admin
NAMES = {ALICE: "Alice", BOB: "Bob", CAROL: "Carol"}
ids = count(1)


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    env = {**os.environ, "TELEGRAM_MOCK_LLM_ENABLED": "false", "TELEGRAM_MOCK_PROACTIVE_ENABLED": "false",
           "TELEGRAM_MOCK_WELCOME_ENABLED": "false", "TELEGRAM_MOCK_SEED_GENERATE_ENABLED": "false", "TELEGRAM_MOCK_LOG_LEVEL": "error"}
    proc = subprocess.Popen([BINARY], env=env)
    for _ in range(50):
        try:
            if httpx.get(f"{ADMIN_API}/api/health", trust_env=False).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    yield
    proc.terminate()
    proc.wait()


def user(uid):
    return {"id": uid, "is_bot": False, "first_name": NAMES[uid], "username": NAMES[uid].lower()}


class Telegram:
    """Plays the users: sends messages and button taps through the mock, and reads what the bot sent."""

    def __init__(self):
        self.api = httpx.AsyncClient(base_url=ADMIN_API, trust_env=False)

    async def inject(self, update):
        (await self.api.post(f"/api/bots/{TOKEN}/updates", json={"update_id": next(ids), **update})).raise_for_status()

    async def say(self, uid, text, chat=None):
        chat = chat or {"id": uid, "type": "private", "first_name": NAMES[uid]}
        entities = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}] if text.startswith("/") else []
        await self.inject({"message": {"message_id": next(ids), "date": int(time.time()), "chat": chat, "from": user(uid),
                                       "text": text, "entities": entities}})

    async def tap(self, uid, message, data):
        await self.inject({"callback_query": {"id": str(next(ids)), "from": user(uid), "chat_instance": "1", "message": message, "data": data}})

    async def wait_for(self, chat_id, check, timeout=10):
        """The newest message the bot sent (or edited) in a chat that passes `check`."""
        for _ in range(timeout * 10):
            messages = (await self.api.get(f"/api/chats/{chat_id}/messages", params={"from": "bot"})).json()
            if found := [m for m in messages if check(m)]:
                return found[-1]
            await asyncio.sleep(0.1)
        raise AssertionError(f"Nothing matching in chat {chat_id}; last: {[m.get('text') for m in messages[-3:]]}")


async def scenario():
    tg = Telegram()
    for uid in NAMES:
        await tg.api.post("/api/users", json={"id": uid, "first_name": NAMES[uid], "username": NAMES[uid].lower()})
    await tg.api.post("/api/chats", json={"id": GROUP, "type": "supergroup", "title": "Company", "members": list(NAMES)})
    group_chat = {"id": GROUP, "type": "supergroup", "title": "Company"}

    app = build_app(TOKEN, base_url=BOT_API)
    members = [SimpleNamespace(id=u, first_name=NAMES[u], last_name=None, username=NAMES[u].lower(), bot=False, deleted=False) for u in NAMES]
    app.bot_data["mt"] = SimpleNamespace(get_participants=AsyncMock(return_value=members))
    async with app:
        await app.start()
        await app.updater.start_polling(allowed_updates=Update.ALL_TYPES, poll_interval=0.1)
        me = await app.bot.get_me()
        bot_user = {"id": me.id, "is_bot": True, "first_name": me.first_name, "username": me.username}

        def bot_moved(old, new):
            return {"my_chat_member": {"chat": group_chat, "from": user(ALICE), "date": int(time.time()),
                                       "old_chat_member": {"status": old, "user": bot_user}, "new_chat_member": {"status": new, "user": bot_user}}}

        # Alice adds the bot to the group: it greets and asks to be made admin
        await tg.inject(bot_moved("left", "member"))
        await tg.wait_for(GROUP, lambda m: "keep track of this group's tasks" in m["text"] and "make me an admin" in m["text"])

        # Alice creates a task for Bob and Carol, step by step in private
        await tg.say(ALICE, "/newtask")
        await tg.wait_for(ALICE, lambda m: "Send the task's title" in m["text"])
        await tg.say(ALICE, "Prepare the slides")
        prompt = await tg.wait_for(ALICE, lambda m: "description" in m["text"])
        await tg.tap(ALICE, prompt, "skip")
        await tg.wait_for(ALICE, lambda m: m["message_id"] == prompt["message_id"] and "When is it due" in m["text"])
        await tg.say(ALICE, "2030-01-10 18:00")
        picker = await tg.wait_for(ALICE, lambda m: "Who is it for" in m["text"])
        for key, selected in ((f"u{BOB}", 1), (f"u{CAROL}", 2)):
            await tg.tap(ALICE, picker, f"as:{key}")
            picker = await tg.wait_for(ALICE, lambda m: m["message_id"] == picker["message_id"] and f"Done ({selected} selected)" in str(m))
        await tg.tap(ALICE, picker, "ad")
        await tg.wait_for(ALICE, lambda m: "created and posted in Company" in m["text"])

        post = await tg.wait_for(GROUP, lambda m: "Prepare the slides" in m["text"])
        assert "⏳ @bob" in post["text"] and "⏳ @carol" in post["text"]
        task_id = re.search(r"#(\d+)", post["text"])[1]
        await tg.wait_for(BOB, lambda m: "New task" in m["text"] and "Prepare the slides" in m["text"])

        # Bob completes it with the group post's button: the post shows it
        await tg.tap(BOB, post, f"d:{task_id}")
        post = await tg.wait_for(GROUP, lambda m: m["message_id"] == post["message_id"] and "✅ @bob" in m["text"])
        assert "⏳ @carol" in post["text"]

        # Carol leaves the group: her part is dropped, so the task is complete
        await tg.inject({"chat_member": {"chat": group_chat, "from": user(CAROL), "date": int(time.time()),
                                         "old_chat_member": {"status": "member", "user": user(CAROL)},
                                         "new_chat_member": {"status": "left", "user": user(CAROL)}}})
        post = await tg.wait_for(GROUP, lambda m: m["message_id"] == post["message_id"] and "completed" in m["text"])
        assert "🚪 @carol left the group" in post["text"]

        # Lists, in private and in the group
        await tg.say(BOB, "/mytasks")
        await tg.wait_for(BOB, lambda m: "Your open tasks (0)" in m["text"] and "last 7 days (1)" in str(m))
        await tg.say(BOB, "/tasks", chat=group_chat)
        await tg.wait_for(GROUP, lambda m: "No open tasks in this group" in m["text"])

        # Bob isn't an admin
        await tg.say(BOB, "/newtask")
        await tg.wait_for(BOB, lambda m: "aren't an admin" in m["text"])

        # Removing the bot pauses the group and warns Alice
        await tg.inject(bot_moved("member", "left"))
        await tg.wait_for(ALICE, lambda m: "removed me from <b>Company</b>" in m["text"])

        await app.updater.stop()
        await app.stop()


def test_task_lifecycle(server, monkeypatch):
    async def is_admin(bot, chat_id, user_id):
        return user_id == ALICE
    monkeypatch.setattr(core, "is_admin", is_admin)
    monkeypatch.setattr(group, "is_admin", is_admin)
    asyncio.run(scenario())
