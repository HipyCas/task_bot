import os

from dotenv import load_dotenv

load_dotenv()  # before importing the bot, which reads TZ, DB_PATH, API_ID and API_HASH

from bot.handlers import build_app  # noqa: E402

if __name__ == "__main__":
    build_app(os.environ["TELEGRAM_BOT_TOKEN"]).run_polling()
