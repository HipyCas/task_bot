"""
Admin command handlers for the Task Bot.

All commands in this module require the caller to be listed in ADMIN_IDS
(see bot/utils.py) and are designed to work in private chats.

Task-creation conversation states
──────────────────────────────────
  GROUP_SELECT – (only shown when admin manages multiple groups) pick the target group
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

from bot.utils import _h, format_task_html, format_task_short, is_admin
from db.database import (
    add_group_member,
    create_entity,
    create_task,
    delete_entity,
    get_admin_groups,
    get_all_entities,
    get_all_entities_for_groups,
    get_all_tasks,
    get_all_tasks_for_groups,
    get_entity,
    get_entity_by_name,
    get_entity_members,
    get_group,
    get_group_members,
    get_task,
    get_task_completion_status,
    get_user_by_username,
    register_group,
    remove_group_member,
    remove_user_entity,
    set_task_message_id,
    set_user_entity,
    upsert_user,
)

logger = logging.getLogger(__name__)

# ── Conversation states ───────────────────────────────────────────────────────
GROUP_SELECT, TITLE, DESCRIPTION, DEADLINE, TARGET_TYPE, ENTITY_PICK = range(6)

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


def _resolve_group(context: CallbackContext, admin_id: int):
    """
    Return the active group_chat_id for this admin session.

    Resolution order:
      1. Explicit selection stored in context.user_data["active_group_chat_id"]
      2. Auto-resolve when the admin manages exactly one group
      3. None – caller should prompt the admin to run /selectgroup
    """
    if context.user_data.get("active_group_chat_id"):
        return context.user_data["active_group_chat_id"]
    groups = get_admin_groups(admin_id)
    if len(groups) == 1:
        return groups[0]["chat_id"]
    return None


# ── /start (admin) ────────────────────────────────────────────────────────────

async def admin_start(update: Update, context: CallbackContext) -> None:
    admin_id = update.effective_user.id
    groups = get_admin_groups(admin_id)
    if groups:
        group_lines = "\n".join(
            f"  • <b>{_h(g.get('chat_name', str(g['chat_id'])))}</b> "
            f"(<code>{g['chat_id']}</code>)"
            for g in groups
        )
    else:
        group_lines = "  <i>none — run /setgroup in a group first</i>"

    await update.message.reply_text(
        f"👋 Hello, admin!\n\n"
        f"<b>Your groups:</b>\n{group_lines}\n\n"
        f"<b>Commands:</b>\n"
        f"/newtask — create a new task\n"
        f"/tasks — list tasks\n"
        f"/taskstatus &lt;task_id&gt; — completion status\n"
        f"/selectgroup — set active group (needed when managing multiple)\n"
        f"/addentity &lt;name&gt; — create an entity in the active group\n"
        f"/delentity &lt;name&gt; — delete an entity from the active group\n"
        f"/addmember @username &lt;entity&gt; — assign user to entity\n"
        f"/addgroupmember @username — add user to active group member list\n"
        f"/removemember @username — remove user from their entity\n"
        f"/removegroupmember @username — remove user from the active group\n"
        f"/entities — list entities and their members\n"
        f"/setgroup — (run in a group) register it as a managed group",
        parse_mode=ParseMode.HTML,
    )


# ── /setgroup ─────────────────────────────────────────────────────────────────

async def set_group(update: Update, context: CallbackContext) -> None:
    """Register the current group chat as a managed group (run by admin in the group)."""
    if update.effective_chat.type not in ("group", "supergroup"):
        await update.message.reply_text("❗ Run this command inside the target group.")
        return
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admins only.")
        return

    chat_id = update.effective_chat.id
    chat_name = update.effective_chat.title or str(chat_id)
    admin_id = update.effective_user.id

    register_group(chat_id, chat_name, admin_id)
    await update.message.reply_text(
        f"✅ Group <b>{_h(chat_name)}</b> registered. "
        f"ID: <code>{chat_id}</code>",
        parse_mode=ParseMode.HTML,
    )


# ── /selectgroup ──────────────────────────────────────────────────────────────

async def select_group_start(update: Update, context: CallbackContext) -> None:
    """Set the active group for admin commands in this DM session."""
    if not await _admin_only(update):
        return
    if not await _private_only(update):
        return

    groups = get_admin_groups(update.effective_user.id)
    if not groups:
        await update.message.reply_text(
            "⚠️ You don't manage any groups yet. Run /setgroup inside a group first."
        )
        return

    if len(groups) == 1:
        context.user_data["active_group_chat_id"] = groups[0]["chat_id"]
        name = groups[0].get("chat_name", str(groups[0]["chat_id"]))
        await update.message.reply_text(
            f"✅ Active group set to <b>{_h(name)}</b>.", parse_mode=ParseMode.HTML
        )
        return

    buttons = [
        [
            InlineKeyboardButton(
                g.get("chat_name", str(g["chat_id"])),
                callback_data=f"selgroup:{g['chat_id']}",
            )
        ]
        for g in groups
    ]
    await update.message.reply_text(
        "Select your active group:",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


async def select_group_callback(update: Update, context: CallbackContext) -> None:
    """Callback handler for the /selectgroup inline keyboard."""
    query = update.callback_query
    await query.answer()

    try:
        chat_id = int(query.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("❌ Invalid selection.")
        return

    group = get_group(chat_id)
    if not group:
        await query.edit_message_text("❌ Group not found.")
        return

    context.user_data["active_group_chat_id"] = chat_id
    name = group.get("chat_name", str(chat_id))
    await query.edit_message_text(
        f"✅ Active group set to <b>{_h(name)}</b>.", parse_mode=ParseMode.HTML
    )


# ── /newtask conversation ─────────────────────────────────────────────────────

async def newtask_start(update: Update, context: CallbackContext) -> int:
    if not await _admin_only(update):
        return ConversationHandler.END
    if not await _private_only(update):
        return ConversationHandler.END

    groups = get_admin_groups(update.effective_user.id)
    if not groups:
        await update.message.reply_text(
            "⚠️ You don't manage any groups yet. Run /setgroup in a group first."
        )
        return ConversationHandler.END

    context.user_data.clear()

    if len(groups) == 1:
        context.user_data["group_chat_id"] = groups[0]["chat_id"]
        context.user_data["group_chat_name"] = groups[0].get(
            "chat_name", str(groups[0]["chat_id"])
        )
        await update.message.reply_text(
            "📝 <b>New Task</b>\n\nEnter the task <b>title</b>:",
            parse_mode=ParseMode.HTML,
        )
        return TITLE

    # Multiple groups – show a picker
    buttons = [
        [
            InlineKeyboardButton(
                g.get("chat_name", str(g["chat_id"])),
                callback_data=f"nt_group:{g['chat_id']}",
            )
        ]
        for g in groups
    ]
    await update.message.reply_text(
        "📝 <b>New Task</b>\n\nSelect the group for this task:",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.HTML,
    )
    return GROUP_SELECT


async def newtask_group_select(update: Update, context: CallbackContext) -> int:
    """Callback: admin picks the group for the new task."""
    query = update.callback_query
    await query.answer()

    try:
        chat_id = int(query.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await query.edit_message_text("❌ Invalid selection. Conversation cancelled.")
        return ConversationHandler.END

    group = get_group(chat_id)
    if not group:
        await query.edit_message_text("❌ Group not found. Conversation cancelled.")
        return ConversationHandler.END

    context.user_data["group_chat_id"] = chat_id
    context.user_data["group_chat_name"] = group.get("chat_name", str(chat_id))
    await query.edit_message_text(
        "📝 <b>New Task</b>\n\nEnter the task <b>title</b>:",
        parse_mode=ParseMode.HTML,
    )
    return TITLE


async def newtask_title(update: Update, context: CallbackContext) -> int:
    context.user_data["title"] = update.message.text.strip()
    await update.message.reply_text(
        "Enter a short <b>description</b> for the task:", parse_mode=ParseMode.HTML
    )
    return DESCRIPTION


async def newtask_description(update: Update, context: CallbackContext) -> int:
    context.user_data["description"] = update.message.text.strip()
    await update.message.reply_text(
        "Enter the <b>deadline</b> in UTC:\n"
        "<code>YYYY-MM-DD</code> or <code>YYYY-MM-DD HH:MM</code>",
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

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🏢 Assign to an Entity", callback_data="nt_target:entity"
                ),
                InlineKeyboardButton(
                    "👥 Assign to All Group Members", callback_data="nt_target:individual"
                ),
            ]
        ]
    )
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

    # Entity path – show entities scoped to the selected group
    group_chat_id = context.user_data.get("group_chat_id")
    entities = get_all_entities(group_chat_id)
    if not entities:
        await query.edit_message_text(
            "⚠️ No entities found for this group. Create one with /addentity first."
        )
        return ConversationHandler.END

    buttons = [
        [InlineKeyboardButton(e["name"], callback_data=f"nt_entity:{e['name']}")]
        for e in entities
    ]
    await query.edit_message_text(
        "Select the entity:", reply_markup=InlineKeyboardMarkup(buttons)
    )
    return ENTITY_PICK


async def newtask_entity_pick(update: Update, context: CallbackContext) -> int:
    query = update.callback_query
    await query.answer()

    entity_name = query.data.split(":", 1)[1]
    group_chat_id = context.user_data.get("group_chat_id")
    entity = get_entity_by_name(entity_name, group_chat_id)
    if not entity:
        await query.edit_message_text("❌ Entity not found. Conversation cancelled.")
        return ConversationHandler.END
    context.user_data["target_entity_id"] = entity["_id"]
    return await _finish_newtask(query, context)


async def _finish_newtask(query_or_message, context: CallbackContext) -> int:
    """Create the task and post it to the group."""
    ud = context.user_data
    target_type = ud["target_type"]
    group_chat_id = ud["group_chat_id"]

    target_user_ids = None
    if target_type == "individual":
        members = get_group_members(group_chat_id)
        target_user_ids = [m["telegram_id"] for m in members]

    task = create_task(
        title=ud["title"],
        description=ud["description"],
        deadline=ud["deadline"],
        target_type=target_type,
        created_by=query_or_message.from_user.id,
        group_chat_id=group_chat_id,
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
        # query_or_message is a CallbackQuery in the normal flow; guard for safety
        if hasattr(query_or_message, "edit_message_text"):
            await query_or_message.edit_message_text(success_text, parse_mode=ParseMode.HTML)
        else:
            await query_or_message.reply_text(success_text, parse_mode=ParseMode.HTML)
    except Exception as exc:
        logger.error("Failed to notify admin after task creation: %s", exc)

    # Post to the group
    try:
        msg = await context.bot.send_message(
            chat_id=group_chat_id,
            text=f"📋 <b>NEW TASK</b>\n\n{task_text}",
            parse_mode=ParseMode.HTML,
        )
        set_task_message_id(task["_id"], msg.message_id)
        logger.info("Task %s posted to group %s", task["_id"], group_chat_id)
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

    admin_id = update.effective_user.id
    group_chat_id = _resolve_group(context, admin_id)
    if group_chat_id is not None:
        tasks = get_all_tasks(group_chat_id)
    else:
        # Admin manages multiple groups — show tasks across all their groups
        admin_groups = get_admin_groups(admin_id)
        group_ids = [g["chat_id"] for g in admin_groups]
        tasks = get_all_tasks_for_groups(group_ids)

    if not tasks:
        await update.message.reply_text("No tasks found.")
        return

    lines = ["<b>Tasks</b>\n"]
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
        await update.message.reply_text("❌ Task not found or invalid ID.")
        return

    # Authorization: task must belong to one of this admin's groups
    task = status["task"]
    admin_groups = get_admin_groups(update.effective_user.id)
    allowed_group_ids = {g["chat_id"] for g in admin_groups}
    if task.get("group_chat_id") not in allowed_group_ids:
        await update.message.reply_text("⛔ You don't have access to this task.")
        return

    entity_name = None
    if task.get("target_entity_id"):
        ent = get_entity(task["target_entity_id"])
        entity_name = ent["name"] if ent else None

    completed_list = (
        "\n".join(f"  ✅ {_h(n)}" for n in status["completed"]) or "  <i>none yet</i>"
    )
    pending_list = (
        "\n".join(f"  ⏳ {_h(n)}" for n in status["pending"]) or "  <i>all done</i>"
    )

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

    group_chat_id = _resolve_group(context, update.effective_user.id)
    if group_chat_id is None:
        await update.message.reply_text(
            "⚠️ You manage multiple groups. Run /selectgroup first to choose an active group."
        )
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /addentity <name>")
        return

    name = " ".join(args)
    result = create_entity(name, group_chat_id)
    if result["ok"]:
        await update.message.reply_text(
            f"✅ Entity <b>{_h(name)}</b> created.", parse_mode=ParseMode.HTML
        )
    else:
        await update.message.reply_text(
            f"❌ Error: {_h(result['error'])}", parse_mode=ParseMode.HTML
        )


# ── /delentity ────────────────────────────────────────────────────────────────

async def del_entity(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    group_chat_id = _resolve_group(context, update.effective_user.id)
    if group_chat_id is None:
        await update.message.reply_text(
            "⚠️ You manage multiple groups. Run /selectgroup first to choose an active group."
        )
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /delentity <name>")
        return

    name = " ".join(args)
    entity = get_entity_by_name(name, group_chat_id)
    if not entity:
        await update.message.reply_text(
            f"❌ Entity <b>{_h(name)}</b> not found.", parse_mode=ParseMode.HTML
        )
        return

    delete_entity(entity["_id"])
    await update.message.reply_text(
        f"✅ Entity <b>{_h(name)}</b> deleted.", parse_mode=ParseMode.HTML
    )


# ── /addmember ────────────────────────────────────────────────────────────────

async def add_member(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    group_chat_id = _resolve_group(context, update.effective_user.id)
    if group_chat_id is None:
        await update.message.reply_text(
            "⚠️ You manage multiple groups. Run /selectgroup first to choose an active group."
        )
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

    ok = set_user_entity(user["telegram_id"], entity_name, group_chat_id)
    if not ok:
        await update.message.reply_text(
            f"❌ Entity <b>{_h(entity_name)}</b> not found in this group.",
            parse_mode=ParseMode.HTML,
        )
        return

    await update.message.reply_text(
        f"✅ {_h(user['first_name'])} added to <b>{_h(entity_name)}</b>.",
        parse_mode=ParseMode.HTML,
    )


# ── /addgroupmember ───────────────────────────────────────────────────────────

async def add_group_member_cmd(update: Update, context: CallbackContext) -> None:
    """Add a registered user to the active group's member list (for individual tasks)."""
    if not await _admin_only(update):
        return

    group_chat_id = _resolve_group(context, update.effective_user.id)
    if group_chat_id is None:
        await update.message.reply_text(
            "⚠️ You manage multiple groups. Run /selectgroup first to choose an active group."
        )
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /addgroupmember @username")
        return

    user = get_user_by_username(args[0])
    if not user:
        await update.message.reply_text(
            f"❌ User <code>{_h(args[0])}</code> not found. "
            "They must send /start to the bot first.",
            parse_mode=ParseMode.HTML,
        )
        return

    add_group_member(group_chat_id, user["telegram_id"])
    await update.message.reply_text(
        f"✅ {_h(user['first_name'])} added to the group member list.",
        parse_mode=ParseMode.HTML,
    )


