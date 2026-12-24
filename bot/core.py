"""Shared helpers: formatting, permissions, task operations and the routers for buttons and typed answers."""
import html
import logging
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import BotCommand, BotCommandScopeChat, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, ReplyParameters
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.error import BadRequest, TelegramError
from telethon.errors import RPCError

from db import database as db

TZ = ZoneInfo(os.getenv("TZ") or "UTC")
FMT = "%Y-%m-%d %H:%M"
HTML = ParseMode.HTML
ADMIN = (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
MEMBER = ADMIN + (ChatMemberStatus.MEMBER,)
GONE = (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED)
RECENT_DAYS = 7
PAGE = 8
UNITS = {"w": 10080, "d": 1440, "h": 60, "m": 1}
DENIED = ("Only admins of that group can do this.", True)
EXPIRED = ("This menu has expired, please start again.", True)
NOT_ADMIN = "You aren't an admin of any group that uses me."
MISSED = "⚠️ Couldn't send a private message to: {} (they must open a private chat with me and press Start)."

USER_COMMANDS = {"start": "Main menu", "mytasks": "Your tasks", "done": "Complete one of your tasks",
                 "mygroups": "Your groups and teams", "help": "How it works"}
ADMIN_COMMANDS = {"newtask": "Create a task", "tasks": "A group's tasks", "edittask": "Edit a task", "canceltask": "Cancel a task",
                  "remind": "Send a reminder now", "autoremind": "Automatic reminders", "teams": "Teams and their members",
                  "newteam": "Create a team", "deleteteam": "Delete a team", "team_add": "Add people to a team",
                  "team_remove": "Remove people from a team"}
GROUP_COMMANDS = {"tasks": "Open tasks of this group", "done": "Complete one of your tasks",
                  "mytasks": "Your tasks (sent privately)", "help": "How it works"}
GROUP_ADMIN_COMMANDS = GROUP_COMMANDS | {k: v for k, v in ADMIN_COMMANDS.items() if k not in GROUP_COMMANDS}

ACTIONS, INPUTS = {}, {}


def action(name):
    """Register a button handler: callback data "<name>:<arg>:…" calls it with the args (as strings)."""
    def register(fn):
        ACTIONS[name] = fn
        return fn
    return register


def text_input(name):
    """Register the handler of a typed answer requested with ask()."""
    def register(fn):
        INPUTS[name] = fn
        return fn
    return register


# ---------- formatting ----------

def now():
    return datetime.now(TZ).strftime(FMT)


def days_ago(days=RECENT_DAYS):
    return (datetime.now(TZ) - timedelta(days=days)).strftime(FMT)


def pretty(ts):
    return datetime.strptime(ts, FMT).strftime("%a %d %b %H:%M")


def esc(text):
    return html.escape(text or "")


def full_name(u):
    return " ".join(filter(None, [u.first_name, u.last_name])) or str(u.id)


def save_user(u):
    """Remember a Telegram user (python-telegram-bot or Telethon object), skipping bots."""
    if u and not (getattr(u, "is_bot", False) or getattr(u, "bot", False)):
        db.save_user(u.id, u.username, full_name(u))


def mention(u):
    """HTML mention of a row with user_id, username and name."""
    if u["username"]:
        return f"@{u['username']}"
    return f'<a href="tg://user?id={u["user_id"]}">{esc(u["name"] or str(u["user_id"]))}</a>'


def offsets_list(value):
    return [int(m) for m in (value or "").split(",") if m]


def parse_offsets(text):
    return sorted({int(n) * UNITS[u] for n, u in re.findall(r"(\d+)\s*([wdhm])", text.lower()) if int(n)}, reverse=True)


def short_offset(minutes):
    return next(f"{minutes // n}{u}" for u, n in UNITS.items() if minutes % n == 0)


def describe(offsets, mode):
    if not offsets:
        return "off"
    return " ".join(map(short_offset, sorted(offsets, reverse=True))) + " before · " + ("privately" if mode == "dm" else "in the group")


def effective(t):
    """The reminders that apply to a task: (offsets, mode, whether they're the task's own rather than the group default)."""
    own = t["offsets"] is not None
    return offsets_list(t["offsets"] if own else t["chat_offsets"]), (t["mode"] if own else t["chat_mode"]) or "dm", own


def part_key(a):
    return f"u{a['user_id']}" if a["user_id"] else f"t{a['team_id']}"


def part_line(a, members=False):
    if a["team_id"]:
        who = f"👥 {esc(a['team'] or 'deleted team')}"
        if members:
            who += f" ({', '.join(map(mention, db.team_members(a['team_id'])))})"
    else:
        who = mention(a)
    if a["left_at"]:
        return f"🚪 {who} left the group"
    if a["done_at"]:
        by = f" by {esc(a['done_name'])}" if a["done_by"] != a["user_id"] else ""
        return f"✅ {who}{by} · {pretty(a['done_at'])}"
    return f"⏳ {who}"


def render(t, header="📌", in_group=False, reminder=False):
    """A task as HTML: title, description, due date and every assignee's status (only pending ones, with team members, for reminders)."""
    status = {"done": " — ✅ completed", "cancelled": " — ❌ cancelled"}.get(t["status"], "")
    lines = [f"{header} <b>#{t['id']} {esc(t['title'])}</b>{status}"]
    if t["description"]:
        lines.append(esc(t["description"]))
    lines.append(f"📅 Due {pretty(t['due'])}" + ("" if in_group else f" · 💬 {esc(t['chat'])}"))
    parts = db.assignees(t["id"])
    if reminder:
        parts = [a for a in parts if not a["done_at"] and not a["left_at"]]
    lines += [part_line(a, members=reminder) for a in parts]
    return "\n".join(lines)


def progress(t):
    done, pending = db.part_counts(t["id"])
    return f"{done}/{done + pending} done"


def task_lines(tasks, group=True):
    return "\n".join(f"• <b>#{t['id']} {esc(t['title'])}</b>" + (f" — {esc(t['chat'])}" if group else "") + f" · {pretty(t['due'])}"
                     for t in tasks)


def user_tasks(user_id):
    """(open, recent): tasks where the user still has a pending part, and those finished for them in the last days."""
    parts = {}
    for r in db.involvement(user_id):
        parts.setdefault(r["task_id"], []).append(r)
    open_, recent, since = [], [], days_ago()
    for task_id, rows in parts.items():
        t = db.task(task_id)
        if t["status"] == "open" and any(not r["done_at"] for r in rows):
            open_.append(t)
        elif max([t["closed_at"] or ""] + [r["done_at"] or "" for r in rows]) >= since:
            recent.append(t)
    return sorted(open_, key=lambda t: t["due"]), sorted(recent, key=lambda t: t["due"], reverse=True)


# ---------- keyboards, screens and routing ----------

def kb(*rows):
    """Inline keyboard from rows of (label, callback data) pairs or ready buttons; empty rows are skipped."""
    return Kb([[b if isinstance(b, Btn) else Btn(b[0], callback_data=b[1]) for b in row] for row in rows if row])


def deeplink(bot, payload):
    return f"https://t.me/{bot.username}?start={payload}"


def task_kb(bot, t, in_group=False):
    if t["status"] != "open":
        return None
    return kb([("✅ Done", f"d:{t['id']}")] + ([Btn("📋 My tasks", url=deeplink(bot, "mytasks"))] if in_group else []))


def in_private(update):
    q = update.callback_query
    return bool(q and q.message and q.message.chat.type == "private")


async def show(update, context, text, markup=None):
    """Edit the private message a button was pressed on, or send a new private message to the user."""
    if in_private(update):
        try:
            await update.callback_query.edit_message_text(text, parse_mode=HTML, reply_markup=markup)
        except BadRequest as e:
            if "not modified" not in str(e):
                raise
        return
    await context.bot.send_message(update.effective_user.id, text, parse_mode=HTML, reply_markup=markup)


async def ask(update, context, kind, prompt, *args, markup=None):
    """Ask the user to type something: their next private text goes to INPUTS[kind](update, context, text, *args)."""
    context.user_data["await"] = (kind, args)
    await show(update, context, prompt + "\n\n<i>/cancel to stop</i>", markup)


async def run(update, context, name, *args):
    """Run a button action from a command; an answer it meant as a popup becomes a message."""
    res = await ACTIONS[name](update, context, *args)
    if res:
        await context.bot.send_message(update.effective_user.id, res if isinstance(res, str) else res[0])


async def route(update, context):
    """Every button press: run its action and answer it (actions return a toast text, or (text, True) for an alert)."""
    q = update.callback_query
    name, *args = q.data.split(":")
    res = await ACTIONS[name](update, context, *args) if name in ACTIONS else EXPIRED
    text, alert = (res, False) if isinstance(res, str) else (res or (None, False))
    await q.answer(text, show_alert=alert)


# ---------- permissions and members ----------

async def is_admin(bot, chat_id, user_id):
    try:
        return (await bot.get_chat_member(chat_id, user_id)).status in ADMIN
    except TelegramError:
        return False


async def guard(update, context, chat_id):
    return await is_admin(context.bot, int(chat_id), update.effective_user.id)


def commands(names):
    return [BotCommand(k, v) for k, v in names.items()]


async def admin_chats(context, user_id):
    """Active groups the user administers. Also gives admins (only them) the admin commands in their private '/' menu."""
    chats = [c for c in db.chats() if await is_admin(context.bot, c["chat_id"], user_id)]
    u = db.user(user_id)
    if u and bool(u["admin_menu"]) != bool(chats):
        scope = BotCommandScopeChat(user_id)
        if chats:
            await context.bot.set_my_commands(commands(USER_COMMANDS | ADMIN_COMMANDS | {"cancel": "Stop the current step"}), scope=scope)
        else:
            await context.bot.delete_my_commands(scope=scope)
        db.set_admin_menu(user_id, bool(chats))
    return chats


async def group_members(context, chat_id):
    """All human members of a group, through MTProto (Telethon) because the Bot API can't list them; empty if unavailable."""
    try:
        users = [u for u in await context.bot_data["mt"].get_participants(chat_id) if not u.bot and not u.deleted]
    except (RPCError, ValueError):
        logging.exception("Couldn't list the members of %s", chat_id)
        return []
    for u in users:
        save_user(u)
    return users


# ---------- task operations ----------

async def post_task(bot, t):
    msg = await bot.send_message(t["chat_id"], render(t, in_group=True), parse_mode=HTML, reply_markup=task_kb(bot, t, True))
    db.set_task(t["id"], message_id=msg.message_id)


async def refresh_post(bot, task_id):
    """Bring the task's group post up to date (statuses, edits, closing)."""
    t = db.task(task_id)
    if t["message_id"]:
        try:
            await bot.edit_message_text(render(t, in_group=True), chat_id=t["chat_id"], message_id=t["message_id"],
                                        parse_mode=HTML, reply_markup=task_kb(bot, t, True))
        except TelegramError:
            pass  # post deleted, unchanged, or the bot is no longer in the group


async def notify(bot, t, header, users):
    """Send a task privately to each user; returns mentions of those who couldn't be reached."""
    missed = []
    for u in users:
        try:
            await bot.send_message(u["user_id"], render(t, header), parse_mode=HTML, reply_markup=task_kb(bot, t))
        except TelegramError:
            missed.append(mention(u))
    return missed


def missed_note(missed):
    return "\n\n" + MISSED.format(", ".join(dict.fromkeys(missed))) if missed else ""


async def remind(bot, t, mode):
    """Remind the task's pending assignees privately or in its group; returns who couldn't be reached privately."""
    if mode == "group":
        reply = ReplyParameters(t["message_id"], allow_sending_without_reply=True) if t["message_id"] else None
        await bot.send_message(t["chat_id"], render(t, "⏰ Reminder:", in_group=True, reminder=True), parse_mode=HTML,
                               reply_markup=task_kb(bot, t, True), reply_parameters=reply)
        return []
    return await notify(bot, t, "⏰ Reminder:", db.recipients(t["id"]))


async def settle(bot, task_id):
    """After parts changed: close the task once nobody is pending and someone completed it; refresh its group post."""
    done, pending = db.part_counts(task_id)
    if db.task(task_id)["status"] == "open" and done and not pending:
        db.set_task(task_id, status="done", closed_at=now())
    await refresh_post(bot, task_id)


async def member_left(bot, chat_id, user_id):
    """Someone left a group: drop them from its teams and their own parts of its open tasks."""
    db.leave_teams(chat_id, user_id)
    for task_id in db.mark_left(chat_id, user_id, now()):
        await settle(bot, task_id)


async def edited(bot, task_id, change, new_parts=()):
    """After an admin edit: refresh the post, send the task to new assignees and tell the other pending ones what changed."""
    t = db.task(task_id)
    await refresh_post(bot, task_id)
    new_users = db.recipients(task_id, list(new_parts)) if new_parts else []
    missed = await notify(bot, t, "📌 New task:", new_users)
    new_ids = {u["user_id"] for u in new_users}
    missed += await notify(bot, t, f"✏️ Changed ({change}):", [u for u in db.recipients(task_id) if u["user_id"] not in new_ids])
    return missed
