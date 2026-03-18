"""
Database layer for Task Bot.

Collections:
  users    – registered Telegram users (telegram_id, username, first_name, entity_id, is_admin)
  entities – named sub-teams (name, created_at)
  tasks    – tasks with deadline, target, and per-user completion tracking
  settings – bot-wide key/value settings (e.g. group_chat_id)
"""

import os
import re
from datetime import datetime
from typing import Optional

from bson import ObjectId
from dotenv import load_dotenv
from pymongo import MongoClient, ASCENDING

load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
_client = MongoClient(MONGODB_URI)
_db = _client["task_bot_db"]

users_col = _db["users"]
entities_col = _db["entities"]
tasks_col = _db["tasks"]
settings_col = _db["settings"]

# ── Indexes ──────────────────────────────────────────────────────────────────
users_col.create_index("telegram_id", unique=True)
entities_col.create_index("name", unique=True)
tasks_col.create_index([("status", ASCENDING), ("deadline", ASCENDING)])


# ── Helpers ───────────────────────────────────────────────────────────────────

def _to_oid(value) -> ObjectId:
    if isinstance(value, ObjectId):
        return value
    return ObjectId(str(value))


# ── Settings ──────────────────────────────────────────────────────────────────

def set_setting(key: str, value) -> None:
    settings_col.update_one({"key": key}, {"$set": {"value": value}}, upsert=True)


def get_setting(key: str):
    doc = settings_col.find_one({"key": key})
    return doc["value"] if doc else None


def set_group_chat_id(chat_id: int) -> None:
    set_setting("group_chat_id", chat_id)


def get_group_chat_id() -> Optional[int]:
    return get_setting("group_chat_id")


# ── Users ─────────────────────────────────────────────────────────────────────

def upsert_user(telegram_id: int, username: Optional[str], first_name: str) -> None:
    """Create or refresh a user's profile."""
    users_col.update_one(
        {"telegram_id": telegram_id},
        {"$set": {"username": username or "", "first_name": first_name}},
        upsert=True,
    )


def get_user(telegram_id: int) -> Optional[dict]:
    return users_col.find_one({"telegram_id": telegram_id})


def get_user_by_username(username: str) -> Optional[dict]:
    """Lookup by @username (case-insensitive, with or without '@')."""
    name = username.lstrip("@")
    escaped_name = re.escape(name)
    return users_col.find_one({"username": {"$regex": f"^{escaped_name}$", "$options": "i"}})


def get_all_users() -> list:
    return list(users_col.find())


def set_user_entity(telegram_id: int, entity_name: str) -> bool:
    """Assign a user to an entity by entity name. Returns False if entity not found."""
    entity = get_entity_by_name(entity_name)
    if not entity:
        return False
    users_col.update_one(
        {"telegram_id": telegram_id},
        {"$set": {"entity_id": entity["_id"]}},
    )
    return True


def remove_user_entity(telegram_id: int) -> None:
    users_col.update_one({"telegram_id": telegram_id}, {"$unset": {"entity_id": ""}})


# ── Entities ──────────────────────────────────────────────────────────────────

def create_entity(name: str) -> dict:
    """Create a new entity. Returns {ok, error?}."""
    try:
        entities_col.insert_one({"name": name, "created_at": datetime.utcnow()})
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_entity(entity_id) -> Optional[dict]:
    return entities_col.find_one({"_id": _to_oid(entity_id)})


def get_entity_by_name(name: str) -> Optional[dict]:
    escaped_name = re.escape(name)
    return entities_col.find_one({"name": {"$regex": f"^{escaped_name}$", "$options": "i"}})


def get_all_entities() -> list:
    return list(entities_col.find())


def delete_entity(entity_id) -> bool:
    """Delete an entity. Returns True if deleted."""
    result = entities_col.delete_one({"_id": _to_oid(entity_id)})
    if result.deleted_count:
        users_col.update_many({"entity_id": _to_oid(entity_id)}, {"$unset": {"entity_id": ""}})
    return bool(result.deleted_count)


def get_entity_members(entity_id) -> list:
    """Return all users that belong to this entity."""
    return list(users_col.find({"entity_id": _to_oid(entity_id)}))


# ── Tasks ─────────────────────────────────────────────────────────────────────

def create_task(
    title: str,
    description: str,
    deadline: datetime,
    target_type: str,
    created_by: int,
    target_entity_id=None,
    target_user_ids: Optional[list] = None,
) -> dict:
    """
    Create and persist a new task.

    target_type: 'entity'     – assigned to one entity; any member can complete it.
                 'individual' – assigned to every member of the group; each must complete.
    target_entity_id: ObjectId, required when target_type == 'entity'.
    target_user_ids:  list[int], required when target_type == 'individual'.
    """
    task = {
        "title": title,
        "description": description,
        "deadline": deadline,
        "target_type": target_type,
        "target_entity_id": _to_oid(target_entity_id) if target_entity_id else None,
        "target_user_ids": target_user_ids or [],
        "group_chat_id": get_group_chat_id(),
        "group_message_id": None,
        "created_by": created_by,
        "created_at": datetime.utcnow(),
        "completions": {},   # {str(telegram_id): datetime}
        "status": "active",  # active | completed | expired
        "reminders_sent": [],
    }
    result = tasks_col.insert_one(task)
    task["_id"] = result.inserted_id
    return task


