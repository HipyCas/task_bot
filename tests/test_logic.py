"""The bot's rules, with Telegram replaced by unittest.mock."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from telegram.error import Forbidden

from bot import core, group, private, reminders
from db import database as db

GROUP = -100
ALICE, BOB, CAROL, DAVE = 1, 2, 3, 4  # Alice is the group's admin; Carol and Dave form the team "design"
NAMES = {ALICE: "Alice", BOB: "Bob", CAROL: "Carol", DAVE: "Dave"}
run = asyncio.run


def make_bot(unreachable=()):
    """A fake bot: records what it sends; Alice is admin; `unreachable` users never pressed Start."""
    bot = MagicMock(username="taskbot", sent=[])

    async def send_message(chat_id, text, **kwargs):
        if chat_id in unreachable:
            raise Forbidden("bot can't initiate conversation with a user")
        bot.sent.append((chat_id, text))
        return SimpleNamespace(message_id=len(bot.sent))

    bot.send_message = AsyncMock(side_effect=send_message)
    bot.edit_message_text = AsyncMock()
    bot.get_chat_member = AsyncMock(side_effect=lambda chat, user: SimpleNamespace(status="administrator" if user == ALICE else "member"))
    bot.set_my_commands, bot.delete_my_commands = AsyncMock(), AsyncMock()
    return bot


def context(bot, members=()):
    participants = [SimpleNamespace(id=i, first_name=NAMES[i], last_name=None, username=NAMES[i].lower(), bot=False, deleted=False) for i in members]
    return SimpleNamespace(bot=bot, user_data={}, args=[], bot_data={"mt": SimpleNamespace(get_participants=AsyncMock(return_value=participants))})


def update(user_id):
    return SimpleNamespace(effective_user=SimpleNamespace(id=user_id, first_name="U", last_name=None, username=None, is_bot=False),
                           callback_query=None, effective_chat=None, message=None)


def sent_to(bot, chat_id):
    return [text for chat, text in bot.sent if chat == chat_id]


def setup_group():
    db.save_chat(GROUP, "Company")
    for uid, name in NAMES.items():
        db.save_user(uid, name.lower(), name)
    team = db.add_team(GROUP, "design")
    db.set_member(team, CAROL, True)
    db.set_member(team, DAVE, True)
    return team


def add_task(keys, due="2030-01-10 18:00"):
    task_id = db.add_task(GROUP, "Slides", None, due, ALICE)
    for key in keys:
        db.add_part(task_id, key)
    return task_id


def test_people_complete_separately_and_a_team_through_any_member():
    team = setup_group()
    task_id = add_task(["u2", f"t{team}"])  # Bob individually, and the team
    ctx = context(make_bot())

    assert run(private.done(update(BOB), ctx, str(task_id))) == "✅ Done, thanks!"
    assert db.task(task_id)["status"] == "open" and db.part_counts(task_id) == (1, 1)
    assert run(private.done(update(DAVE), ctx, str(task_id))) == "✅ Done, thanks!"  # completes it for the whole team
    assert db.task(task_id)["status"] == "done"
    assert run(private.done(update(CAROL), ctx, str(task_id))) == "This task is no longer open."


def test_only_assignees_complete_with_the_button():
    setup_group()
    task_id = add_task(["u2"])
    ctx = context(make_bot())
    assert run(private.done(update(CAROL), ctx, str(task_id)))[1] is True  # alert: not assigned
    assert run(private.done(update(ALICE), ctx, str(task_id)))[1] is True  # admins use "Mark done for…" instead
    assert db.part_counts(task_id) == (0, 1)


def test_admin_marks_a_part_done_for_someone():
    setup_group()
    task_id = add_task(["u2"])
    ctx = context(make_bot())
    part_id = db.assignees(task_id)[0]["id"]
    assert run(private.mark_done(update(BOB), ctx, str(part_id))) == core.DENIED
    run(private.mark_done(update(ALICE), ctx, str(part_id)))
    assert db.task(task_id)["status"] == "done" and "by Alice" in core.render(db.task(task_id))


def test_a_leaver_is_dropped_from_teams_and_their_own_parts():
    team = setup_group()
    solo = add_task(["u2", "u3"])  # Bob and Carol individually
    teamwork = add_task([f"t{team}"])
    ctx = context(make_bot())
    run(private.done(update(BOB), ctx, str(solo)))

    run(core.member_left(ctx.bot, GROUP, CAROL))
    assert db.task(solo)["status"] == "done"  # Bob was the only one left to do it
    assert "🚪 @carol left the group" in core.render(db.task(solo))
    assert [m["user_id"] for m in db.team_members(team)] == [DAVE]
    assert db.task(teamwork)["status"] == "open" and [u["user_id"] for u in db.recipients(teamwork)] == [DAVE]


def test_lists_show_open_and_recently_finished_tasks():
    team = setup_group()
    first, second = add_task(["u3"]), add_task([f"t{team}"])
    ctx = context(make_bot())
    assert [t["id"] for t in core.user_tasks(CAROL)[0]] == [first, second]
    run(private.done(update(DAVE), ctx, str(second)))
    open_, recent = core.user_tasks(CAROL)
    assert [t["id"] for t in open_] == [first] and [t["id"] for t in recent] == [second]


def test_admin_screens_are_refused_to_non_admins():
    setup_group()
    task_id = add_task(["u2"])
    ctx = context(make_bot())
    for screen, args in ((private.admin_task, (str(task_id),)), (private.new_task, (str(GROUP),)), (private.teams_screen, (str(GROUP),)),
                         (reminders.reminder_editor, ("g", str(GROUP))), (private.cancel_task, (str(task_id),))):
        assert run(screen(update(BOB), ctx, *args)) == core.DENIED
    assert db.task(task_id)["status"] == "open"


def test_creating_a_task_posts_it_and_sends_it_to_each_assignee():
    team = setup_group()
    bot = make_bot(unreachable=(DAVE,))
    ctx = context(bot, members=(ALICE, BOB, CAROL, DAVE))
    alice = update(ALICE)
    run(private.new_task(alice, ctx, str(GROUP)))
    run(core.INPUTS["title"](alice, ctx, "Slides"))
    run(private.skip_description(alice, ctx))
    run(core.INPUTS["due"](alice, ctx, "2030-01-10 18:00"))
    run(private.pick_toggle(alice, ctx, "u2"))
    run(private.pick_toggle(alice, ctx, f"t{team}"))
    run(private.pick_done(alice, ctx))

    task = db.open_tasks(GROUP)[0]
    assert {core.part_key(a) for a in db.assignees(task["id"])} == {"u2", f"t{team}"}
    assert any("⏳ @bob" in text for text in sent_to(bot, GROUP))  # the group post
    assert sent_to(bot, BOB) and sent_to(bot, CAROL)  # privately, with the ✅ button
    assert "@dave" in sent_to(bot, ALICE)[-1]  # Dave never pressed Start: Alice is told


def test_editing_the_due_date_restarts_reminders_and_tells_pending_assignees():
    setup_group()
    task_id = add_task(["u2", "u3"])
    ctx = context(make_bot())
    run(private.done(update(CAROL), ctx, str(task_id)))
    db.mark_reminders(task_id, [1440])
    run(private.apply_edit(update(ALICE), ctx, task_id, "due date", due="2030-02-01 09:00"))
    assert db.sent_reminders(task_id) == set()
    assert any("Changed (due date)" in text for text in sent_to(ctx.bot, BOB))
    assert not any("Changed" in text for text in sent_to(ctx.bot, CAROL))  # already done


def test_automatic_reminders_use_the_task_setting_or_the_group_default():
    setup_group()
    db.set_chat_reminders(GROUP, "1440,60", "dm")  # group default: 1 day and 1 hour before, privately
    soon = (datetime.now(core.TZ) + timedelta(hours=20)).strftime(core.FMT)
    default, silenced = add_task(["u2"], due=soon), add_task(["u3"], due=soon)
    db.set_task(silenced, offsets="", mode="dm")  # this task has its own setting: no reminders
    bot = make_bot(unreachable=(BOB,))
    ctx = context(bot)

    run(reminders.auto_remind(ctx))
    assert db.sent_reminders(default) == {1440} and db.sent_reminders(silenced) == set()
    assert "@bob" in sent_to(bot, GROUP)[-1]  # Bob can't be messaged: the group is told
    count = len(bot.sent)
    run(reminders.auto_remind(ctx))
    assert len(bot.sent) == count  # each reminder only once


def test_removing_the_bot_pauses_the_group_and_warns_admins():
    setup_group()
    task_id = add_task(["u2"])
    bot = make_bot()
    chat = SimpleNamespace(id=GROUP, type="supergroup", title="Company")
    removed = SimpleNamespace(my_chat_member=SimpleNamespace(
        chat=chat, from_user=SimpleNamespace(id=CAROL, first_name="Carol", last_name=None),
        old_chat_member=SimpleNamespace(status="administrator"), new_chat_member=SimpleNamespace(status="kicked")))
    run(group.bot_status(removed, context(bot)))
    assert db.chats() == [] and core.user_tasks(BOB) == ([], [])
    assert sent_to(bot, CAROL) and sent_to(bot, ALICE)  # who removed it, and who created tasks there

    removed.my_chat_member.old_chat_member, removed.my_chat_member.new_chat_member = removed.my_chat_member.new_chat_member, SimpleNamespace(status="administrator")
    run(group.bot_status(removed, context(bot)))  # added back
    assert [t["id"] for t in core.user_tasks(BOB)[0]] == [task_id]


def test_reminder_times():
    assert core.parse_offsets("2d 3h 45m, 1w") == [10080, 2880, 180, 45]
    assert core.describe([60, 1440], "group") == "1d 1h before · in the group"
    assert core.describe([], "dm") == "off"
