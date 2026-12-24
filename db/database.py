import os
import sqlite3

conn = sqlite3.connect(os.getenv("DB_PATH") or "tasks.db")
conn.row_factory = sqlite3.Row
conn.executescript("""
CREATE TABLE IF NOT EXISTS chats (chat_id INTEGER PRIMARY KEY, title TEXT, active INTEGER DEFAULT 1,
    offsets TEXT DEFAULT '', mode TEXT DEFAULT 'dm');
CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, username TEXT, name TEXT, admin_menu INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS teams (id INTEGER PRIMARY KEY, chat_id INTEGER, name TEXT COLLATE NOCASE, UNIQUE (chat_id, name));
CREATE TABLE IF NOT EXISTS team_members (team_id INTEGER, user_id INTEGER, PRIMARY KEY (team_id, user_id));
CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, chat_id INTEGER, title TEXT, description TEXT, due TEXT,
    status TEXT DEFAULT 'open', created_by INTEGER, closed_at TEXT, message_id INTEGER, offsets TEXT, mode TEXT);
CREATE TABLE IF NOT EXISTS assignees (id INTEGER PRIMARY KEY, task_id INTEGER, user_id INTEGER, team_id INTEGER,
    done_by INTEGER, done_at TEXT, left_at TEXT);
CREATE TABLE IF NOT EXISTS sent_reminders (task_id INTEGER, minutes INTEGER, PRIMARY KEY (task_id, minutes));
""")

# Tasks come with their group's title and default reminders. tasks.offsets/mode NULL = use the group's default.
TASK = """SELECT t.*, c.title AS chat, c.offsets AS chat_offsets, c.mode AS chat_mode FROM tasks t
JOIN chats c ON c.chat_id = t.chat_id"""
# Assignee rows ("parts") that concern a user: assigned to them, or to a team they're in.
MINE = "(a.user_id = ? OR a.team_id IN (SELECT team_id FROM team_members WHERE user_id = ?))"


def q(sql, *args):
    return conn.execute(sql, args).fetchall()


def x(sql, *args):
    with conn:
        cur = conn.execute(sql, args)
    return cur.lastrowid if cur.rowcount else None


# ---------- groups ----------

def save_chat(chat_id, title):
    x("INSERT INTO chats (chat_id, title) VALUES (?, ?) ON CONFLICT (chat_id) DO UPDATE SET title = excluded.title, active = 1",
      chat_id, title)


def set_active(chat_id, active):
    x("UPDATE chats SET active = ? WHERE chat_id = ?", int(active), chat_id)


def migrate_chat(old, new):
    with conn:
        conn.execute("UPDATE OR REPLACE chats SET chat_id = ? WHERE chat_id = ?", (new, old))
        conn.execute("UPDATE teams SET chat_id = ? WHERE chat_id = ?", (new, old))
        conn.execute("UPDATE tasks SET chat_id = ? WHERE chat_id = ?", (new, old))


def chats():
    return q("SELECT * FROM chats WHERE active = 1 ORDER BY title")


def chat(chat_id):
    return next(iter(q("SELECT * FROM chats WHERE chat_id = ?", chat_id)), None)


def set_chat_reminders(chat_id, offsets, mode):
    x("UPDATE chats SET offsets = ?, mode = ? WHERE chat_id = ?", offsets, mode, chat_id)


# ---------- people ----------

def save_user(user_id, username, name):
    x("INSERT INTO users (user_id, username, name) VALUES (?, ?, ?) "
      "ON CONFLICT (user_id) DO UPDATE SET username = excluded.username, name = excluded.name", user_id, username, name)


def user(user_id):
    return next(iter(q("SELECT * FROM users WHERE user_id = ?", user_id)), None)


def set_admin_menu(user_id, on):
    x("UPDATE users SET admin_menu = ? WHERE user_id = ?", int(on), user_id)


# ---------- teams ----------

