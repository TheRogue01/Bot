"""Entry point: python -m app.main"""
import asyncio
import html
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter, TelegramServerError
from aiogram.types import BotCommand, BotCommandScopeChat, ErrorEvent, Update

from . import db
from .config import config
from .handlers import setup_routers
from .i18n import pick_lang, t
from .middlewares import OldMessageMiddleware, UserMiddleware
from .net import Session
from .services import alert_admins

log = logging.getLogger("bot")

def _commands(menu: str, top: str, my: str, settings: str, help_: str) -> list[BotCommand]:
    return [BotCommand(command="menu", description=menu), BotCommand(command="top", description=top),
            BotCommand(command="my", description=my), BotCommand(command="settings", description=settings),
            BotCommand(command="help", description=help_)]


USER_COMMANDS = {
    "uz": _commands("Bosh menyu", "Top qo'shiqlar", "Mening musiqam", "Til va sifat", "Yordam"),
    "ru": _commands("Главное меню", "Топ песен", "Моя музыка", "Язык и качество", "Помощь"),
    "en": _commands("Main menu", "Top songs", "My music", "Language and quality", "Help"),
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
    session = Session()
    if config.bot_api_url:
        session = Session(api=TelegramAPIServer.from_base(config.bot_api_url, is_local=True))
    return Bot(config.bot_token, session=session, default=DefaultBotProperties(
        parse_mode=ParseMode.HTML,
        link_preview_is_disabled=True,
        allow_sending_without_reply=True,  # people delete their links while the bot is still downloading
    ))


async def tell_user(update: Update) -> None:
    """Something broke that no handler expected. Don't leave the user without an answer."""
    event = update.callback_query or update.message
    if event is None or event.from_user is None:
        return
    lang = pick_lang(await db.get_lang(event.from_user.id), event.from_user.language_code, config.default_lang)
    try:
        if update.callback_query:
            await event.answer(t(lang, "failed"), show_alert=True)
        elif event.chat.type == "private":
            await event.answer(t(lang, "failed"))
    except Exception:  # noqa: BLE001
        log.warning("Could not tell the user about the error")


def make_dispatcher(bot: Bot) -> Dispatcher:
    dp = Dispatcher()
    dp.update.outer_middleware(UserMiddleware())
    dp.callback_query.outer_middleware(OldMessageMiddleware())
    dp.include_router(setup_routers())

    @dp.errors()
    async def on_error(event: ErrorEvent) -> bool:
        log.error("Unhandled error", exc_info=event.exception)
        await alert_admins(bot, f"❗ Error: <code>{html.escape(repr(event.exception)[:800])}</code>",
                           key=f"err:{type(event.exception).__name__}", every=600)
        await tell_user(event.update)
        return True

    return dp


async def until_connected(call):
    """Repeat a call while Telegram can't be reached, so a start without internet only waits for it.
    Other errors, such as a wrong token, are raised."""
    wait = 2
    while True:
        try:
            return await call()
        except (TelegramNetworkError, TelegramServerError, TelegramRetryAfter) as e:
            wait = max(wait, getattr(e, "retry_after", 0))
            log.warning("Can't reach Telegram, trying again in %s s: %s", wait, e)
            await asyncio.sleep(wait)
            wait = min(wait * 2, 60)


async def show_commands(bot: Bot) -> None:
    try:
        await until_connected(lambda: set_commands(bot))
    except Exception:  # noqa: BLE001 - the menu button is no reason to stop the bot
        log.exception("Could not set the command list")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.bot_token:
        raise SystemExit("BOT_TOKEN is not set. Copy .env.example to .env and fill it in.")
    if not config.admin_ids:
        log.warning("ADMIN_IDS is empty: nobody can open /admin.")

    bot = commands = None
    try:
        await db.init(config.db_path)
        bot = make_bot()
        dp = make_dispatcher(bot)
        me = await until_connected(bot.me)
        log.info("Starting @%s (file limit %s MB)", me.username, config.max_file_mb)
        commands = asyncio.create_task(show_commands(bot))
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        if commands:
            commands.cancel()
        # The database runs in its own thread. Left open, it keeps a crashed bot "running", so Docker never restarts it.
        await db.close()
        if bot:
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
