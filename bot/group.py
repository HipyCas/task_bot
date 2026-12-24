"""Group chats: tracking groups and members, the group commands, and private commands typed in a group."""
from telegram import InlineKeyboardButton as Btn
from telegram.constants import ChatMemberStatus, MessageEntityType
from telegram.error import Forbidden, TelegramError

from bot.core import (GONE, GROUP_ADMIN_COMMANDS, GROUP_COMMANDS, HTML, deeplink, esc, full_name, group_members, is_admin, kb,
                      member_left, pretty, progress, save_user, user_tasks)
from bot.private import COMMANDS, start
from db import database as db

WELCOME = ("👋 Hi! I keep track of this group's tasks.\n"
           "• Everyone: /tasks shows the open tasks and /done completes yours.\n"
           "• Admins: /newtask creates a task (we'll continue in private).")
NEED_ADMIN = "⚠️ Please make me an admin of this group (no special rights needed), so I can see its members and notice when someone leaves."
HELP = ("❓ <b>Task bot</b>\n" + "\n".join(f"/{k} – {v}" for k, v in GROUP_COMMANDS.items())
        + "\n\n<b>Admins</b> (I'll answer in private, except the team commands)\n"
        + "\n".join(f"/{k} – {v}" for k, v in GROUP_ADMIN_COMMANDS.items() if k not in GROUP_COMMANDS))
# Private commands that, typed in a group by one of its admins, start with that group already chosen.
FOR_THIS_GROUP = {"newtask", "edittask", "canceltask", "remind", "autoremind", "teams", "newteam", "deleteteam"}


async def remember(update, context):
    """Every update: keep the sender's name and username up to date."""
    save_user(update.effective_user)


async def track_chat(update, context):
    """Every group message: remember the group, and follow it if it's upgraded to a supergroup."""
    msg = update.effective_message
    if msg.left_chat_member and msg.left_chat_member.id == context.bot.id:
        return  # "X removed the bot": handled by bot_status, mustn't reactivate the group
    db.save_chat(msg.chat_id, msg.chat.title)
    if msg.migrate_to_chat_id:
        db.migrate_chat(msg.chat_id, msg.migrate_to_chat_id)


async def bot_status(update, context):
    """The bot was added to, promoted/demoted in, or removed from a group."""
    m = update.my_chat_member
    if m.chat.type == "private":
        return
    status, was_in = m.new_chat_member.status, m.old_chat_member.status not in GONE
    if status in GONE:
        count = len(db.open_tasks(m.chat.id))
        db.set_active(m.chat.id, False)
        text = (f"⚠️ {esc(full_name(m.from_user))} removed me from <b>{esc(m.chat.title)}</b>. Its {count} open task(s) are paused "
                "and hidden until I'm added back.")
        for user_id in {m.from_user.id, *db.task_creators(m.chat.id)}:
            try:
                await context.bot.send_message(user_id, text, parse_mode=HTML)
            except TelegramError:
                pass
        return
    db.save_chat(m.chat.id, m.chat.title)  # also reactivates a paused group
    if not was_in:
        await context.bot.send_message(m.chat.id, WELCOME + ("" if status == ChatMemberStatus.ADMINISTRATOR else "\n\n" + NEED_ADMIN))
    elif status != ChatMemberStatus.ADMINISTRATOR:
        await context.bot.send_message(m.chat.id, NEED_ADMIN)


async def member_update(update, context):
    """Someone's membership changed (only received while the bot is an admin)."""
    m = update.chat_member
    if m.new_chat_member.status in GONE and m.old_chat_member.status not in GONE:
        await member_left(context.bot, m.chat.id, m.new_chat_member.user.id)


async def group_tasks(update, context):
    """/tasks in a group: its open tasks, with ✅ buttons."""
    tasks = db.open_tasks(update.effective_chat.id)
    if not tasks:
        return await update.message.reply_text("No open tasks in this group 🎉")
    await update.message.reply_text(
        "📋 <b>Open tasks</b>\n" + "\n".join(f"• <b>#{t['id']} {esc(t['title'])}</b> · {pretty(t['due'])} · {progress(t)}" for t in tasks),
        parse_mode=HTML, reply_markup=kb(*[[(f"✅ #{t['id']} {t['title'][:40]}", f"d:{t['id']}")] for t in tasks]))


async def group_done(update, context):
    """/done in a group: the sender's open tasks of this group, with ✅ buttons."""
    mine = [t for t in user_tasks(update.effective_user.id)[0] if t["chat_id"] == update.effective_chat.id]
    if not mine:
        return await update.message.reply_text(f"{update.effective_user.first_name}, you have no open tasks here 🎉")
    await update.message.reply_text(f"{update.effective_user.first_name}, which one did you finish?",
                                    reply_markup=kb(*[[(f"✅ #{t['id']} {t['title'][:40]}", f"d:{t['id']}")] for t in mine]))


async def group_help(update, context):
    await update.message.reply_text(HELP, parse_mode=HTML)


async def team(update, context):
    """/team_add and /team_remove <team> @user … (or as a reply to the person's message)."""
    msg = update.message
    if not await is_admin(context.bot, msg.chat_id, msg.from_user.id):
        return await msg.reply_text("Only group admins can manage teams.")
    if not context.args:
        return await msg.reply_text("Usage: /team_add <team> @user … or /team_remove <team> @user … (or reply to someone's message "
                                    "with it). Admins can also manage teams in private with /teams.")
    users = [e.user for e in msg.entities if e.type == MessageEntityType.TEXT_MENTION]
    if msg.reply_to_message and msg.reply_to_message.from_user:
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


async def redirect(update, context):
    """A private command typed in a group: answer it in the sender's private chat (with this group chosen, for its admins)."""
    name = update.message.text.split()[0][1:].split("@")[0].lower()
    chat = str(update.effective_chat.id)
    try:
        if name in FOR_THIS_GROUP and await is_admin(context.bot, update.effective_chat.id, update.effective_user.id):
            await COMMANDS[name](update, context, chat=chat)
        else:
            await COMMANDS.get(name, start)(update, context)
    except Forbidden:
        await update.message.reply_text("I can't message you privately yet: tap below and press Start.",
                                        reply_markup=kb([Btn("💬 Open the bot", url=deeplink(context.bot, name))]))
