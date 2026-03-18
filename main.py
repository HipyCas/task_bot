"""
Task Bot — entry point.

Run with:
    python main.py

Requires environment variables (copy .env.example to .env):
    TELEGRAM_BOT_TOKEN  – bot token from @BotFather
    MONGODB_URI         – MongoDB connection string
    ADMIN_IDS           – comma-separated Telegram user IDs of admins
"""

import logging
import os

from dotenv import load_dotenv

load_dotenv()

from telegram import Update

from bot.handlers import create_application

logging.basicConfig(
    format="%(asctime)s  %(name)-20s  %(levelname)-8s  %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN is not set. Check your .env file.")

    app = create_application(token)
    logger.info("Task Bot is starting — polling for updates…")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
