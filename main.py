import os

from dotenv import load_dotenv

load_dotenv()  # before importing the bot, which reads TZ, DB_PATH, API_ID and API_HASH

from telegram import Update  # noqa: E402

from bot.app import build_app  # noqa: E402

if __name__ == "__main__":
    # All update types: joins/leaves (chat_member) aren't sent unless asked for.
    build_app(os.environ["TELEGRAM_BOT_TOKEN"]).run_polling(allowed_updates=Update.ALL_TYPES)
