# Task Bot

![Telegram Bot](https://img.shields.io/badge/Telegram-Bot-blue.svg)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)
![SQLite](https://img.shields.io/badge/SQLite-Database-brightgreen.svg)

## Overview  

The **Task Bot** is a Telegram bot to manage the tasks of Telegram groups. Add it to a group and its admins can assign tasks, linked to that group, to people and to teams of people (e.g. `project1`).

## Features

- A task has a title, an optional description, a due date and one or more assignees: people and/or teams. Each assignee completes it separately; a team is done as soon as any of its members completes it; the task closes when everyone is done. Who completed what, and when, is recorded.
- Each task is posted in its group with every assignee's live status and a ✅ button, and sent privately to each assignee.
- Group admins create, edit and cancel tasks, mark them done for someone, manage teams, send reminders now and set automatic reminders (e.g. 1 day before the due date): a default per group, which a task can replace with its own. Reminders go privately or to the group.
- Everyone sees their tasks (and those finished in the last 7 days) and their groups and teams in their private chat with the bot.
- Everything can be done with commands or from the `/start` menu's buttons. Each person's `/` menu only shows the commands they can use.
- Someone who leaves a group is removed from its teams and from their own parts of its tasks. If the bot is removed from a group, the group is paused (its tasks hidden, no reminders) until the bot is added back, and admins are warned.

## Technologies Used
 
- **Programming Language**: Python
- **Database**: SQLite
- **APIs**: Telegram Bot API ([python-telegram-bot](https://python-telegram-bot.org)) and MTProto ([Telethon](https://docs.telethon.dev), only to list group members, which the Bot API can't do)

## Installation

### Prerequisites

- Python 3.10+
- Telegram Bot Token (from [@BotFather](https://t.me/BotFather))
- Telegram `API_ID` and `API_HASH` (from [my.telegram.org](https://my.telegram.org), "API development tools")

### Setup Instructions

1. **Clone the repository**:
    ```sh
    git clone https://github.com/levklon/task_bot.git
    cd task_bot
    ```

2. **Create a virtual environment and activate it**:
    ```sh
    python -m venv venv
    venv\Scripts\activate
    ```

3. **Install the required packages**:
    ```sh
    pip install -r requirements.txt
    ```

4. **Configure environment variables**:
    - Create a `.env` file in the root directory of the project.
    - Add your credentials to the `.env` file as follows:
      ```sh
      TELEGRAM_BOT_TOKEN=your_telegram_bot_token
      API_ID=your_api_id
      API_HASH=your_api_hash
      TZ=Europe/Madrid  # time zone of all due dates
      DB_PATH=tasks.db  # optional
      ```

5. **Start the bot**:
    ```sh
    python main.py
    ```

If you ran an earlier version of the bot, delete its `tasks.db`: the database layout changed.

## Usage

- Add the bot to a group and **make it an admin** (no special rights needed): it needs that to see the group's members and to notice when someone leaves.
- Everyone who wants private messages (new tasks, reminders) must open a private chat with the bot and press Start once. The "📋 My tasks" button on task posts does that in one tap.

In the private chat with the bot (commands asking for a task also accept its number, e.g. `/edittask 12`):

| Command | Who | What |
| --- | --- | --- |
| `/start` | everyone | menu with buttons for everything below |
| `/mytasks` | everyone | your open tasks and those finished in the last 7 days; tap one for details and ✅ |
| `/done` | everyone | complete one of your tasks |
| `/mygroups` | everyone | the groups using the bot you're in, and your teams |
| `/help` | everyone | how it works |
| `/newtask` | group admins | create a task: title, description, due date, assignees, reminders |
| `/tasks` | group admins | a group's tasks with each assignee's status; remind, edit, cancel or mark done from there |
| `/edittask`, `/canceltask` | group admins | edit or cancel a task |
| `/remind` | group admins | send a reminder now about one task or all, privately or in the group |
| `/autoremind` | group admins | automatic reminders: the group's default and tasks with their own |
| `/teams`, `/newteam`, `/deleteteam` | group admins | see, create and delete teams |
| `/team_add`, `/team_remove` | group admins | tick and untick a team's members |
| `/cancel` | group admins | stop the current step-by-step action |

In the group:

| Command | Who | What |
| --- | --- | --- |
| `/tasks` | everyone | the group's open tasks, with ✅ buttons |
| `/done` | everyone | your open tasks in the group, with ✅ buttons |
| `/team_add <team> @user …` | group admins | add people to a team (or reply to their message) |
| `/team_remove <team> @user …` | group admins | remove people from a team |
| any other command | | answered in your private chat (admins' commands start with this group chosen) |

## Tests

```sh
pip install -r requirements-dev.txt
pytest
```

- `tests/test_logic.py` checks the bot's rules with Telegram replaced by `unittest.mock`.
- `tests/test_mock_server.py` runs the real bot against [telegram-mock-ai](https://github.com/skrashevich/telegram-mock-ai), a fake Telegram server, and is skipped unless it's installed: `go install github.com/skrashevich/telegram-mock-ai/cmd/telegram-mock-ai@v0.1.2` (Go 1.22+), or set `TELEGRAM_MOCK_AI` to its path. Admin checks and the member list are still faked there, because the mock can't provide them.
- [TESTING.md](TESTING.md) is a checklist to try the bot by hand on real Telegram.

## Contributing

Contributions are welcome! Please open an issue or submit a pull request for any changes.

## License

This project is licensed under the MIT License. See the [LICENSE] file for details.

