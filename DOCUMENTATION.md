# Task Bot — Platform Documentation

## Overview

**Task Bot** is a Telegram bot that helps a team manage tasks with deadlines.
The team is composed of several **entities** (sub-groups of one or more people each).
Tasks can be assigned either to a specific entity (any one of its members completes it) or to every individual in the group.
The bot posts announcements and reminders to a configured Telegram group and lets users mark tasks as complete through private messages.

---

## Key Concepts

| Term | Description |
|------|-------------|
| **Entity** | A named sub-group of the team (one or more members). |
| **Admin** | A Telegram user whose ID is listed in `ADMIN_IDS`. Admins create tasks and manage entities. |
| **Group** | The Telegram group chat where the bot posts task announcements and reminders. |
| **Individual task** | A task every team member must complete independently. |
| **Entity task** | A task assigned to one specific entity; any one of its members may complete it on behalf of the entity. |

---

## Architecture

```
task_bot/
├── main.py              Entry point – starts the async polling loop
├── .env.example         Template for required environment variables
├── requirements.txt     Python dependencies
│
├── bot/
│   ├── __init__.py
│   ├── handlers.py      Application factory – registers all handlers & the reminder job
│   ├── commands.py      Admin command handlers (task creation conversation, entity management)
│   ├── scheduler.py     Hourly job that sends deadline reminders to the group
│   └── utils.py         Shared helpers: admin check, HTML formatters, mention builder
│
└── db/
    ├── __init__.py
    └── database.py      MongoDB layer – all reads / writes for users, entities, tasks, settings
```

### Technology stack

| Layer | Library |
|-------|---------|
| Telegram API | `python-telegram-bot[job-queue] 20.7` |
| Database | MongoDB via `pymongo 4.6.1` |
| Scheduling | `APScheduler` (bundled with `python-telegram-bot[job-queue]`) |
| Environment | `python-dotenv 1.0.1` |

---

## Data Models

### `users` collection
```json
{
  "telegram_id": 123456789,
  "username":    "alice",
  "first_name":  "Alice",
  "entity_id":   "<ObjectId>"
}
```

### `entities` collection
```json
{
  "_id":        "<ObjectId>",
  "name":       "Team Alpha",
  "created_at": "<datetime>"
}
```
Members are stored on the user document (`entity_id` foreign key).

### `tasks` collection
```json
{
  "_id":             "<ObjectId>",
  "title":           "Submit Q1 Report",
  "description":     "Fill in the quarterly performance template.",
  "deadline":        "2026-04-01T12:00:00Z",
  "target_type":     "entity",           // "entity" | "individual"
  "target_entity_id":"<ObjectId>",       // set when target_type == "entity"
  "target_user_ids": [123456789, ...],   // set when target_type == "individual"
  "group_chat_id":   -1001234567890,
  "group_message_id": 42,
  "created_by":      987654321,
  "created_at":      "2026-03-01T09:00:00Z",
  "completions":     { "123456789": "2026-03-15T14:30:00Z" },
  "status":          "active",           // "active" | "completed" | "expired"
  "reminders_sent":  ["7d", "3d"]
}
```

### `settings` collection
Key/value store used for `group_chat_id`.

---

## Bot Commands

### Group Chat

| Command | Who | Description |
|---------|-----|-------------|
| `/setgroup` | Admin | Register this group as the announcement channel. |

### Private Chat – All Users

| Command | Description |
|---------|-------------|
| `/start` | Register with the bot; shows available commands. |
| `/mytasks` | List your pending tasks with deadlines. |
| `/complete` | Show an inline keyboard to mark a task as done. |

### Private Chat – Admins Only

| Command | Description |
|---------|-------------|
| `/start` | Show admin welcome screen and command list. |
| `/newtask` | Start the task-creation wizard (see flow below). |
| `/tasks` | List all tasks (active and completed). |
| `/taskstatus <task_id>` | Show who has/hasn't completed a specific task. |
| `/addentity <name>` | Create a new entity. |
| `/delentity <name>` | Delete an entity and unassign its members. |
| `/addmember @username <entity>` | Assign a registered user to an entity. |
| `/removemember @username` | Remove a user from their entity. |
| `/entities` | List all entities and their members. |