def teams(chat_id):
    return q("SELECT * FROM teams WHERE chat_id = ? ORDER BY name", chat_id)


def team(team_id):
    return next(iter(q("SELECT * FROM teams WHERE id = ?", team_id)), None)


def add_team(chat_id, name):
    """New team's id, or None if the group already has a team with that name."""
    return x("INSERT OR IGNORE INTO teams (chat_id, name) VALUES (?, ?)", chat_id, name)


def delete_team(team_id):
    with conn:
        conn.execute("DELETE FROM team_members WHERE team_id = ?", (team_id,))
        conn.execute("DELETE FROM teams WHERE id = ?", (team_id,))


def team_members(team_id):
    return q("SELECT u.* FROM team_members m JOIN users u ON u.user_id = m.user_id WHERE m.team_id = ? ORDER BY u.name", team_id)


def set_member(team_id, user_id, on):
    if on:
        x("INSERT OR IGNORE INTO team_members VALUES (?, ?)", team_id, user_id)
    else:
        x("DELETE FROM team_members WHERE team_id = ? AND user_id = ?", team_id, user_id)


def team_add(chat_id, name, user_ids):
    add_team(chat_id, name)
    team_id = q("SELECT id FROM teams WHERE chat_id = ? AND name = ?", chat_id, name)[0]["id"]
    for user_id in user_ids:
        set_member(team_id, user_id, True)


def team_remove(chat_id, name, user_ids):
    with conn:
        conn.executemany("DELETE FROM team_members WHERE user_id = ? AND team_id = (SELECT id FROM teams WHERE chat_id = ? AND name = ?)",
                         [(u, chat_id, name) for u in user_ids])


def user_teams(chat_id, user_id):
    return [r["name"] for r in q("SELECT name FROM teams JOIN team_members ON team_id = id WHERE chat_id = ? AND user_id = ?", chat_id, user_id)]


def leave_teams(chat_id, user_id):
    x("DELETE FROM team_members WHERE user_id = ? AND team_id IN (SELECT id FROM teams WHERE chat_id = ?)", user_id, chat_id)


def team_open_tasks(team_id):
    return [r["id"] for r in q("SELECT DISTINCT t.id FROM tasks t JOIN assignees a ON a.task_id = t.id WHERE a.team_id = ? AND t.status = 'open'", team_id)]


# ---------- tasks ----------

def add_task(chat_id, title, description, due, created_by):
    return x("INSERT INTO tasks (chat_id, title, description, due, created_by) VALUES (?, ?, ?, ?, ?)", chat_id, title, description, due, created_by)


