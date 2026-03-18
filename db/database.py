"""
Database layer for Task Bot.

Collections:
  users          – registered Telegram users (telegram_id, username, first_name, entity_id)
  entities       – named sub-teams scoped to a group (name, group_chat_id, created_at)
  tasks          – tasks with deadline, target, and per-user completion tracking
  groups         – registered Telegram group chats (chat_id, chat_name, admin_ids, created_at)
  group_members  – membership of users in registered groups (group_chat_id, telegram_id)
  settings       – bot-wide key/value settings (for future extension)
"""

import logging
import os
import re
from datetime import datetime
from typing import Optional

from bson import ObjectId
from bson.errors import InvalidId
from dotenv import load_dotenv
from pymongo import MongoClient, ASCENDING
from pymongo.errors import OperationFailure

load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
_client = MongoClient(MONGODB_URI)
_db = _client["task_bot_db"]

users_col = _db["users"]
entities_col = _db["entities"]
tasks_col = _db["tasks"]
groups_col = _db["groups"]
group_members_col = _db["group_members"]
settings_col = _db["settings"]

# ── Indexes ───────────────────────────────────────────────────────────────────
users_col.create_index("telegram_id", unique=True)
# Drop the old single-field 'name' unique index if it exists (migration to compound index)
try:
    entities_col.drop_index("name_1")
except OperationFailure:
    pass  # Index doesn't exist – that's fine
except Exception as _exc:
    logging.getLogger(__name__).warning("Unexpected error dropping legacy index 'name_1': %s", _exc)
