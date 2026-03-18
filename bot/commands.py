"""
Admin command handlers for the Task Bot.

All commands in this module require the caller to be listed in ADMIN_IDS
(see bot/utils.py) and are designed to work in private chats.

Task-creation conversation states
──────────────────────────────────
  TITLE        – enter task title
  DESCRIPTION  – enter task description
  DEADLINE     – enter deadline as YYYY-MM-DD or YYYY-MM-DD HH:MM (UTC)
  TARGET_TYPE  – choose "entity" or "individual"
  ENTITY_PICK  – (entity path only) choose the entity name
"""

import logging
from datetime import datetime

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import CallbackContext, ConversationHandler

from bot.utils import ADMIN_IDS, _h, format_task_html, format_task_short, is_admin
from db.database import (
    create_entity,
    create_task,
    delete_entity,
    get_all_entities,
    get_all_tasks,
    get_active_tasks,
    get_entity,
    get_entity_by_name,
    get_entity_members,
    get_group_chat_id,
    get_task,
    get_task_completion_status,
    get_user_by_username,
    set_task_message_id,
    set_user_entity,
    remove_user_entity,
    get_all_users,
)

logger = logging.getLogger(__name__)

# ── Conversation states ────────────────────────────────────────────────────────
TITLE, DESCRIPTION, DEADLINE, TARGET_TYPE, ENTITY_PICK = range(5)

_DATE_FMTS = ("%Y-%m-%d %H:%M", "%Y-%m-%d")


def _parse_deadline(text: str):
    for fmt in _DATE_FMTS:
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            continue
    return None


async def _admin_only(update: Update) -> bool:
    """Send an error and return False if caller is not an admin."""
    uid = update.effective_user.id
    if not is_admin(uid):
        await update.message.reply_text("⛔ This command is for admins only.")
        return False
    return True


async def _private_only(update: Update) -> bool:
    """Send an error and return False if not a private chat."""
    if update.effective_chat.type != "private":
        await update.message.reply_text("💬 Please use this command in a private chat with me.")
        return False
    return True


# ── /start (admin) ─────────────────────────────────────────────────────────────

async def admin_start(update: Update, context: CallbackContext) -> None:
    uid = update.effective_user.id
    group_id = get_group_chat_id()
    group_str = f"<code>{group_id}</code>" if group_id else "<i>not set</i>"
    await update.message.reply_text(
        f"👋 Hello, admin!\n\n"
        f"Configured group: {group_str}\n\n"
        f"<b>Commands:</b>\n"
        f"/newtask — create a new task\n"
        f"/tasks — list all tasks\n"
        f"/taskstatus &lt;task_id&gt; — completion status\n"
        f"/addentity &lt;name&gt; — create an entity\n"
        f"/delentity &lt;name&gt; — delete an entity\n"
        f"/addmember @username &lt;entity&gt; — assign user to entity\n"
        f"/removemember @username — remove user from entity\n"
        f"/entities — list entities and members\n"
        f"/setgroup — (run in group) register the group chat",
        parse_mode=ParseMode.HTML,
    )


# ── /setgroup ─────────────────────────────────────────────────────────────────

async def set_group(update: Update, context: CallbackContext) -> None:
    """Register the current group chat as the target group (run by admin in the group)."""
    if update.effective_chat.type not in ("group", "supergroup"):
        await update.message.reply_text("❗ Run this command inside the target group.")
        return
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admins only.")
        return
    from db.database import set_group_chat_id
    set_group_chat_id(update.effective_chat.id)
    await update.message.reply_text(
        f"✅ Group registered: <code>{update.effective_chat.id}</code>",
        parse_mode=ParseMode.HTML,
    )


# ── /newtask conversation ─────────────────────────────────────────────────────

async def newtask_start(update: Update, context: CallbackContext) -> int:
    if not await _admin_only(update):
        return ConversationHandler.END
    if not await _private_only(update):
        return ConversationHandler.END

    group_id = get_group_chat_id()
    if not group_id:
        await update.message.reply_text(
            "⚠️ No group is configured yet. Ask an admin to run /setgroup in the target group first."
        )
        return ConversationHandler.END

    context.user_data.clear()
    await update.message.reply_text("📝 <b>New Task</b>\n\nEnter the task <b>title</b>:", parse_mode=ParseMode.HTML)
    return TITLE