def set_task(task_id, **fields):
    x(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", *fields.values(), task_id)


def task(task_id):
    return next(iter(q(TASK + " WHERE t.id = ?", task_id)), None)


def open_tasks(chat_id=None):
    return q(TASK + " WHERE t.status = 'open' AND c.active = 1 AND (? IS NULL OR t.chat_id = ?) ORDER BY t.due", chat_id, chat_id)


def closed_tasks(chat_id, since):
    return q(TASK + " WHERE t.chat_id = ? AND t.status != 'open' AND t.closed_at >= ? ORDER BY t.closed_at DESC", chat_id, since)


def tasks_with_own_reminders(chat_id):
    return q(TASK + " WHERE t.chat_id = ? AND t.status = 'open' AND t.offsets IS NOT NULL ORDER BY t.due", chat_id)


def task_creators(chat_id):
    return [r["created_by"] for r in q("SELECT DISTINCT created_by FROM tasks WHERE chat_id = ?", chat_id)]


# ---------- assignees: one row ("part") per person or team, each completed separately ----------

def add_part(task_id, key):
    """key is "u<user_id>" or "t<team_id>"."""
    ident = int(key[1:])
    return x("INSERT INTO assignees (task_id, user_id, team_id) VALUES (?, ?, ?)",
             task_id, ident if key[0] == "u" else None, ident if key[0] == "t" else None)


def remove_part(part_id):
    x("DELETE FROM assignees WHERE id = ?", part_id)


def part(part_id):
    return next(iter(q("SELECT * FROM assignees WHERE id = ?", part_id)), None)


def assignees(task_id):
    return q("""SELECT a.*, u.username, u.name, tm.name AS team, d.name AS done_name FROM assignees a
LEFT JOIN users u ON u.user_id = a.user_id LEFT JOIN teams tm ON tm.id = a.team_id LEFT JOIN users d ON d.user_id = a.done_by
WHERE a.task_id = ? ORDER BY a.id""", task_id)


def part_counts(task_id):
    r = q("SELECT SUM(done_at IS NOT NULL) AS done, SUM(done_at IS NULL AND left_at IS NULL) AS pending FROM assignees WHERE task_id = ?", task_id)[0]
    return r["done"] or 0, r["pending"] or 0


def complete_parts(task_id, user_id, when):
    """Mark done every pending part of the task that concerns the user; returns how many."""
    with conn:
        return conn.execute("UPDATE assignees SET done_by = ?, done_at = ? WHERE task_id = ? AND done_at IS NULL AND left_at IS NULL "
                            "AND (user_id = ? OR team_id IN (SELECT team_id FROM team_members WHERE user_id = ?))",
                            (user_id, when, task_id, user_id, user_id)).rowcount


def complete_part(part_id, by, when):
    x("UPDATE assignees SET done_by = ?, done_at = ? WHERE id = ? AND done_at IS NULL AND left_at IS NULL", by, when, part_id)


def involved(task_id, user_id, pending=False):
    return bool(q(f"SELECT 1 FROM assignees a WHERE task_id = ? AND left_at IS NULL {'AND done_at IS NULL' if pending else ''} AND {MINE}",
                  task_id, user_id, user_id))


def involvement(user_id):
    """The user's parts (own or through a team) in tasks of active groups."""
    return q(f"""SELECT a.task_id, a.done_at FROM assignees a JOIN tasks t ON t.id = a.task_id JOIN chats c ON c.chat_id = t.chat_id
WHERE c.active = 1 AND a.left_at IS NULL AND {MINE}""", user_id, user_id)


def recipients(task_id, part_ids=None):
    """People behind a task's pending parts (or only the given parts): individual assignees and members of assigned teams."""
    only = f" AND a.id IN ({','.join('?' * len(part_ids))})" if part_ids else ""
    return q(f"""SELECT DISTINCT u.* FROM assignees a JOIN users u
ON u.user_id = a.user_id OR u.user_id IN (SELECT user_id FROM team_members WHERE team_id = a.team_id)
WHERE a.task_id = ? AND a.done_at IS NULL AND a.left_at IS NULL{only}""", task_id, *(part_ids or []))


def mark_left(chat_id, user_id, when):
    """Mark a leaver's pending parts in the group's open tasks; returns the affected task ids."""
    ids = [r["task_id"] for r in q("""SELECT DISTINCT task_id FROM assignees WHERE user_id = ? AND done_at IS NULL AND left_at IS NULL
AND task_id IN (SELECT id FROM tasks WHERE chat_id = ? AND status = 'open')""", user_id, chat_id)]
    with conn:
        conn.executemany("UPDATE assignees SET left_at = ? WHERE task_id = ? AND user_id = ? AND done_at IS NULL", [(when, i, user_id) for i in ids])
    return ids


# ---------- automatic reminders already sent ----------

def sent_reminders(task_id):
    return {r["minutes"] for r in q("SELECT minutes FROM sent_reminders WHERE task_id = ?", task_id)}


def mark_reminders(task_id, minutes):
    with conn:
        conn.executemany("INSERT OR IGNORE INTO sent_reminders VALUES (?, ?)", [(task_id, m) for m in minutes])


def clear_reminders(task_id):
    x("DELETE FROM sent_reminders WHERE task_id = ?", task_id)
