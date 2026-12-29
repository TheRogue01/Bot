"""The menu: home, help, settings, language, and the "Check subscription" button."""
import html
from urllib.parse import quote

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.filters import JOIN_TRANSITION, ChatMemberUpdatedFilter, Command, CommandStart
from aiogram.types import CallbackQuery, ChatMemberUpdated, InlineKeyboardMarkup, Message

from .. import db, services
from ..downloader import QUALITIES
from ..i18n import LANGS, t
from ..ui import BLUE, GREEN, btn, keyboard, link, send_card, turn_card
from .download import pending_links, process_link

router = Router(name="start")
router.message.filter(F.chat.type == ChatType.PRIVATE)

Card = tuple[str, str, InlineKeyboardMarkup]  # picture, text, buttons


# ---------- cards ----------

async def home_card(bot: Bot, lang: str, name: str) -> Card:
    me = await bot.me()
    share = f"https://t.me/share/url?url={quote(f'https://t.me/{me.username}')}&text={quote(t(lang, 'share_text'))}"
    return "home", t(lang, "home", name=html.escape(name)), keyboard(
        [btn(t(lang, "b_top"), "top:UZ:0", BLUE), btn(t(lang, "b_my"), "my:0", BLUE)],
        [btn(t(lang, "b_settings"), "nav:settings"), btn(t(lang, "b_help"), "nav:help")],
        [link(t(lang, "b_group"), f"https://t.me/{me.username}?startgroup=true")],
        [link(t(lang, "b_share"), share)],
    )


async def help_card(bot: Bot, lang: str) -> Card:
    me = await bot.me()
    return "help", t(lang, "help", bot=me.username), keyboard([btn(t(lang, "b_back"), "nav:home")])


async def settings_card(user_id: int, lang: str) -> Card:
    current = await db.get_quality(user_id)
    label = f"{current}p" if current else t(lang, "q_ask")

    def option(text: str, value: int):
        chosen = value == current
        return btn(f"✓ {text}" if chosen else text, f"set:q:{value}", GREEN if chosen else None)

    return "settings", t(lang, "settings", language=LANGS[lang], quality=label), keyboard(
        [option(f"{q}p", q) for q in QUALITIES],
        [option(t(lang, "q_ask"), 0)],
        [btn(t(lang, "b_lang"), "nav:lang")],
        [btn(t(lang, "b_back"), "nav:home")],
    )


def lang_card(lang: str) -> Card:
    options = [btn(f"✓ {name}" if code == lang else name, f"lang:{code}", GREEN if code == lang else None)
               for code, name in LANGS.items()]
    return "settings", t(lang, "lang_choose"), keyboard(
        options[:2], options[2:], [btn(t(lang, "b_back"), "nav:settings")])


# ---------- commands ----------

@router.message(CommandStart())
@router.message(Command("menu"))
async def on_start(message: Message, bot: Bot, lang: str) -> None:
    missing = await services.missing_channels(bot, message.from_user.id)
    if missing:
        await send_card(message, "join", t(lang, "sub_required"), services.subscribe_keyboard(missing, lang))
        return
    await send_card(message, *await home_card(bot, lang, message.from_user.first_name))


@router.message(Command("help"))
async def on_help(message: Message, bot: Bot, lang: str) -> None:
    await send_card(message, *await help_card(bot, lang))


@router.message(Command("settings"))
async def on_settings(message: Message, lang: str) -> None:
    await send_card(message, *await settings_card(message.from_user.id, lang))


@router.message(Command("lang"))
async def on_lang(message: Message, lang: str) -> None:
    await send_card(message, *lang_card(lang))


# ---------- buttons ----------

@router.callback_query(F.data == "noop")
async def on_noop(call: CallbackQuery) -> None:
    await call.answer()


@router.callback_query(F.data.startswith("nav:"))
async def on_nav(call: CallbackQuery, bot: Bot, lang: str) -> None:
    await call.answer()
    where = call.data[4:]
    if where == "help":
        card = await help_card(bot, lang)
    elif where == "settings":
        card = await settings_card(call.from_user.id, lang)
    elif where == "lang":
        card = lang_card(lang)
    else:
        card = await home_card(bot, lang, call.from_user.first_name)
    await turn_card(call, *card)


@router.callback_query(F.data.regexp(r"^set:q:\d+$"))
async def on_set_quality(call: CallbackQuery, lang: str) -> None:
    value = int(call.data.split(":")[2])
    if value not in (0, *QUALITIES):
        await call.answer()
        return
    await db.set_quality(call.from_user.id, value)
    await call.answer(t(lang, "saved_ok"))
    await turn_card(call, *await settings_card(call.from_user.id, lang))


@router.callback_query(F.data.startswith("lang:"))
async def on_lang_pick(call: CallbackQuery) -> None:
    code = call.data.split(":", 1)[1]
    if code not in LANGS:
        await call.answer()
        return
    await db.set_lang(call.from_user.id, code)
    await call.answer(t(code, "saved_ok"))
    await turn_card(call, *await settings_card(call.from_user.id, code))


@router.callback_query(F.data == "sub:check")
async def on_sub_check(call: CallbackQuery, bot: Bot, lang: str) -> None:
    missing = await services.missing_channels(bot, call.from_user.id)
    if missing:
        await call.answer(t(lang, "sub_still"), show_alert=True)
        await turn_card(call, "join", t(lang, "sub_required"), services.subscribe_keyboard(missing, lang))
        return
    await call.answer()
    pending = pending_links.pop(call.from_user.id, None)
    if not pending:
        await turn_card(call, *await home_card(bot, lang, call.from_user.first_name))
        return
    await turn_card(call, "join", t(lang, "sub_ok"), keyboard([btn(t(lang, "b_top"), "top:UZ:0"),
                                                             btn(t(lang, "b_help"), "nav:help")]))
    url, audio = pending
    await process_link(call.message, bot, call.from_user.id, url, lang, audio=audio)


# ---------- groups ----------

@router.my_chat_member(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
                       ChatMemberUpdatedFilter(JOIN_TRANSITION))
async def on_added_to_group(event: ChatMemberUpdated, bot: Bot, lang: str) -> None:
    await bot.send_message(event.chat.id, t(lang, "group_hello"))
