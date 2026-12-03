import os
import sqlite3

conn = sqlite3.connect(os.getenv("DB_PATH") or "tasks.db")
conn.row_factory = sqlite3.Row
conn.executescript("""
CREATE TABLE IF NOT EXISTS chats (chat_id INTEGER PRIMARY KEY, title TEXT, offsets TEXT DEFAULT '', mode TEXT DEFAULT 'dm');
CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, username TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS teams (id INTEGER PRIMARY KEY, chat_id INTEGER, name TEXT COLLATE NOCASE, UNIQUE (chat_id, name));
CREATE TABLE IF NOT EXISTS team_members (team_id INTEGER, user_id INTEGER, PRIMARY KEY (team_id, user_id));
CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, chat_id INTEGER, text TEXT, due TEXT, user_id INTEGER, team_id INTEGER, status TEXT DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS sent_reminders (task_id INTEGER, minutes INTEGER, PRIMARY KEY (task_id, minutes));
""")

# A task row with its group's title and reminder settings, and its team's name.
TASK = """SELECT t.*, c.title, c.offsets, c.mode, tm.name AS team FROM tasks t
JOIN chats c ON c.chat_id = t.chat_id LEFT JOIN teams tm ON tm.id = t.team_id"""


def q(sql, *args):
    return conn.execute(sql, args).fetchall()


def x(sql, *args):
    with conn:
        return conn.execute(sql, args).lastrowid


def save_chat(chat_id, title):
    x("INSERT INTO chats (chat_id, title) VALUES (?, ?) ON CONFLICT (chat_id) DO UPDATE SET title = excluded.title", chat_id, title)


def migrate_chat(old, new):
    with conn:
        conn.execute("UPDATE OR REPLACE chats SET chat_id = ? WHERE chat_id = ?", (new, old))
        conn.execute("UPDATE teams SET chat_id = ? WHERE chat_id = ?", (new, old))
        conn.execute("UPDATE tasks SET chat_id = ? WHERE chat_id = ?", (new, old))


def chats():
    return q("SELECT * FROM chats ORDER BY title")


def set_autoremind(chat_id, offsets, mode):
    x("UPDATE chats SET offsets = ?, mode = ? WHERE chat_id = ?", offsets, mode, chat_id)


def save_user(user_id, username, name):
    x("INSERT INTO users VALUES (?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET username = excluded.username, name = excluded.name",
      user_id, username, name)


def teams(chat_id):
    return q("SELECT * FROM teams WHERE chat_id = ? ORDER BY name", chat_id)


def user_teams(chat_id, user_id):
    return [r["name"] for r in q("SELECT name FROM teams JOIN team_members ON team_id = id WHERE chat_id = ? AND user_id = ?", chat_id, user_id)]


def in_team(team_id, user_id):
    return bool(q("SELECT 1 FROM team_members WHERE team_id = ? AND user_id = ?", team_id, user_id))


def team_add(chat_id, name, user_ids):
    x("INSERT OR IGNORE INTO teams (chat_id, name) VALUES (?, ?)", chat_id, name)
    team_id = q("SELECT id FROM teams WHERE chat_id = ? AND name = ?", chat_id, name)[0]["id"]
    with conn:
        conn.executemany("INSERT OR IGNORE INTO team_members VALUES (?, ?)", [(team_id, u) for u in user_ids])


def team_remove(chat_id, name, user_ids):
    with conn:
        conn.executemany("DELETE FROM team_members WHERE user_id = ? AND team_id = (SELECT id FROM teams WHERE chat_id = ? AND name = ?)",
                         [(u, chat_id, name) for u in user_ids])


def add_task(chat_id, text, due, user_id, team_id):
    return x("INSERT INTO tasks (chat_id, text, due, user_id, team_id) VALUES (?, ?, ?, ?, ?)", chat_id, text, due, user_id, team_id)


def task(task_id):
    return q(TASK + " WHERE t.id = ?", task_id)[0]


def pending_tasks(chat_id=None):
    return q(TASK + " WHERE t.status = 'pending' AND (? IS NULL OR t.chat_id = ?) ORDER BY t.due", chat_id, chat_id)


def user_tasks(user_id):
    return q(TASK + " WHERE t.status = 'pending' AND (t.user_id = ? OR t.team_id IN (SELECT team_id FROM team_members WHERE user_id = ?))"
             " ORDER BY c.title, t.due", user_id, user_id)


def set_status(task_id, status):
    x("UPDATE tasks SET status = ? WHERE id = ?", status, task_id)


def assignees(t):
    return q("SELECT * FROM users WHERE user_id = ? OR user_id IN (SELECT user_id FROM team_members WHERE team_id = ?)", t["user_id"], t["team_id"])


def sent_reminders(task_id):
    return {r["minutes"] for r in q("SELECT minutes FROM sent_reminders WHERE task_id = ?", task_id)}


def mark_reminders(task_id, minutes):
    with conn:
        conn.executemany("INSERT OR IGNORE INTO sent_reminders VALUES (?, ?)", [(task_id, m) for m in minutes])
