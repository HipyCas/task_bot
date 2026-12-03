# Task Bot

![Telegram Bot](https://img.shields.io/badge/Telegram-Bot-blue.svg)
![Python](https://img.shields.io/badge/Python-3.8%2B-blue.svg)
![SQLite](https://img.shields.io/badge/SQLite-Database-brightgreen.svg)

## Overview  

The **Task Bot** is a Telegram bot to manage the tasks of Telegram groups. Add it to a group and its admins can assign tasks, linked to that group, to people or to teams of people (e.g. `project1`). A team task is completed as soon as any team member completes it.

## Features

- Group admins create tasks with a due date and assign them to a group member or a team
- Group admins manage teams, send reminders manually and configure automatic reminders (e.g. 1 day before the due date), privately or in the group
- Everyone sees, in their private chat with the bot, their pending tasks (own and team ones) and the groups using the bot they're in
- Tasks, reminders and task lists carry a ✅ button to complete the task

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

## Usage

- Add the bot to a group. If the group hides its member list, make the bot an admin there.
- Everyone who wants private messages (task notifications, reminders) must open a private chat with the bot and press `/start`.

In the private chat with the bot:

| Command | Who | What |
| --- | --- | --- |
| `/mytasks` | everyone | your pending tasks, with a ✅ button |
| `/mygroups` | everyone | the groups using the bot you're in, and your teams |
| `/task` | group admins | create and assign a task (pick group, assignee, due date, text) |
| `/tasks` | group admins | list or cancel a group's pending tasks |
| `/remind` | group admins | send a reminder now, privately or in the group |
| `/autoremind 1d 2h dm\|group` | group admins | automatic reminders before the due date (`/autoremind off` to disable) |

In the group:

| Command | Who | What |
| --- | --- | --- |
| `/team_add <team> @user …` | group admins | add people to a team (or reply to their message) |
| `/team_remove <team> @user …` | group admins | remove people from a team |

## Contributing

Contributions are welcome! Please open an issue or submit a pull request for any changes.

## License

This project is licensed under the MIT License. See the [LICENSE] file for details.