entities_col.create_index(
    [("name", ASCENDING), ("group_chat_id", ASCENDING)], unique=True
)
tasks_col.create_index([("status", ASCENDING), ("deadline", ASCENDING)])
groups_col.create_index("chat_id", unique=True)
group_members_col.create_index(
    [("group_chat_id", ASCENDING), ("telegram_id", ASCENDING)], unique=True
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _to_oid(value) -> Optional[ObjectId]:
    """
    Convert *value* to an ObjectId.
    Returns ``None`` if the value is not a valid ObjectId string, so callers
    can return a clean "not found" response rather than raising an exception.
    """
    if isinstance(value, ObjectId):
        return value
    try:
        return ObjectId(str(value))
    except (InvalidId, TypeError, ValueError):
        return None


# ── Settings ──────────────────────────────────────────────────────────────────

def set_setting(key: str, value) -> None:
    settings_col.update_one({"key": key}, {"$set": {"value": value}}, upsert=True)


def get_setting(key: str):
    doc = settings_col.find_one({"key": key})
    return doc["value"] if doc else None


# ── Groups ────────────────────────────────────────────────────────────────────

def register_group(chat_id: int, chat_name: str, admin_id: int) -> None:
    """Register (or update) a Telegram group and record *admin_id* as an admin of it."""
    groups_col.update_one(
        {"chat_id": chat_id},
        {
            "$set": {"chat_name": chat_name},
            "$addToSet": {"admin_ids": admin_id},
            "$setOnInsert": {"created_at": datetime.utcnow()},
        },
        upsert=True,
    )
    # The registering admin is also a group member
    add_group_member(chat_id, admin_id)


def get_group(chat_id: int) -> Optional[dict]:
    return groups_col.find_one({"chat_id": chat_id})


def get_all_groups() -> list:
    return list(groups_col.find())


def get_admin_groups(admin_id: int) -> list:
    """Return all groups where *admin_id* is listed as an admin."""
    return list(groups_col.find({"admin_ids": admin_id}))


# ── Group members ─────────────────────────────────────────────────────────────

def add_group_member(group_chat_id: int, telegram_id: int) -> None:
    """Add a user to a group's member list (idempotent)."""
    group_members_col.update_one(
        {"group_chat_id": group_chat_id, "telegram_id": telegram_id},
        {"$setOnInsert": {"added_at": datetime.utcnow()}},
        upsert=True,
    )


def remove_group_member(group_chat_id: int, telegram_id: int) -> None:
    """Remove a user from a group's member list."""
    group_members_col.delete_one(
        {"group_chat_id": group_chat_id, "telegram_id": telegram_id}
    )


def get_group_members(group_chat_id: int) -> list:
    """Return user dicts for all members of the given group."""
    memberships = list(group_members_col.find({"group_chat_id": group_chat_id}))
    if not memberships:
        return []
    telegram_ids = [m["telegram_id"] for m in memberships]
    return list(users_col.find({"telegram_id": {"$in": telegram_ids}}))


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
    return users_col.find_one(
        {"username": {"$regex": f"^{escaped_name}$", "$options": "i"}}
    )


def get_all_users() -> list:
    return list(users_col.find())


def set_user_entity(telegram_id: int, entity_name: str, group_chat_id: int) -> bool:
    """
    Assign a user to an entity (looked up within *group_chat_id*).
    Also ensures the user is registered as a group member.
    Returns False if the entity is not found.
    """
    entity = get_entity_by_name(entity_name, group_chat_id)
    if not entity:
        return False
    users_col.update_one(
        {"telegram_id": telegram_id},
        {"$set": {"entity_id": entity["_id"]}},
    )
    # Entity members are implicitly group members
    add_group_member(group_chat_id, telegram_id)
    return True


def remove_user_entity(telegram_id: int) -> None:
    users_col.update_one({"telegram_id": telegram_id}, {"$unset": {"entity_id": ""}})


# ── Entities ──────────────────────────────────────────────────────────────────

def create_entity(name: str, group_chat_id: int) -> dict:
    """Create a new entity scoped to *group_chat_id*. Returns {ok, error?}."""
    try:
        entities_col.insert_one(
            {
                "name": name,
                "group_chat_id": group_chat_id,
                "created_at": datetime.utcnow(),
            }
        )
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_entity(entity_id) -> Optional[dict]:
    oid = _to_oid(entity_id)
    if oid is None:
        return None
    return entities_col.find_one({"_id": oid})


def get_entity_by_name(name: str, group_chat_id: int) -> Optional[dict]:
    """Look up an entity by name within a specific group."""
    escaped_name = re.escape(name)
    return entities_col.find_one(
        {
            "name": {"$regex": f"^{escaped_name}$", "$options": "i"},
            "group_chat_id": group_chat_id,
        }
    )


def get_all_entities(group_chat_id: Optional[int] = None) -> list:
    """Return all entities, optionally filtered to a specific group."""
    query = {"group_chat_id": group_chat_id} if group_chat_id is not None else {}
    return list(entities_col.find(query))


def get_all_entities_for_groups(group_chat_ids: list) -> list:
    """Return all entities belonging to any of the given group_chat_ids."""
    if not group_chat_ids:
        return []
    return list(entities_col.find({"group_chat_id": {"$in": group_chat_ids}}))


def delete_entity(entity_id) -> bool:
    """Delete an entity and unassign its members. Returns True if deleted."""
    oid = _to_oid(entity_id)
    if oid is None:
        return False
    result = entities_col.delete_one({"_id": oid})
    if result.deleted_count:
        users_col.update_many({"entity_id": oid}, {"$unset": {"entity_id": ""}})
    return bool(result.deleted_count)


def get_entity_members(entity_id) -> list:
    """Return all users that belong to this entity."""
    oid = _to_oid(entity_id)
    if oid is None:
        return []
    return list(users_col.find({"entity_id": oid}))


# ── Tasks ─────────────────────────────────────────────────────────────────────

def create_task(
    title: str,
    description: str,
    deadline: datetime,
    target_type: str,
    created_by: int,
    group_chat_id: int,
    target_entity_id=None,
    target_user_ids: Optional[list] = None,
) -> dict:
    """
    Create and persist a new task.

    target_type: 'entity'     – assigned to one entity; any member can complete it.
                 'individual' – assigned to every member of the group; each must complete.
    target_entity_id: ObjectId, required when target_type == 'entity'.
    target_user_ids:  list[int], required when target_type == 'individual'.
                      Should be populated from get_group_members(group_chat_id).
    group_chat_id:    The Telegram chat_id of the group this task belongs to.
    """
    task = {
        "title": title,
        "description": description,
        "deadline": deadline,
        "target_type": target_type,
        "target_entity_id": _to_oid(target_entity_id) if target_entity_id else None,
        "target_user_ids": target_user_ids or [],
        "group_chat_id": group_chat_id,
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
    oid = _to_oid(task_id)
    if oid is None:
        return None
    return tasks_col.find_one({"_id": oid})


def get_active_tasks() -> list:
    return list(tasks_col.find({"status": "active"}))


def get_all_tasks(group_chat_id: Optional[int] = None) -> list:
    """Return all tasks, optionally filtered to a specific group."""
    query = {"group_chat_id": group_chat_id} if group_chat_id is not None else {}
    return list(tasks_col.find(query))


def get_all_tasks_for_groups(group_chat_ids: list) -> list:
    """Return all tasks belonging to any of the given group_chat_ids."""
    if not group_chat_ids:
        return []
    return list(tasks_col.find({"group_chat_id": {"$in": group_chat_ids}}))


def set_task_message_id(task_id, message_id: int) -> None:
    oid = _to_oid(task_id)
    if oid:
        tasks_col.update_one({"_id": oid}, {"$set": {"group_message_id": message_id}})


def mark_reminder_sent(task_id, label: str) -> None:
    oid = _to_oid(task_id)
    if oid:
        tasks_col.update_one({"_id": oid}, {"$push": {"reminders_sent": label}})


def _set_task_status(task_id, status: str) -> None:
    oid = _to_oid(task_id)
    if oid:
        tasks_col.update_one({"_id": oid}, {"$set": {"status": status}})


def expire_task(task_id) -> None:
    """Mark a task as expired (deadline passed, not fully completed)."""
    _set_task_status(task_id, "expired")


# ── Task completion ───────────────────────────────────────────────────────────

def _entity_has_any_completion(task: dict) -> bool:
    """Return True if at least one member of the entity has completed the entity task."""
    eid = task.get("target_entity_id")
    if not eid:
        return False
    members = get_entity_members(eid)
    return any(str(m["telegram_id"]) in task.get("completions", {}) for m in members)


def can_complete_task(task_id, telegram_id: int) -> tuple:
    """
    Check whether *telegram_id* is allowed to complete this task.
    Returns (allowed: bool, reason: str).
    """
    task = get_task(task_id)
    if not task:
        return False, "Task not found or invalid ID."
    if task["status"] != "active":
        return False, "Task is no longer active."

    if task["target_type"] == "individual":
        if telegram_id not in task["target_user_ids"]:
            return False, "You are not assigned to this task."
        if str(telegram_id) in task.get("completions", {}):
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

    oid = _to_oid(task_id)
    tasks_col.update_one(
        {"_id": oid},
        {"$set": {f"completions.{telegram_id}": datetime.utcnow()}},
    )

    task = get_task(task_id)
    fully_done = False

    if task["target_type"] == "individual":
        if all(str(uid) in task.get("completions", {}) for uid in task["target_user_ids"]):
            _set_task_status(task_id, "completed")
            fully_done = True
    elif task["target_type"] == "entity":
        _set_task_status(task_id, "completed")
        fully_done = True

    return True, "ok", fully_done


# ── Completion status query ───────────────────────────────────────────────────

def get_task_completion_status(task_id) -> Optional[dict]:
    """
    Return a dict with keys:
      task, completed (list of display strings), pending (list of display strings).
    Returns None if the task is not found or the ID is invalid.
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
            if str(uid) in task.get("completions", {}):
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
                if str(m["telegram_id"]) in task.get("completions", {}):
                    completed.append(f"{m['first_name']} (on behalf of {entity_name})")
        else:
            pending.append(entity_name)

    return {"task": task, "completed": completed, "pending": pending}


# ── User pending tasks ────────────────────────────────────────────────────────

def get_user_pending_tasks(telegram_id: int) -> list:
    """Return tasks that are active and not yet completed by this user."""
    tasks = []

    # Individual tasks where this user is assigned and hasn't completed yet
    for task in tasks_col.find(
        {"status": "active", "target_type": "individual", "target_user_ids": telegram_id}
    ):
        if str(telegram_id) not in task.get("completions", {}):
            tasks.append(task)

    # Entity tasks where this user's entity hasn't completed yet
    user = get_user(telegram_id)
    if user and user.get("entity_id"):
        for task in tasks_col.find(
            {"status": "active", "target_type": "entity", "target_entity_id": user["entity_id"]}
        ):
            if not _entity_has_any_completion(task):
                tasks.append(task)

    return tasks