# ── /removemember ─────────────────────────────────────────────────────────────

async def remove_member(update: Update, context: CallbackContext) -> None:
    """Remove a user from their entity (they remain a group member)."""
    if not await _admin_only(update):
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /removemember @username")
        return

    user = get_user_by_username(args[0])
    if not user:
        await update.message.reply_text(
            f"❌ User not found: <code>{_h(args[0])}</code>", parse_mode=ParseMode.HTML
        )
        return

    remove_user_entity(user["telegram_id"])
    await update.message.reply_text(
        f"✅ {_h(user['first_name'])} removed from their entity.", parse_mode=ParseMode.HTML
    )


# ── /removegroupmember ────────────────────────────────────────────────────────

async def remove_group_member_cmd(update: Update, context: CallbackContext) -> None:
    """Remove a user from the active group's member list entirely."""
    if not await _admin_only(update):
        return

    group_chat_id = _resolve_group(context, update.effective_user.id)
    if group_chat_id is None:
        await update.message.reply_text(
            "⚠️ You manage multiple groups. Run /selectgroup first to choose an active group."
        )
        return

    args = context.args
    if not args:
        await update.message.reply_text("Usage: /removegroupmember @username")
        return

    user = get_user_by_username(args[0])
    if not user:
        await update.message.reply_text(
            f"❌ User not found: <code>{_h(args[0])}</code>", parse_mode=ParseMode.HTML
        )
        return

    remove_group_member(group_chat_id, user["telegram_id"])
    await update.message.reply_text(
        f"✅ {_h(user['first_name'])} removed from the group member list.",
        parse_mode=ParseMode.HTML,
    )


# ── /entities ─────────────────────────────────────────────────────────────────

async def list_entities(update: Update, context: CallbackContext) -> None:
    if not await _admin_only(update):
        return

    admin_id = update.effective_user.id
    group_chat_id = _resolve_group(context, admin_id)
    if group_chat_id is not None:
        entities = get_all_entities(group_chat_id)
    else:
        # Admin manages multiple groups — show entities across all their groups
        admin_groups = get_admin_groups(admin_id)
        group_ids = [g["chat_id"] for g in admin_groups]
        entities = get_all_entities_for_groups(group_ids)

    if not entities:
        await update.message.reply_text("No entities found. Create one with /addentity.")
        return

    lines = ["<b>Entities</b>\n"]
    for ent in entities:
        members = get_entity_members(ent["_id"])
        member_names = (
            ", ".join(_h(m.get("first_name", "?")) for m in members)
            or "<i>no members</i>"
        )
        lines.append(f"• <b>{_h(ent['name'])}</b>: {member_names}")

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
