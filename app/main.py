"""Entry point: python -m app.main"""
import asyncio
import html
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat, ErrorEvent

from . import db
from .config import config
from .handlers import setup_routers
from .middlewares import UserMiddleware
from .services import alert_admins

log = logging.getLogger("bot")

USER_COMMANDS = {
    "uz": [BotCommand(command="start", description="Botni ishga tushirish"),
           BotCommand(command="help", description="Yordam"),
           BotCommand(command="lang", description="Tilni o'zgartirish")],
    "ru": [BotCommand(command="start", description="Запустить бота"),
           BotCommand(command="help", description="Помощь"),
           BotCommand(command="lang", description="Сменить язык")],
    "en": [BotCommand(command="start", description="Start the bot"),
           BotCommand(command="help", description="Help"),
           BotCommand(command="lang", description="Change language")],
}


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands(USER_COMMANDS[config.default_lang if config.default_lang in USER_COMMANDS else "en"])
    for code, cmds in USER_COMMANDS.items():
        await bot.set_my_commands(cmds, language_code=code)
    for admin_id in config.admin_ids:
        try:
            await bot.set_my_commands(
                USER_COMMANDS["en"] + [BotCommand(command="admin", description="Admin panel")],
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception:  # noqa: BLE001 - admin hasn't started the bot yet
            pass


def make_bot() -> Bot:
    session = None
    if config.bot_api_url:
        session = AiohttpSession(api=TelegramAPIServer.from_base(config.bot_api_url, is_local=True))
    return Bot(config.bot_token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.bot_token:
        raise SystemExit("BOT_TOKEN is not set. Copy .env.example to .env and fill it in.")
    if not config.admin_ids:
        log.warning("ADMIN_IDS is empty: nobody can open /admin.")

    await db.init(config.db_path)
    bot = make_bot()
    dp = Dispatcher()
    dp.update.outer_middleware(UserMiddleware())
    dp.include_router(setup_routers())

    @dp.errors()
    async def on_error(event: ErrorEvent) -> bool:
        log.exception("Unhandled error", exc_info=event.exception)
        await alert_admins(bot, f"❗ Error: <code>{html.escape(repr(event.exception)[:800])}</code>",
                           key=f"err:{type(event.exception).__name__}", every=600)
        return True

    me = await bot.me()
    log.info("Starting @%s (file limit %s MB)", me.username, config.max_file_mb)
    await set_commands(bot)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
