import html
import logging
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb
from telegram.constants import ChatMemberStatus, MessageEntityType, ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ConversationHandler, MessageHandler, filters
from telethon import TelegramClient
from telethon.errors import RPCError

from db import database as db

TZ = ZoneInfo(os.getenv("TZ") or "UTC")
DATE_FMT = "%Y-%m-%d %H:%M"
UNITS = {"d": 1440, "h": 60, "m": 1}
ADMIN = (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
MEMBER = ADMIN + (ChatMemberStatus.MEMBER,)
HTML = ParseMode.HTML
PAGE = 10
GROUP, ASSIGNEE, DUE, TEXT = range(4)
MISSED = "⚠️ Couldn't send a private message to: {} (they must open a private chat with the bot and press /start)."
HELP = """Hi! I manage the tasks of your Telegram groups.

/mytasks – your pending tasks, with a ✅ button to complete them
/mygroups – the groups using this bot that you're in, and your teams

Group admins, here in private:
/task – create and assign a task
/tasks – list or cancel a group's pending tasks
/remind – send a reminder now
/autoremind 1d 2h dm|group – automatic reminders before the due date (/autoremind off to disable)

Group admins, in the group:
/team_add <team> @user … – add people to a team (or reply to their message)
/team_remove <team> @user … – remove people from a team"""


# ---------- helpers ----------

def full_name(u):
    return " ".join(filter(None, [u.first_name, u.last_name])) or str(u.id)


def save_user(u):
    db.save_user(u.id, u.username, full_name(u))


def mention(u):
    """HTML mention of a `users` row."""
    if u["username"]:
        return f"@{u['username']}"
    return f'<a href="tg://user?id={u["user_id"]}">{html.escape(u["name"])}</a>'


def missed_note(missed):
    return "\n" + MISSED.format(", ".join(dict.fromkeys(missed))) if missed else ""


async def is_admin(bot, chat_id, user_id):
    try:
        return (await bot.get_chat_member(chat_id, user_id)).status in ADMIN
    except TelegramError:
        return False


async def group_members(context, chat_id):
    """All human members of a group, fetched through MTProto (Telethon) since the Bot API can't list them."""
    users = [u for u in await context.bot_data["mt"].get_participants(chat_id) if not u.bot and not u.deleted]
    for u in users:
        save_user(u)
    return users


def task_msg(t, header, in_group=False):
    lines = [f"{header} #{t['id']}: {html.escape(t['text'])}", f"📅 Due: {t['due']}"]
    if t["team"]:
        lines.append(f"👥 Team: {html.escape(t['team'])}")
    if in_group:
        lines.append("👤 " + ", ".join(map(mention, db.assignees(t))))
    else:
        lines.append(f"💬 Group: {html.escape(t['title'])}")
    return "\n".join(lines)


async def send_task(bot, t, header, mode):
    """Post a task in its group (mode "group") or privately to each assignee; returns who couldn't be reached privately."""
    markup = Kb([[Btn("✅ Complete", callback_data=f"done:{t['id']}")]])
    if mode == "group":
        await bot.send_message(t["chat_id"], task_msg(t, header, True), parse_mode=HTML, reply_markup=markup)
        return []
    missed = []
    for u in db.assignees(t):
        try:
            await bot.send_message(u["user_id"], task_msg(t, header), parse_mode=HTML, reply_markup=markup)
        except TelegramError:
            missed.append(mention(u))
    return missed


async def pick_group(update, context, prefix):
    """Ask the user to pick one of the groups they administer; the button sends "<prefix>:<chat_id>"."""
    uid = update.effective_user.id
    chats = [c for c in db.chats() if await is_admin(context.bot, c["chat_id"], uid)]
    if not chats:
        await update.message.reply_text("You aren't an admin of any group that uses this bot.")
        return False
    buttons = [[Btn(c["title"], callback_data=f"{prefix}:{c['chat_id']}")] for c in chats]
    await update.message.reply_text("Choose a group:", reply_markup=Kb(buttons))
    return True


async def admin_query(update, context):
    """Answer a button press and return its data parts, if the presser is admin of the group in parts[1]."""
    q = update.callback_query
    parts = q.data.split(":")
    if not await is_admin(context.bot, int(parts[1]), q.from_user.id):
        await q.answer("Only group admins can do this.", show_alert=True)
        return None
    await q.answer()
    return parts


# ---------- group chat ----------

async def track_chat(update, context):
    """Remember every group the bot sees and follow group -> supergroup upgrades."""
    msg = update.effective_message
    db.save_chat(msg.chat_id, msg.chat.title)
    if msg.migrate_to_chat_id:
        db.migrate_chat(msg.chat_id, msg.migrate_to_chat_id)


async def team(update, context):
    """/team_add and /team_remove <team> @user … (or as a reply to the user's message)."""
    msg = update.message
    if not await is_admin(context.bot, msg.chat_id, msg.from_user.id):
        return await msg.reply_text("Only group admins can manage teams.")
    if not context.args:
        return await msg.reply_text("Usage: /team_add <team> @user … or /team_remove <team> @user … (or reply to someone's message).")
    users = [e.user for e in msg.entities if e.type == MessageEntityType.TEXT_MENTION]
    if msg.reply_to_message:
        users.append(msg.reply_to_message.from_user)
    wanted = {a[1:].lower() for a in context.args[1:] if a.startswith("@")}
    if wanted:
        users += [u for u in await group_members(context, msg.chat_id) if u.username and u.username.lower() in wanted]
    missing = wanted - {u.username.lower() for u in users if u.username}
    for u in users:
        save_user(u)
    add = msg.text.startswith("/team_add")
    (db.team_add if add else db.team_remove)(msg.chat_id, context.args[0], [u.id for u in users])
    text = f"Team {context.args[0]}: {'added' if add else 'removed'} {', '.join(map(full_name, users)) or 'nobody'}."
    if missing:
        text += f"\nNot found in this group: {', '.join('@' + m for m in missing)}"
    await msg.reply_text(text)


# ---------- private chat: everyone ----------

async def start(update, context):
    save_user(update.effective_user)
    await update.message.reply_text(HELP)


async def my_tasks(update, context):
    tasks = db.user_tasks(update.effective_user.id)
    await update.message.reply_text(f"You have {len(tasks)} pending task(s).")
    for t in tasks:
        await update.message.reply_text(task_msg(t, "📌 Task"), parse_mode=HTML,
                                        reply_markup=Kb([[Btn("✅ Complete", callback_data=f"done:{t['id']}")]]))


async def my_groups(update, context):
    uid = update.effective_user.id
    lines = []
    for c in db.chats():
        try:
            m = await context.bot.get_chat_member(c["chat_id"], uid)
        except TelegramError:
            continue
        if m.status in MEMBER or getattr(m, "is_member", False):
            teams = db.user_teams(c["chat_id"], uid)
            lines.append(f"• {c['title']}" + (f" – teams: {', '.join(teams)}" if teams else ""))
    await update.message.reply_text("Your groups:\n" + "\n".join(lines) if lines else "You aren't in any group that uses this bot.")


async def complete(update, context):
    """✅ button: the assignee, any member of the assigned team, or a group admin can complete the task."""
    q = update.callback_query
    t = db.task(int(q.data.split(":")[1]))
    uid = q.from_user.id
    if t["status"] != "pending":
        await q.answer("This task is no longer pending.")
    elif uid == t["user_id"] or db.in_team(t["team_id"], uid) or await is_admin(context.bot, t["chat_id"], uid):
        db.set_status(t["id"], "done")
        await q.answer("Task completed ✅")
    else:
        return await q.answer("This task isn't assigned to you.", show_alert=True)
    await q.edit_message_reply_markup(None)


# ---------- private chat: group admins ----------

async def task_start(update, context):
    return GROUP if await pick_group(update, context, "tk") else ConversationHandler.END


async def show_page(q, choices, page):
    rows = [[Btn(label, callback_data=f"a:{value}")] for label, value in choices[page * PAGE:(page + 1) * PAGE]]
    nav = [Btn(arrow, callback_data=f"pg:{p}") for arrow, p in (("◀", page - 1), ("▶", page + 1)) if 0 <= p * PAGE < len(choices)]
    await q.edit_message_text("Who is the task for?", reply_markup=Kb(rows + ([nav] if nav else [])))


async def task_group(update, context):
    if not (p := await admin_query(update, context)):
        return ConversationHandler.END
    chat_id = int(p[1])
    try:
        members = await group_members(context, chat_id)
    except RPCError:  # e.g. the group hides its member list and the bot isn't an admin there
        members = []
    choices = [(f"👥 {t['name']}", f"t{t['id']}") for t in db.teams(chat_id)]
    choices += [(f"👤 {full_name(u)}" + (f" (@{u.username})" if u.username else ""), f"u{u.id}") for u in members]
    if not choices:
        await update.callback_query.edit_message_text("Couldn't find any team or member in that group.")
        return ConversationHandler.END
    context.user_data.update(chat_id=chat_id, choices=choices)
    await show_page(update.callback_query, choices, 0)
    return ASSIGNEE


async def task_assignee(update, context):
    q = update.callback_query
    await q.answer()
    kind, value = q.data.split(":")
    if kind == "pg":
        await show_page(q, context.user_data["choices"], int(value))
        return ASSIGNEE
    context.user_data["assignee"] = value
    await q.edit_message_text(f"Send the due date as YYYY-MM-DD HH:MM ({TZ.key} time).")
    return DUE


async def task_due(update, context):
    try:
        context.user_data["due"] = datetime.strptime(update.message.text.strip(), DATE_FMT).strftime(DATE_FMT)
    except ValueError:
        await update.message.reply_text("Invalid date. Use YYYY-MM-DD HH:MM, e.g. 2026-12-10 18:00.")
        return DUE
    await update.message.reply_text("Now send the task description.")
    return TEXT


async def task_create(update, context):
    d = context.user_data
    kind, ref = d["assignee"][0], int(d["assignee"][1:])
    t = db.task(db.add_task(d["chat_id"], update.message.text, d["due"], ref if kind == "u" else None, ref if kind == "t" else None))
    await send_task(context.bot, t, "📌 New task", "group")
    missed = await send_task(context.bot, t, "📌 New task", "dm")
    await update.message.reply_text(f"Task #{t['id']} created and posted in {html.escape(t['title'])}." + missed_note(missed), parse_mode=HTML)
    return ConversationHandler.END


async def cancel(update, context):
    await update.message.reply_text("Cancelled.")
    return ConversationHandler.END


async def remind_group(update, context):
    """rg:<chat> -> choose a pending task (or all)."""
    if not (p := await admin_query(update, context)):
        return
    tasks = db.pending_tasks(int(p[1]))
    if not tasks:
        return await update.callback_query.edit_message_text("No pending tasks in this group.")
    rows = [[Btn("All pending", callback_data=f"rt:{p[1]}:all")]]
    rows += [[Btn(f"#{t['id']} {t['text'][:40]}", callback_data=f"rt:{p[1]}:{t['id']}")] for t in tasks]
    await update.callback_query.edit_message_text("Which task?", reply_markup=Kb(rows))


async def remind_task(update, context):
    """rt:<chat>:<task|all> -> choose where to send it."""
    if not (p := await admin_query(update, context)):
        return
    base = f"rs:{p[1]}:{p[2]}"
    await update.callback_query.edit_message_text("Send the reminder:", reply_markup=Kb([[
        Btn("Privately", callback_data=f"{base}:dm"), Btn("In the group", callback_data=f"{base}:group")]]))


async def remind_send(update, context):
    """rs:<chat>:<task|all>:<dm|group>"""
    if not (p := await admin_query(update, context)):
        return
    tasks = [t for t in db.pending_tasks(int(p[1])) if p[2] in ("all", str(t["id"]))]
    missed = []
    for t in tasks:
        missed += await send_task(context.bot, t, "⏰ Reminder", p[3])
    await update.callback_query.edit_message_text(("Reminder sent." if tasks else "That task is no longer pending.") + missed_note(missed),
                                                  parse_mode=HTML)


async def list_group(update, context):
    """tl:<chat> -> the group's pending tasks, each with a cancel button."""
    if not (p := await admin_query(update, context)):
        return
    tasks = db.pending_tasks(int(p[1]))
    await update.callback_query.edit_message_text(f"{len(tasks)} pending task(s).")
    for t in tasks:
        await update.callback_query.message.reply_text(task_msg(t, "📋 Task", True), parse_mode=HTML, reply_markup=Kb([[
            Btn("❌ Cancel task", callback_data=f"tc:{p[1]}:{t['id']}")]]))


async def cancel_task(update, context):
    """tc:<chat>:<task>"""
    if not (p := await admin_query(update, context)):
        return
    if any(t["id"] == int(p[2]) for t in db.pending_tasks(int(p[1]))):
        db.set_status(int(p[2]), "cancelled")
    q = update.callback_query
    await q.edit_message_text(q.message.text_html + "\n\n❌ Cancelled", parse_mode=HTML)


async def autoremind(update, context):
    args = [a.lower() for a in context.args]
    if args == ["off"]:
        context.user_data["autoremind"] = ("", "dm", "off")
    elif len(args) > 1 and args[-1] in ("dm", "group") and all(re.fullmatch(r"\d+[dhm]", a) for a in args[:-1]):
        offsets = ",".join(str(int(a[:-1]) * UNITS[a[-1]]) for a in args[:-1])
        context.user_data["autoremind"] = (offsets, args[-1], " ".join(args))
    else:
        return await update.message.reply_text("Usage: /autoremind 1d 2h dm|group (one or more times before the due date), or /autoremind off")
    await pick_group(update, context, "ar")


async def autoremind_group(update, context):
    """ar:<chat>"""
    if not (p := await admin_query(update, context)):
        return
    if not (setting := context.user_data.pop("autoremind", None)):
        return await update.callback_query.edit_message_text("Please send /autoremind again.")
    db.set_autoremind(int(p[1]), setting[0], setting[1])
    await update.callback_query.edit_message_text(f"Automatic reminders: {setting[2]}.")


async def auto_remind(context):
    """Runs every minute: sends the configured "X before the due date" reminders."""
    now = datetime.now(TZ)
    for t in db.pending_tasks():
        due = datetime.strptime(t["due"], DATE_FMT).replace(tzinfo=TZ)
        sent = db.sent_reminders(t["id"])
        hits = [m for m in map(int, filter(None, t["offsets"].split(","))) if m not in sent and due - timedelta(minutes=m) <= now < due]
        if not hits:
            continue
        db.mark_reminders(t["id"], hits)
        try:
            if missed := await send_task(context.bot, t, "⏰ Reminder", t["mode"]):
                await context.bot.send_message(t["chat_id"], missed_note(missed).strip(), parse_mode=HTML)
        except TelegramError:
            logging.exception("Reminder for task %s failed", t["id"])


# ---------- setup ----------

async def post_init(app):
    client = TelegramClient("task_bot", int(os.environ["API_ID"]), os.environ["API_HASH"], receive_updates=False)
    app.bot_data["mt"] = await client.start(bot_token=app.bot.token)


async def post_shutdown(app):
    await app.bot_data["mt"].disconnect()


def build_app(token):
    app = Application.builder().token(token).post_init(post_init).post_shutdown(post_shutdown).build()
    private, text = filters.ChatType.PRIVATE, filters.TEXT & ~filters.COMMAND

    app.add_handler(MessageHandler(filters.ChatType.GROUPS, track_chat), group=-1)
    app.add_handler(CommandHandler(["team_add", "team_remove"], team, filters.ChatType.GROUPS))
    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("task", task_start, private)],
        states={
            GROUP: [CallbackQueryHandler(task_group, "^tk:")],
            ASSIGNEE: [CallbackQueryHandler(task_assignee, "^(a|pg):")],
            DUE: [MessageHandler(text, task_due)],
            TEXT: [MessageHandler(text, task_create)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    ))
    commands = {
        "start": start, "mytasks": my_tasks, "mygroups": my_groups, "autoremind": autoremind,
        "remind": lambda u, c: pick_group(u, c, "rg"), "tasks": lambda u, c: pick_group(u, c, "tl"),
    }
    for name, callback in commands.items():
        app.add_handler(CommandHandler(name, callback, private))
    buttons = {"done": complete, "rg": remind_group, "rt": remind_task, "rs": remind_send,
               "tl": list_group, "tc": cancel_task, "ar": autoremind_group}
    for prefix, callback in buttons.items():
        app.add_handler(CallbackQueryHandler(callback, f"^{prefix}:"))

    app.job_queue.run_repeating(auto_remind, 60)
    return app
