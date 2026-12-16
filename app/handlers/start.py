"""/start, /help, /lang and the "Check subscription" button."""
import html

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .. import db, services
from ..i18n import LANGS, t
from .download import pending_links, process_link

router = Router(name="start")


@router.message(CommandStart())
async def on_start(message: Message, bot: Bot, lang: str) -> None:
    await message.answer(t(lang, "start", name=html.escape(message.from_user.first_name)))
    missing = await services.missing_channels(bot, message.from_user.id)
    if missing:
        await message.answer(t(lang, "sub_required"), reply_markup=services.subscribe_keyboard(missing, lang))


@router.message(Command("help"))
async def on_help(message: Message, bot: Bot, lang: str) -> None:
    me = await bot.me()
    await message.answer(t(lang, "help", bot=me.username))


@router.message(Command("lang"))
async def on_lang(message: Message, lang: str) -> None:
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=name, callback_data=f"lang:{code}")] for code, name in LANGS.items()]
    )
    await message.answer(t(lang, "lang_choose"), reply_markup=kb)


@router.callback_query(F.data.startswith("lang:"))
async def on_lang_pick(call: CallbackQuery) -> None:
    code = call.data.split(":", 1)[1]
    if code not in LANGS:
        await call.answer()
        return
    await db.set_lang(call.from_user.id, code)
    await call.answer(t(code, "lang_set"))
    if call.message:
        await call.message.edit_text(t(code, "lang_set"))


@router.callback_query(F.data == "sub:check")
async def on_sub_check(call: CallbackQuery, bot: Bot, lang: str) -> None:
    missing = await services.missing_channels(bot, call.from_user.id)
    if missing:
        await call.answer(t(lang, "sub_still"), show_alert=True)
        if call.message:
            try:
                await call.message.edit_reply_markup(reply_markup=services.subscribe_keyboard(missing, lang))
            except Exception:  # noqa: BLE001 - markup unchanged
                pass
        return
    await call.answer()
    if call.message:
        await call.message.edit_text(t(lang, "sub_ok"))
        pending = pending_links.pop(call.from_user.id, None)
        if pending:
            url, audio = pending
            await process_link(call.message, bot, call.from_user.id, url, lang, audio=audio)