async def newtask_title(update: Update, context: CallbackContext) -> int:
    context.user_data["title"] = update.message.text.strip()
    await update.message.reply_text("Enter a short <b>description</b> for the task:", parse_mode=ParseMode.HTML)
    return DESCRIPTION


async def newtask_description(update: Update, context: CallbackContext) -> int:
    context.user_data["description"] = update.message.text.strip()
    await update.message.reply_text(
        "Enter the <b>deadline</b> in UTC:\n<code>YYYY-MM-DD</code> or <code>YYYY-MM-DD HH:MM</code>",
        parse_mode=ParseMode.HTML,
    )
    return DEADLINE


async def newtask_deadline(update: Update, context: CallbackContext) -> int:
    deadline = _parse_deadline(update.message.text)
    if not deadline:
        await update.message.reply_text(
            "❌ Invalid format. Use <code>YYYY-MM-DD</code> or <code>YYYY-MM-DD HH:MM</code>.",
            parse_mode=ParseMode.HTML,
        )
        return DEADLINE
    if deadline < datetime.utcnow():
        await update.message.reply_text("❌ Deadline is in the past. Please enter a future date.")
        return DEADLINE
    context.user_data["deadline"] = deadline

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🏢 Assign to an Entity", callback_data="nt_target:entity"),
            InlineKeyboardButton("👥 Assign to All Members", callback_data="nt_target:individual"),
        ]
    ])
    await update.message.reply_text(
        "Who should complete this task?", reply_markup=keyboard
    )
    return TARGET_TYPE


async def newtask_target_type(update: Update, context: CallbackContext) -> int:
    query = update.callback_query
    await query.answer()

    target = query.data.split(":")[1]
    context.user_data["target_type"] = target

    if target == "individual":
        return await _finish_newtask(query, context)

    # entity path – show entity list
    entities = get_all_entities()
    if not entities:
        await query.edit_message_text("⚠️ No entities found. Create one with /addentity first.")
        return ConversationHandler.END

    buttons = [
        [InlineKeyboardButton(e["name"], callback_data=f"nt_entity:{e['name']}")]
        for e in entities
    ]
    await query.edit_message_text("Select the entity:", reply_markup=InlineKeyboardMarkup(buttons))
    return ENTITY_PICK


async def newtask_entity_pick(update: Update, context: CallbackContext) -> int:
    query = update.callback_query
    await query.answer()

    entity_name = query.data.split(":", 1)[1]
    entity = get_entity_by_name(entity_name)
    if not entity:
        await query.edit_message_text("❌ Entity not found. Conversation cancelled.")
        return ConversationHandler.END
    context.user_data["target_entity_id"] = entity["_id"]
    return await _finish_newtask(query, context)


async def _finish_newtask(query_or_message, context: CallbackContext) -> int:
    """Create the task and post it to the group."""
    ud = context.user_data
    target_type = ud["target_type"]

    target_user_ids = None
    if target_type == "individual":
        target_user_ids = [u["telegram_id"] for u in get_all_users()]

    task = create_task(
        title=ud["title"],
        description=ud["description"],
        deadline=ud["deadline"],
        target_type=target_type,
        created_by=query_or_message.from_user.id,
        target_entity_id=ud.get("target_entity_id"),
        target_user_ids=target_user_ids,
    )

    entity_name = None
    if task.get("target_entity_id"):
        ent = get_entity(task["target_entity_id"])
        entity_name = ent["name"] if ent else None

    task_text = format_task_html(task, entity_name)
    success_text = f"✅ Task created!\n\n{task_text}"

    try:
    try:
        await query_or_message.edit_message_text(success_text, parse_mode=ParseMode.HTML)
    except Exception as exc:
        logger.error("Failed to edit message text after task creation: %s", exc)

    # Post to group
    group_id = task.get("group_chat_id")
    if group_id:
        try:
            msg = await context.bot.send_message(
                chat_id=group_id,
                text=f"📋 <b>NEW TASK</b>\n\n{task_text}",
                parse_mode=ParseMode.HTML,
            )
            set_task_message_id(task["_id"], msg.message_id)
            logger.info("Task %s posted to group %s", task["_id"], group_id)
        except Exception as exc:
            logger.error("Could not post task to group: %s", exc)

    context.user_data.clear()
    return ConversationHandler.END


