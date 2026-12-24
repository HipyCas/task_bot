"""Automatic reminders: a default per group, optionally replaced by a task's own; checked every minute."""
import logging
from datetime import datetime, timedelta

from telegram.error import TelegramError

from bot.core import (DENIED, FMT, HTML, TZ, action, ask, describe, effective, esc, guard, kb, missed_note, offsets_list,
                      parse_offsets, remind, short_offset, show, text_input)
from db import database as db

PRESETS = [10080, 4320, 1440, 720, 120, 60, 30]  # 1w 3d 1d 12h 2h 1h 30m


@action("ar")
async def autoremind_screen(update, context, chat):
    """/autoremind: the group's default and the tasks that have their own reminders."""
    if not await guard(update, context, chat):
        return DENIED
    c = db.chat(int(chat))
    own = db.tasks_with_own_reminders(c["chat_id"])
    text = (f"⏰ <b>Automatic reminders — {esc(c['title'])}</b>\nGroup default: {describe(offsets_list(c['offsets']), c['mode'])}"
            + ("\n\nTasks with their own reminders:\n" if own else "")
            + "\n".join(f"• #{t['id']} {esc(t['title'])}: {describe(*effective(t)[:2])}" for t in own))
    await show(update, context, text, kb(
        [("✏️ Change the group default", f"re:g:{chat}")],
        *[[(f"✏️ #{t['id']} {t['title'][:30]}", f"re:t:{t['id']}")] for t in own],
        [("➕ Set them for one task", f"pt:ret:{chat}")],
        [("◀ Back", f"g:{chat}")]))


@action("ret")
async def task_reminders(update, context, task_id):
    return await reminder_editor(update, context, "t", task_id)


async def setting(update, context, kind, ident):
    """(offsets, mode, own, label, back) of a group default (kind "g") or a task ("t"), if the user is admin of the group."""
    if kind == "g":
        c = db.chat(int(ident))
        if c and await guard(update, context, c["chat_id"]):
            return offsets_list(c["offsets"]), c["mode"], True, f"the default of {esc(c['title'])}", f"ar:{c['chat_id']}"
    else:
        t = db.task(int(ident))
        if t and t["status"] == "open" and await guard(update, context, t["chat_id"]):
            return *effective(t), f"task #{t['id']} {esc(t['title'])}", f"at:{t['id']}"


@action("re")
async def reminder_editor(update, context, kind, ident):
    if not (s := await setting(update, context, kind, ident)):
        return DENIED
    offsets, mode, own, label, back = s
    target = f"{kind}:{ident}"
    times = [(("✔️ " if m in offsets else "") + short_offset(m), f"rv:{target}:{m}") for m in sorted(set(PRESETS) | set(offsets), reverse=True)]
    await show(update, context, f"⏰ <b>Reminders for {label}</b>\nNow: {describe(offsets, mode)}" + ("" if own else " (group default)")
               + "\n\nTap how long before the due date to send them:", kb(
        *[times[i:i + 4] for i in range(0, len(times), 4)],
        [("✍️ Other time…", f"rc:{target}")],
        [(("✔️ " if mode == "dm" else "") + "🔒 Privately", f"rmo:{target}:dm"),
         (("✔️ " if mode == "group" else "") + "💬 In the group", f"rmo:{target}:group")],
        [("🚫 No reminders", f"rof:{target}")] + ([("↩️ Use the group default", f"rdf:{target}")] if kind == "t" and own else []),
        [("◀ Back", back)]))


async def change(update, context, kind, ident, fn):
    """Save fn(offsets, mode) as the new setting and show the editor again."""
    if not (s := await setting(update, context, kind, ident)):
        return DENIED
    offsets, mode = fn(s[0], s[1])
    value = ",".join(map(str, sorted(offsets, reverse=True)))
    if kind == "g":
        db.set_chat_reminders(int(ident), value, mode)
    else:
        db.set_task(int(ident), offsets=value, mode=mode)
    await reminder_editor(update, context, kind, ident)


@action("rv")
async def toggle_time(update, context, kind, ident, minutes):
    return await change(update, context, kind, ident, lambda offsets, mode: (set(offsets) ^ {int(minutes)}, mode))


@action("rmo")
async def set_mode(update, context, kind, ident, new_mode):
    return await change(update, context, kind, ident, lambda offsets, mode: (offsets, new_mode))


@action("rof")
async def turn_off(update, context, kind, ident):
    return await change(update, context, kind, ident, lambda offsets, mode: ((), mode))


@action("rdf")
async def use_group_default(update, context, kind, ident):
    if not await setting(update, context, kind, ident):
        return DENIED
    db.set_task(int(ident), offsets=None, mode=None)
    await reminder_editor(update, context, kind, ident)


@action("rc")
async def other_time(update, context, kind, ident):
    if not await setting(update, context, kind, ident):
        return DENIED
    await ask(update, context, "time", "Send how long before the due date, e.g. <code>45m</code>, <code>3h</code>, <code>2d</code> "
                                       "or <code>1w</code>. Several at once work too: <code>2d 3h</code>.", kind, ident)


@text_input("time")
async def got_time(update, context, text, kind, ident):
    if not (new := parse_offsets(text)):
        return await update.message.reply_text("I didn't understand that. Examples: 45m, 3h, 2d, 1w.")
    context.user_data.pop("await")
    if res := await change(update, context, kind, ident, lambda offsets, mode: (set(offsets) | set(new), mode)):
        await update.message.reply_text(res[0])


async def auto_remind(context):
    """Every minute: send each task's reminders whose time has come (each one once, and only before the due date)."""
    now = datetime.now(TZ)
    for t in db.open_tasks():
        offsets, mode, _ = effective(t)
        due = datetime.strptime(t["due"], FMT).replace(tzinfo=TZ)
        sent = db.sent_reminders(t["id"])
        hits = [m for m in offsets if m not in sent and due - timedelta(minutes=m) <= now < due]
        if not hits:
            continue
        db.mark_reminders(t["id"], hits)
        try:
            if missed := await remind(context.bot, t, mode):
                await context.bot.send_message(t["chat_id"], missed_note(missed).strip(), parse_mode=HTML)
        except TelegramError:
            logging.exception("Reminder for task %s failed", t["id"])
