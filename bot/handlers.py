"""
Application factory and handler registration for the Task Bot.

User-facing handlers (private chat):
  /start   – register the user and show available commands
  /mytasks – list pending tasks for the current user
  /complete – show inline keyboard to mark a task as done

Admin handlers (private chat):
  /start        – admin welcome + commands list (if user is admin)
  /newtask      – start task-creation conversation
  /tasks        – list all tasks
  /taskstatus   – show completion status
  /addentity    – create entity
  /delentity    – delete entity
  /addmember    – assign user to entity
  /removemember – remove user from entity
  /entities     – list entities and members

Group handler:
  /setgroup – register the group chat

Callback query:
  complete_task:<task_id>  – mark task as completed
"""

import logging

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ConversationHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from bot.commands import (
    TITLE, DESCRIPTION, DEADLINE, TARGET_TYPE, ENTITY_PICK,
    admin_start,
    set_group,
    newtask_start, newtask_title, newtask_description, newtask_deadline,
    newtask_target_type, newtask_entity_pick, newtask_cancel,
    list_tasks,
    task_status,
    add_entity, del_entity,
    add_member, remove_member,
    list_entities,
)
from bot.scheduler import send_reminders
from bot.utils import _h, format_task_html, format_task_short, is_admin, mention_html
from db.database import (
    get_entity,
    get_task,
    get_user_pending_tasks,
    mark_task_complete,
    set_group_chat_id,
    upsert_user,
)

logger = logging.getLogger(__name__)

# ── /start ────────────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    upsert_user(user.id, user.username, user.first_name)

    if is_admin(user.id):
        await admin_start(update, context)
        return

    await update.message.reply_text(
        f"👋 Hello, <b>{_h(user.first_name)}</b>!\n\n"
        "I'll send you reminders about your tasks and let you mark them as done.\n\n"
        "<b>Commands:</b>\n"
        "/mytasks — see your pending tasks\n"
        "/complete — mark a task as done",
        parse_mode=ParseMode.HTML,
    )


# ── /mytasks ──────────────────────────────────────────────────────────────────

async def my_tasks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    upsert_user(user.id, user.username, user.first_name)

    pending = get_user_pending_tasks(user.id)
    if not pending:
        await update.message.reply_text("🎉 You have no pending tasks!")
        return

    lines = ["<b>Your pending tasks:</b>\n"]
    for i, t in enumerate(pending, 1):
        lines.append(format_task_short(i, t))

    lines.append("\nUse /complete to mark a task as done.")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


# ── /complete – inline keyboard ───────────────────────────────────────────────

async def complete_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    upsert_user(user.id, user.username, user.first_name)

    pending = get_user_pending_tasks(user.id)
    if not pending:
        await update.message.reply_text("🎉 You have no pending tasks to complete!")
        return

    buttons = []
    for task in pending:
        deadline_str = task["deadline"].strftime("%Y-%m-%d")
        label = f"✅ {task['title']} (due {deadline_str})"
        buttons.append([InlineKeyboardButton(label, callback_data=f"complete_task:{task['_id']}")])

    await update.message.reply_text(
        "Select a task to mark as <b>complete</b>:",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.HTML,
    )


async def complete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the inline button press from /complete."""
    query = update.callback_query
    await query.answer()

    user = query.from_user
    upsert_user(user.id, user.username, user.first_name)

    task_id = query.data.split(":", 1)[1]

    success, reason, fully_done = mark_task_complete(task_id, user.id)
    if not success:
        await query.edit_message_text(f"❌ Could not complete task: {_h(reason)}", parse_mode=ParseMode.HTML)
        return

    task = get_task(task_id)
    entity_name = None
    if task and task.get("target_entity_id"):
        ent = get_entity(task["target_entity_id"])
        entity_name = ent["name"] if ent else None

    await query.edit_message_text(
        f"✅ Task <b>{_h(task['title'])}</b> marked as complete!", parse_mode=ParseMode.HTML
    )

    # Notify the group
    group_id = task.get("group_chat_id")
    if group_id:
        if fully_done:
            notification = (
                f"🎉 Task <b>{_h(task['title'])}</b> has been fully completed!\n"
                f"Completed by: {mention_html({'telegram_id': user.id, 'first_name': user.first_name})}"
            )
        else:
            notification = (
                f"✅ {mention_html({'telegram_id': user.id, 'first_name': user.first_name})} "
                f"completed task <b>{_h(task['title'])}</b>."
            )
        try:
            await context.bot.send_message(
                chat_id=group_id, text=notification, parse_mode=ParseMode.HTML
            )
        except Exception as exc:
            logger.error("Could not notify group: %s", exc)


# ── Unknown message in private chat ───────────────────────────────────────────

async def unknown_private(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "I didn't understand that. Use /start to see available commands."
    )


# ── Application factory ───────────────────────────────────────────────────────

def create_application(token: str) -> Application:
    app = Application.builder().token(token).build()

    # ── Task creation conversation (admin, private only) ─────────────────────
    newtask_conv = ConversationHandler(
        entry_points=[CommandHandler("newtask", newtask_start, filters=filters.ChatType.PRIVATE)],
        states={
            TITLE:       [MessageHandler(filters.TEXT & ~filters.COMMAND, newtask_title)],
            DESCRIPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, newtask_description)],
            DEADLINE:    [MessageHandler(filters.TEXT & ~filters.COMMAND, newtask_deadline)],
            TARGET_TYPE: [CallbackQueryHandler(newtask_target_type, pattern=r"^nt_target:")],
            ENTITY_PICK: [CallbackQueryHandler(newtask_entity_pick, pattern=r"^nt_entity:")],
        },
        fallbacks=[CommandHandler("cancel", newtask_cancel)],
        per_message=False,
    )

    # ── Admin commands ────────────────────────────────────────────────────────
    app.add_handler(newtask_conv)
    app.add_handler(CommandHandler("tasks",        list_tasks,    filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("taskstatus",   task_status,   filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("addentity",    add_entity,    filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("delentity",    del_entity,    filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("addmember",    add_member,    filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("removemember", remove_member, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("entities",     list_entities, filters=filters.ChatType.PRIVATE))

    # ── Group command ─────────────────────────────────────────────────────────
    app.add_handler(CommandHandler("setgroup", set_group))

    # ── User commands (private) ───────────────────────────────────────────────
    app.add_handler(CommandHandler("start",    start,          filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("mytasks",  my_tasks,       filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("complete", complete_start, filters=filters.ChatType.PRIVATE))

    # ── Inline callback (complete button) ────────────────────────────────────
    app.add_handler(CallbackQueryHandler(complete_callback, pattern=r"^complete_task:"))

    # ── Catch-all for private chat text ──────────────────────────────────────
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, unknown_private))

    # ── Reminder job – runs every hour ───────────────────────────────────────
    job_queue = app.job_queue
    if job_queue:
        job_queue.run_repeating(send_reminders, interval=3600, first=60)
        logger.info("Reminder job scheduled (every 3600 s).")
    else:
        logger.warning("JobQueue not available – install python-telegram-bot[job-queue].")

    return app
