# Task Bot — Platform Documentation

## Overview

**Task Bot** is a Telegram bot that helps teams manage tasks with deadlines.
An admin can register multiple Telegram groups, each with its own set of **entities** (sub-teams) and **tasks**.
Tasks can be assigned either to a specific entity (any one of its members completes it) or to every member of the group individually.
The bot posts announcements and reminders to each group and lets users mark tasks as complete through private messages.

---

## Key Concepts

| Term | Description |
|------|-------------|
| **Group** | A registered Telegram group chat. Each group has its own entities, members, and tasks. |
| **Entity** | A named sub-group scoped to a specific group (one or more members). |
| **Group member** | Any user who belongs to a registered group. Used as targets for individual tasks. |
| **Admin** | A Telegram user whose ID is listed in `ADMIN_IDS`. Admins can manage multiple groups. |
| **Active group** | The group currently selected for admin DM commands (auto-selected when only one group; use `/selectgroup` otherwise). |
| **Individual task** | A task every group member must complete independently. |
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
│   ├── commands.py      Admin command handlers (task creation conversation, entity/group management)
│   ├── scheduler.py     Hourly job that sends deadline reminders to each group
│   └── utils.py         Shared helpers: admin check, HTML formatters, mention builder
│
└── db/
    ├── __init__.py
    └── database.py      MongoDB layer – all reads / writes for users, entities, tasks, groups, settings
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

### `groups` collection
```json
{
  "_id":        "<ObjectId>",
  "chat_id":    -1001234567890,
  "chat_name":  "Team Chat",
  "admin_ids":  [987654321],
  "created_at": "<datetime>"
}
```

### `group_members` collection
```json
{
  "group_chat_id": -1001234567890,
  "telegram_id":   123456789,
  "added_at":      "<datetime>"
}
```
Indexed uniquely on `(group_chat_id, telegram_id)`.

### `entities` collection
```json
{
  "_id":          "<ObjectId>",
  "name":         "Team Alpha",
  "group_chat_id": -1001234567890,
  "created_at":   "<datetime>"
}
```
Indexed uniquely on `(name, group_chat_id)` — the same name may exist across different groups.  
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
`target_user_ids` for individual tasks is populated from the group's member list at the moment of task creation.

---

## Bot Commands

### Group Chat

| Command | Who | Description |
|---------|-----|-------------|
| `/setgroup` | Admin | Register this group as a managed group. |

### Private Chat – All Users

| Command | Description |
|---------|-------------|
| `/start` | Register with the bot; shows available commands. |
| `/mytasks` | List your pending tasks with deadlines. |
| `/complete` | Show an inline keyboard to mark a task as done. |

### Private Chat – Admins Only

| Command | Description |
|---------|-------------|
| `/start` | Show admin welcome screen, groups list, and command list. |
| `/selectgroup` | Set the active group for subsequent admin commands (required when managing multiple groups). |
| `/newtask` | Start the task-creation wizard (see flow below). |
| `/tasks` | List tasks for the active group (or all groups if none selected). |
| `/taskstatus <task_id>` | Show who has/hasn't completed a specific task. |
| `/addentity <name>` | Create a new entity in the active group. |
| `/delentity <name>` | Delete an entity and unassign its members. |
| `/addmember @username <entity>` | Assign a registered user to an entity (also adds them to the group). |
| `/addgroupmember @username` | Add a registered user to the active group's member list. |
| `/removemember @username` | Remove a user from their entity (they remain a group member). |
| `/removegroupmember @username` | Remove a user from the active group member list entirely. |
| `/entities` | List all entities and their members for the active group. |

---

## Workflows

### 1 – Initial Setup

1. Create a bot via [@BotFather](https://t.me/BotFather) and get the token.
2. Set up `.env` (see **Environment Variables** below).
3. Start the bot: `python main.py`
4. Add the bot to each Telegram group.
5. An admin sends `/setgroup` in each group to register it.
6. Each team member sends `/start` to the bot in a private chat so it can message them.
7. If managing multiple groups, run `/selectgroup` in a private chat to set the active group.
8. Admin creates entities with `/addentity` and assigns members with `/addmember`.

> **Note**: Users are also tracked automatically when they join or leave a registered group (via Telegram's `ChatMemberUpdated` events), provided the bot has sufficient permissions.

### 2 – Creating a Task

All done in a **private chat** with the bot (admin only):

```
Admin: /newtask
Bot:   (if multiple groups) Select the group for this task:
       [Team Chat A]  [Team Chat B]
Admin: [clicks "Team Chat A"]
Bot:   Enter the task title:
Admin: Submit Q1 Report
Bot:   Enter a short description:
Admin: Fill in the quarterly performance template and upload to Drive.
Bot:   Enter the deadline in UTC (YYYY-MM-DD or YYYY-MM-DD HH:MM):
Admin: 2026-04-01 12:00
Bot:   Who should complete this task?
       [Assign to an Entity]  [Assign to All Group Members]
Admin: [clicks "Assign to an Entity"]
Bot:   Select the entity:
       [Team Alpha]  [Team Beta]
Admin: [clicks "Team Alpha"]
Bot:   ✅ Task created!  (confirmation)
```

The bot immediately posts the task to the relevant group.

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
    ✅ Alice (on behalf of Team Alpha)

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

- Only users listed in `ADMIN_IDS` can create tasks or manage entities and group members.
- `ADMIN_IDS` is read from the environment at startup; never commit secrets to version control.
- The `.env` file is listed in `.gitignore`.
- All messages use HTML parse mode with proper escaping (`&`, `<`, `>`) to prevent injection.
- Invalid task/entity IDs are handled gracefully without raising exceptions (no crash-on-typo).