async def newtask_cancel(update: Update, context: CallbackContext) -> int:
    context.user_data.clear()
    await update.message.reply_text("❌ Task creation cancelled.")
    return ConversationHandler.END


# ── /tasks ────────────────────────────────────────────────────────────────────

async def list_tasks(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    tasks = get_all_tasks()
    if not tasks:
        await update.message.reply_text("No tasks found.")
        return

    lines = ["<b>All Tasks</b>\n"]
    for i, t in enumerate(tasks, 1):
        lines.append(format_task_short(i, t))

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


# ── /taskstatus ───────────────────────────────────────────────────────────────

async def task_status(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /taskstatus <task_id>")
        return

    status = get_task_completion_status(args[0])
    if not status:
        await update.message.reply_text("❌ Task not found.")
        return

    task = status["task"]
    entity_name = None
    if task.get("target_entity_id"):
        ent = get_entity(task["target_entity_id"])
        entity_name = ent["name"] if ent else None

    completed_list = "\n".join(f"  ✅ {_h(n)}" for n in status["completed"]) or "  <i>none yet</i>"
    pending_list = "\n".join(f"  ⏳ {_h(n)}" for n in status["pending"]) or "  <i>all done</i>"

    text = (
        f"{format_task_html(task, entity_name)}\n\n"
        f"<b>Completed:</b>\n{completed_list}\n\n"
        f"<b>Pending:</b>\n{pending_list}"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


# ── /addentity ────────────────────────────────────────────────────────────────

async def add_entity(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /addentity <name>")
        return

    name = " ".join(args)
    result = create_entity(name)
    if result["ok"]:
        await update.message.reply_text(f"✅ Entity <b>{_h(name)}</b> created.", parse_mode=ParseMode.HTML)
    else:
        await update.message.reply_text(f"❌ Error: {_h(result['error'])}", parse_mode=ParseMode.HTML)


# ── /delentity ────────────────────────────────────────────────────────────────

async def del_entity(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /delentity <name>")
        return

    name = " ".join(args)
    entity = get_entity_by_name(name)
    if not entity:
        await update.message.reply_text(f"❌ Entity <b>{_h(name)}</b> not found.", parse_mode=ParseMode.HTML)
        return

    delete_entity(entity["_id"])
    await update.message.reply_text(f"✅ Entity <b>{_h(name)}</b> deleted.", parse_mode=ParseMode.HTML)


# ── /addmember ────────────────────────────────────────────────────────────────

async def add_member(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    args = context.args
    if len(args) < 2:
        await update.message.reply_text("Usage: /addmember @username <entity_name>")
        return

    username = args[0]
    entity_name = " ".join(args[1:])

    user = get_user_by_username(username)
    if not user:
        await update.message.reply_text(
            f"❌ User <code>{_h(username)}</code> not found. "
            "They must send /start to the bot first.",
            parse_mode=ParseMode.HTML,
        )
        return

    ok = set_user_entity(user["telegram_id"], entity_name)
    if not ok:
        await update.message.reply_text(
            f"❌ Entity <b>{_h(entity_name)}</b> not found.", parse_mode=ParseMode.HTML
        )
        return

    await update.message.reply_text(
        f"✅ {_h(user['first_name'])} added to <b>{_h(entity_name)}</b>.",
        parse_mode=ParseMode.HTML,
    )


# ── /removemember ─────────────────────────────────────────────────────────────

async def remove_member(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /removemember @username")
        return

    user = get_user_by_username(args[0])
    if not user:
        await update.message.reply_text(f"❌ User not found: <code>{_h(args[0])}</code>", parse_mode=ParseMode.HTML)
        return

    remove_user_entity(user["telegram_id"])
    await update.message.reply_text(
        f"✅ {_h(user['first_name'])} removed from their entity.", parse_mode=ParseMode.HTML
    )


# ── /entities ─────────────────────────────────────────────────────────────────

async def list_entities(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    entities = get_all_entities()
    if not entities:
        await update.message.reply_text("No entities found. Create one with /addentity.")
        return

    lines = ["<b>Entities</b>\n"]
    for ent in entities:
        members = get_entity_members(ent["_id"])
        member_names = ", ".join(_h(m.get("first_name", "?")) for m in members) or "<i>no members</i>"
        lines.append(f"• <b>{_h(ent['name'])}</b>: {member_names}")

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

