"""
Reminder scheduler for the Task Bot.

Registered as a repeating job in the JobQueue, this module checks once per hour
whether any active tasks are approaching their deadline and sends reminder
messages to the configured group chat with @mentions of people/entities that
have not yet completed the task.

Reminder thresholds (each fires at most once per task):
  "7d"  – 7 days before deadline
  "3d"  – 3 days before deadline
  "1d"  – 24 hours before deadline
  "2h"  – 2 hours before deadline
  "due" – deadline has arrived / passed (task marked expired)
"""

import logging
from datetime import datetime, timedelta

from telegram import Bot
from telegram.constants import ParseMode

from db.database import (
    expire_task,
    get_active_tasks,
    get_entity,
    get_entity_members,
    get_user,
    mark_reminder_sent,
)
from bot.utils import _h, mention_html, format_task_html

logger = logging.getLogger(__name__)

_REMINDER_WINDOW = timedelta(hours=1)

_THRESHOLDS: list[tuple[str, timedelta]] = [
    # Ordered smallest-to-largest so `time_left <= threshold` matches the most
    # specific (nearest) applicable label first when iterating.
    ("2h", timedelta(hours=2)),
    ("1d", timedelta(hours=24)),
    ("3d", timedelta(days=3)),
    ("7d", timedelta(days=7)),
]


def _build_mention_list(task: dict) -> str:
    """Return an HTML string of unresolved assignees to mention in reminder."""
    mentions = []

    if task["target_type"] == "individual":
        for uid in task.get("target_user_ids", []):
            if str(uid) not in task.get("completions", {}):
                user = get_user(uid)
                if user:
                    mentions.append(mention_html(user))
                else:
                    mentions.append(f"User {uid}")

    elif task["target_type"] == "entity":
        members = get_entity_members(task["target_entity_id"])
        # Mention all members since none of them completed yet (reminder only fires if not done)
        for m in members:
            mentions.append(mention_html(m))

    return ", ".join(mentions) if mentions else ""


async def send_reminders(context) -> None:
    """
    Called periodically by the JobQueue.
    Iterates active tasks and sends reminders when appropriate.
    """
    bot: Bot = context.bot
    now = datetime.utcnow()
    tasks = get_active_tasks()

    for task in tasks:
        group_chat_id = task.get("group_chat_id")
        if not group_chat_id:
            continue

        deadline: datetime = task["deadline"]
        reminders_sent: list = task.get("reminders_sent", [])
        time_left = deadline - now

        # ── Mark expired ──────────────────────────────────────────────────────
        if time_left.total_seconds() <= 0 and "due" not in reminders_sent:
            expire_task(task["_id"])
            entity_name = None
            if task.get("target_entity_id"):
                ent = get_entity(task["target_entity_id"])
                entity_name = ent["name"] if ent else None

            mention_str = _build_mention_list(task)
            text = (
                f"❌ <b>DEADLINE REACHED</b>\n"
                f"{format_task_html(task, entity_name)}"
            )
            if mention_str:
                text += f"\n\n📣 Still pending: {mention_str}"
            try:
                await bot.send_message(chat_id=group_chat_id, text=text, parse_mode=ParseMode.HTML)
                mark_reminder_sent(task["_id"], "due")
            except Exception as exc:
                logger.error("Failed to send deadline-reached message: %s", exc)
            continue

        # ── Threshold reminders ───────────────────────────────────────────────
        for label, threshold in _THRESHOLDS:
            if label in reminders_sent:
                continue
            # Fire once when we are at or past the threshold but before expiry.
            if time_left <= threshold:
                entity_name = None
                if task.get("target_entity_id"):
                    ent = get_entity(task["target_entity_id"])
                    entity_name = ent["name"] if ent else None

                mention_str = _build_mention_list(task)
                text = (
                    f"⏰ <b>REMINDER — {_h(label)} left</b>\n"
                    f"{format_task_html(task, entity_name)}"
                )
                if mention_str:
                    text += f"\n\n📣 Not yet completed: {mention_str}"

                try:
                    await bot.send_message(
                        chat_id=group_chat_id, text=text, parse_mode=ParseMode.HTML
                    )
                    mark_reminder_sent(task["_id"], label)
                    logger.info("Sent %s reminder for task %s", label, task["_id"])
                except Exception as exc:
                    logger.error("Failed to send %s reminder for task %s: %s", label, task["_id"], exc)
                break  # only one threshold per cycle per task
