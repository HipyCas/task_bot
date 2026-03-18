"""
Shared utilities for the Task Bot.
"""

import logging
import os
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

# ── Admin list ────────────────────────────────────────────────────────────────
# Comma-separated Telegram user IDs in ADMIN_IDS env var.
_raw = os.getenv("ADMIN_IDS", "")
ADMIN_IDS: list[int] = []
for _token in _raw.split(","):
    _token = _token.strip()
    if not _token:
        continue
    try:
        ADMIN_IDS.append(int(_token))
    except ValueError:
        logger.warning("ADMIN_IDS: skipping non-integer token %r", _token)


def is_admin(telegram_id: int) -> bool:
    return telegram_id in ADMIN_IDS


# ── HTML message formatters ────────────────────────────────────────────────────

def _h(text: str) -> str:
    """Escape HTML special characters."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def mention_html(user: dict) -> str:
    """Return an HTML mention for a user dict (from DB)."""
    name = _h(user.get("first_name", "Unknown"))
    uid = user["telegram_id"]
    return f'<a href="tg://user?id={uid}">{name}</a>'


def format_task_html(task: dict, entity_name: Optional[str] = None) -> str:
    """Format a task for display (HTML parse mode)."""
    deadline_str = task["deadline"].strftime("%Y-%m-%d %H:%M UTC")
    status_emoji = {
        "active": "⏳",
        "completed": "✅",
        "expired": "❌",
    }.get(task.get("status", "active"), "⏳")

    if task["target_type"] == "entity":
        target_str = f"Entity: <b>{_h(entity_name or 'Unknown')}</b>"
    else:
        target_str = "All team members (individual)"

    lines = [
        f"{status_emoji} <b>{_h(task['title'])}</b>",
        f"📝 {_h(task.get('description', ''))}",
        f"🎯 Target: {target_str}",
        f"⏰ Deadline: <code>{deadline_str}</code>",
        f"🆔 ID: <code>{task['_id']}</code>",
    ]
    return "\n".join(lines)


def format_task_short(index: int, task: dict) -> str:
    """One-line HTML summary (for lists)."""
    deadline_str = task["deadline"].strftime("%Y-%m-%d")
    status_emoji = {
        "active": "⏳",
        "completed": "✅",
        "expired": "❌",
    }.get(task.get("status", "active"), "⏳")
    return f"{index}. {status_emoji} <b>{_h(task['title'])}</b> — due {deadline_str} [<code>{task['_id']}</code>]"


def fmt_dt(dt: Optional[datetime]) -> str:
    return dt.strftime("%Y-%m-%d %H:%M UTC") if dt else "N/A"