def get_task(task_id) -> Optional[dict]:
    return tasks_col.find_one({"_id": _to_oid(task_id)})


def get_active_tasks() -> list:
    return list(tasks_col.find({"status": "active"}))


def get_all_tasks() -> list:
    return list(tasks_col.find())


def set_task_message_id(task_id, message_id: int) -> None:
    tasks_col.update_one({"_id": _to_oid(task_id)}, {"$set": {"group_message_id": message_id}})


def mark_reminder_sent(task_id, label: str) -> None:
    tasks_col.update_one({"_id": _to_oid(task_id)}, {"$push": {"reminders_sent": label}})


def _set_task_status(task_id, status: str) -> None:
    tasks_col.update_one({"_id": _to_oid(task_id)}, {"$set": {"status": status}})


def expire_task(task_id) -> None:
    """Mark a task as expired (deadline passed, not fully completed)."""
    _set_task_status(task_id, "expired")


# ── Task completion ────────────────────────────────────────────────────────────

def _entity_has_any_completion(task: dict) -> bool:
    """Return True if at least one member of the entity has completed the entity task."""
    members = get_entity_members(task["target_entity_id"])
    return any(str(m["telegram_id"]) in task["completions"] for m in members)


def can_complete_task(task_id, telegram_id: int) -> tuple:
    """
    Check whether *telegram_id* is allowed to complete this task.
    Returns (allowed: bool, reason: str).
    """
    task = get_task(task_id)
    if not task:
        return False, "Task not found."
    if task["status"] != "active":
        return False, "Task is no longer active."

    if task["target_type"] == "individual":
        if telegram_id not in task["target_user_ids"]:
            return False, "You are not assigned to this task."
        if str(telegram_id) in task["completions"]:
            return False, "You have already completed this task."

    elif task["target_type"] == "entity":
        user = get_user(telegram_id)
        if not user or not user.get("entity_id"):
            return False, "You don't belong to any entity."
        if user["entity_id"] != task["target_entity_id"]:
            return False, "Your entity is not assigned to this task."
        if _entity_has_any_completion(task):
            return False, "Your entity has already completed this task."

    return True, "ok"


def mark_task_complete(task_id, telegram_id: int) -> tuple:
    """
    Mark the task as completed by *telegram_id*.
    Returns (success: bool, message: str, task_fully_done: bool).
    """
    allowed, reason = can_complete_task(task_id, telegram_id)
    if not allowed:
        return False, reason, False

    tasks_col.update_one(
        {"_id": _to_oid(task_id)},
        {"$set": {f"completions.{telegram_id}": datetime.utcnow()}},
    )

    task = get_task(task_id)
    fully_done = False

    if task["target_type"] == "individual":
        if all(str(uid) in task["completions"] for uid in task["target_user_ids"]):
            _set_task_status(task_id, "completed")
            fully_done = True
    elif task["target_type"] == "entity":
        _set_task_status(task_id, "completed")
        fully_done = True

    return True, "ok", fully_done


# ── Completion status query ────────────────────────────────────────────────────

def get_task_completion_status(task_id) -> Optional[dict]:
    """
    Return a dict with keys:
      task, completed (list of display strings), pending (list of display strings).
    Returns None if task not found.
    """
    task = get_task(task_id)
    if not task:
        return None

    completed = []
    pending = []

    if task["target_type"] == "individual":
        for uid in task["target_user_ids"]:
            user = get_user(uid)
            name = user["first_name"] if user else str(uid)
            entity_label = ""
            if user and user.get("entity_id"):
                ent = get_entity(user["entity_id"])
                entity_label = f" [{ent['name']}]" if ent else ""
            display = f"{name}{entity_label}"
            if str(uid) in task["completions"]:
                completed.append(display)
            else:
                pending.append(display)

    elif task["target_type"] == "entity":
        entity = get_entity(task["target_entity_id"])
        entity_name = entity["name"] if entity else "Unknown"
        members = get_entity_members(task["target_entity_id"]) if entity else []
        done = _entity_has_any_completion(task)
        if done:
            for m in members:
                if str(m["telegram_id"]) in task["completions"]:
                    completed.append(f"{m['first_name']} (on behalf of {entity_name})")
        else:
            pending.append(entity_name)

    return {"task": task, "completed": completed, "pending": pending}


# ── User pending tasks ─────────────────────────────────────────────────────────

def get_user_pending_tasks(telegram_id: int) -> list:
    """Return tasks that are active and not yet completed by this user."""
    tasks = []

    # Individual tasks where this user hasn't completed yet
    for task in tasks_col.find({"status": "active", "target_type": "individual",
                                "target_user_ids": telegram_id}):
        if str(telegram_id) not in task.get("completions", {}):
            tasks.append(task)

    # Entity tasks where this user's entity hasn't completed yet
    user = get_user(telegram_id)
    if user and user.get("entity_id"):
        for task in tasks_col.find({"status": "active", "target_type": "entity",
                                    "target_entity_id": user["entity_id"]}):
            if not _entity_has_any_completion(task):
                tasks.append(task)

    return tasks
