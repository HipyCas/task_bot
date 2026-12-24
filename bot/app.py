import os

from telegram import BotCommandScopeAllChatAdministrators, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats, Update
from telegram.ext import (Application, CallbackQueryHandler, ChatMemberHandler, CommandHandler, MessageHandler, TypeHandler,
                          filters)
from telethon import TelegramClient

from bot import group, private, reminders
from bot.core import GROUP_ADMIN_COMMANDS, GROUP_COMMANDS, USER_COMMANDS, commands, route


async def post_init(app):
    client = TelegramClient("task_bot", int(os.environ["API_ID"]), os.environ["API_HASH"], receive_updates=False)
    app.bot_data["mt"] = await client.start(bot_token=app.bot.token)
    # The '/' menus; admins also get the admin commands in their private chat once the bot sees they're admins.
    await app.bot.set_my_commands(commands(USER_COMMANDS), scope=BotCommandScopeAllPrivateChats())
    await app.bot.set_my_commands(commands(GROUP_COMMANDS), scope=BotCommandScopeAllGroupChats())
    await app.bot.set_my_commands(commands(GROUP_ADMIN_COMMANDS), scope=BotCommandScopeAllChatAdministrators())


async def post_shutdown(app):
    await app.bot_data["mt"].disconnect()


def build_app(token, base_url=None):
    builder = Application.builder().token(token).post_init(post_init).post_shutdown(post_shutdown)
    if base_url:  # e.g. a fake Telegram server for tests
        builder.base_url(base_url)
    app = builder.build()
    in_group, in_private = filters.ChatType.GROUPS, filters.ChatType.PRIVATE

    app.add_handler(TypeHandler(Update, group.remember), group=-2)
    app.add_handler(MessageHandler(in_group, group.track_chat), group=-1)
    app.add_handler(ChatMemberHandler(group.bot_status, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(group.member_update, ChatMemberHandler.CHAT_MEMBER))

    app.add_handler(CommandHandler("tasks", group.group_tasks, in_group))
    app.add_handler(CommandHandler("done", group.group_done, in_group))
    app.add_handler(CommandHandler("help", group.group_help, in_group))
    app.add_handler(CommandHandler(["team_add", "team_remove"], group.team, in_group))
    app.add_handler(CommandHandler(["start", *private.COMMANDS], group.redirect, in_group))

    app.add_handler(CommandHandler("start", private.start, in_private))
    app.add_handler(CommandHandler("cancel", private.cancel, in_private))
    for name, handler in private.COMMANDS.items():
        app.add_handler(CommandHandler(name, handler, in_private))
    app.add_handler(CallbackQueryHandler(route))
    app.add_handler(MessageHandler(in_private & filters.TEXT & ~filters.COMMAND, private.on_text))

    app.job_queue.run_repeating(reminders.auto_remind, 60)
    return app