---

## Workflows

### 1 – Initial Setup

1. Create a bot via [@BotFather](https://t.me/BotFather) and get the token.
2. Set up `.env` (see **Environment Variables** below).
3. Start the bot: `python main.py`
4. Add the bot to the Telegram group.
5. An admin sends `/setgroup` in the group to register it.
6. Each team member sends `/start` to the bot in a private chat so it can message them.
7. Admin creates entities with `/addentity` and assigns members with `/addmember`.

### 2 – Creating a Task

All done in a **private chat** with the bot (admin only):

```
Admin: /newtask
Bot:   Enter the task title:
Admin: Submit Q1 Report
Bot:   Enter a short description:
Admin: Fill in the quarterly performance template and upload to Drive.
Bot:   Enter the deadline in UTC (YYYY-MM-DD or YYYY-MM-DD HH:MM):
Admin: 2026-04-01 12:00
Bot:   Who should complete this task?
       [Assign to an Entity]  [Assign to All Members]
Admin: [clicks "Assign to an Entity"]
Bot:   Select the entity:
       [Team Alpha]  [Team Beta]
Admin: [clicks "Team Alpha"]
Bot:   ✅ Task created!  (confirmation)
```

The bot immediately posts the task to the registered group.

At any step, the admin can send `/cancel` to abort.

### 3 – Completing a Task

All done in a **private chat** with the bot (any assigned user):

```
User:  /complete
Bot:   Select a task to mark as complete:
       [✅ Submit Q1 Report (due 2026-04-01)]
User:  [clicks the button]
Bot:   ✅ Task "Submit Q1 Report" marked as complete!
```

The bot also sends a notification to the group:
- For the final completion: `🎉 Task "…" has been fully completed!`
- For individual completions: `✅ Alice completed task "…".`

### 4 – Checking Completion Status (Admin)

```
Admin: /taskstatus 66f1a2b3c4d5e6f7a8b9c0d1
Bot:
  ⏳ Submit Q1 Report
  📝 Fill in the quarterly performance template…
  🎯 Target: Entity: Team Alpha
  ⏰ Deadline: 2026-04-01 12:00 UTC
  🆔 ID: 66f1a2b3c4d5e6f7a8b9c0d1

  Completed:
    ✅ Alice [Team Alpha]

  Pending:
    ⏳ Team Alpha
```

---

## Reminders

The bot sends automatic reminders to the group chat as deadlines approach.
Each reminder fires **at most once** per task (tracked in `reminders_sent`).

| Label | When |
|-------|------|
| `7d` | 7 days before the deadline |
| `3d` | 3 days before the deadline |
| `1d` | 24 hours before the deadline |
| `2h` | 2 hours before the deadline |
| `due` | At/after the deadline (task marked `expired`) |

Reminders include @mentions of users who have **not yet completed** the task:
- **Entity task**: all entity members are mentioned.
- **Individual task**: only users who have not yet completed it are mentioned.

---

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | ✅ | Bot token from @BotFather |
| `MONGODB_URI` | ✅ | MongoDB connection string (default: `mongodb://localhost:27017`) |
| `ADMIN_IDS` | ✅ | Comma-separated Telegram user IDs with admin privileges |

Example `.env` (see also `.env.example`):
```
TELEGRAM_BOT_TOKEN=7123456789:AAFabcdef...
MONGODB_URI=mongodb+srv://user:pass@cluster.mongodb.net/
ADMIN_IDS=123456789,987654321
```

---

## Installation & Running

```bash
# 1. Clone the repository
git clone https://github.com/HipyCas/task_bot.git
cd task_bot

# 2. Create and activate a virtual environment
python -m venv venv
source venv/bin/activate        # Linux / macOS
# venv\Scripts\activate         # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env and fill in your values

# 5. Start the bot
python main.py
```

The bot uses **long polling** (no webhook required) and works behind NAT/firewalls.

---

## Security Notes

- Only users listed in `ADMIN_IDS` can create tasks or manage entities.
- `ADMIN_IDS` is read from the environment; never commit secrets to version control.
- The `.env` file is listed in `.gitignore`.
- All group notifications use HTML parse mode with proper escaping (`&`, `<`, `>`) to prevent injection.
