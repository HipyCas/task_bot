import os
import sys
import tempfile

# Before the bot is imported: a throwaway database and a fixed time zone.
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["TZ"] = "UTC"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from db import database as db  # noqa: E402


@pytest.fixture(autouse=True)
def empty_database():
    with db.conn:
        for table in ("chats", "users", "teams", "team_members", "tasks", "assignees", "sent_reminders"):
            db.conn.execute(f"DELETE FROM {table}")
