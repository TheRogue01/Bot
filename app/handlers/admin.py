"""Admin panel (/admin): statistics, broadcast, forced-subscription channels, bans."""
import asyncio
import html
import logging
import re

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardMarkup,
    InputProfilePhotoStatic,
    Message,
    MessageOriginChannel,
)

from .. import db
from ..config import config
from ..i18n import t
from ..ui import ASSETS, BLUE, GREEN, RED, btn, edit_text, platform_name

log = logging.getLogger(__name__)
router = Router(name="admin")
router.message.filter(F.from_user.id.in_(config.admin_ids), F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.from_user.id.in_(config.admin_ids))


_running: set[asyncio.Task] = set()


class AdminState(StatesGroup):
    broadcast = State()
    broadcast_confirm = State()
    add_channel = State()
    ban = State()


MAIN_KB = InlineKeyboardMarkup(inline_keyboard=[
    [btn("📊 Statistics", "adm:stats", BLUE), btn("📢 Broadcast", "adm:bc", BLUE)],
    [btn("📡 Required channels", "adm:ch"), btn("🚫 Ban / unban", "adm:ban")],
    [btn("🎨 Bot profile", "adm:look")],
])
BACK_KB = InlineKeyboardMarkup(inline_keyboard=[[btn("⬅️ Back", "adm:home")]])
CANCEL_KB = InlineKeyboardMarkup(inline_keyboard=[[btn("✖️ Cancel", "adm:home")]])


@router.message(Command("admin"))
async def admin_home(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("🛠 <b>Admin panel</b>", reply_markup=MAIN_KB)


@router.callback_query(F.data == "adm:home")
async def admin_home_cb(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer()
    await edit_text(call.message, "🛠 <b>Admin panel</b>", reply_markup=MAIN_KB)


# ---------- statistics ----------

@router.callback_query(F.data == "adm:stats")
async def admin_stats(call: CallbackQuery) -> None:
    s = await db.stats()
    platforms = "\n".join(f"  • {platform_name(p)}: {n}" for p, n in s["by_platform"]) or "  —"
    text = (
        "📊 <b>Statistics</b>\n\n"
        f"👥 Users: <b>{s['users_total']}</b>\n"
        f"🆕 New in 24h: <b>{s['users_new_24h']}</b>\n"
        f"🔥 Active in 24h: <b>{s['users_active_24h']}</b>\n"
        f"📅 Active in 7 days: <b>{s['users_active_7d']}</b>\n"
        f"⛔ Blocked the bot: {s['users_blocked']} · Banned: {s['users_banned']}\n\n"
        f"📥 Downloads: <b>{s['downloads_total']}</b> (24h: {s['downloads_24h']})\n"
        f"By platform:\n{platforms}"
    )
    await call.answer()
    await edit_text(call.message, text, reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[btn("🔄 Refresh", "adm:stats"), btn("⬅️ Back", "adm:home")]]))


# ---------- broadcast ----------

@router.callback_query(F.data == "adm:bc")
async def broadcast_start(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminState.broadcast)
    await call.answer()
    await edit_text(
        call.message, "📢 Send the message to broadcast: text, photo, video or anything else. "
        "It will be copied to every user exactly as sent.", reply_markup=CANCEL_KB)


@router.message(AdminState.broadcast)
async def broadcast_preview(message: Message, state: FSMContext) -> None:
    await state.update_data(chat_id=message.chat.id, message_id=message.message_id)
    await state.set_state(AdminState.broadcast_confirm)
    count = len(await db.broadcast_targets())
    await message.answer(f"Send this to <b>{count}</b> users?", reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[btn("✅ Send", "bc:go", GREEN), btn("✖️ Cancel", "adm:home")]]))


@router.callback_query(AdminState.broadcast_confirm, F.data == "bc:go")
async def broadcast_go(call: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    await state.clear()
    await call.answer()
    await edit_text(call.message, "📤 Broadcast started. I'll report when it's done.")
    task = asyncio.create_task(_broadcast(bot, call.from_user.id, data["chat_id"], data["message_id"]))
    _running.add(task)  # without a reference Python may drop the task halfway
    task.add_done_callback(_running.discard)


async def _broadcast(bot: Bot, admin_id: int, from_chat: int, message_id: int) -> None:
    ok = failed = 0
    for user_id in await db.broadcast_targets():
        for _ in range(3):
            try:
                await bot.copy_message(user_id, from_chat, message_id)
                ok += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except TelegramForbiddenError:
                await db.mark_blocked(user_id)
                failed += 1
                break
            except Exception:  # noqa: BLE001
                failed += 1
                break
        await asyncio.sleep(0.05)  # stay under Telegram's ~30 messages/second limit
    await bot.send_message(admin_id, f"✅ Broadcast finished.\nDelivered: <b>{ok}</b>\nFailed: <b>{failed}</b>")


# ---------- required channels ----------

async def _channels_view() -> tuple[str, InlineKeyboardMarkup]:
    channels = await db.list_channels()
    lines = ["📡 <b>Required channels</b>\nUsers must join every active channel before downloading.\n"]
    rows = []
    for ch in channels:
        mark = "🟢" if ch["active"] else "⏸"
        lines.append(f"{mark} <a href=\"{ch['link']}\">{html.escape(ch['title'])}</a>")
        rows.append([
            btn(f"{'⏸ Pause' if ch['active'] else '▶️ Resume'}: {ch['title'][:20]}", f"ch:t:{ch['chat_id']}"),
            btn("🗑", f"ch:d:{ch['chat_id']}", RED),
        ])
    if not channels:
        lines.append("No channels yet. Everyone can use the bot freely.")
    rows.append([btn("➕ Add channel", "ch:add", GREEN)])
    rows.append([btn("⬅️ Back", "adm:home")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "adm:ch")
async def channels_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text, kb = await _channels_view()
    await call.answer()
    await edit_text(call.message, text, reply_markup=kb)


@router.callback_query(F.data.startswith("ch:t:"))
async def channel_toggle(call: CallbackQuery) -> None:
    await db.toggle_channel(int(call.data[5:]))
    text, kb = await _channels_view()
    await call.answer("Updated")
    await edit_text(call.message, text, reply_markup=kb)


@router.callback_query(F.data.startswith("ch:d:"))
async def channel_delete(call: CallbackQuery) -> None:
    await db.remove_channel(int(call.data[5:]))
    text, kb = await _channels_view()
    await call.answer("Removed")
    await edit_text(call.message, text, reply_markup=kb)


@router.callback_query(F.data == "ch:add")
async def channel_add_start(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminState.add_channel)
    await call.answer()
    await edit_text(
        call.message, "➕ <b>Add a required channel</b>\n\n"
        "1. Add this bot to the channel as an <b>admin</b> (it needs the \"Invite users\" right for private channels).\n"
        "2. Then send me one of these:\n"
        "• the channel's @username or t.me link\n"
        "• the channel ID, like <code>-1001234567890</code>\n"
        "• or forward any post from the channel",
        reply_markup=CANCEL_KB)


def _channel_ref(message: Message) -> str | int | None:
    if isinstance(message.forward_origin, MessageOriginChannel):
        return message.forward_origin.chat.id
    text = (message.text or "").strip()
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    m = re.search(r"(?:t\.me/|@)([A-Za-z0-9_]{4,})", text)
    return f"@{m.group(1)}" if m else None


@router.message(AdminState.add_channel)
async def channel_add(message: Message, state: FSMContext, bot: Bot) -> None:
    ref = _channel_ref(message)
    if ref is None:
        await message.answer("I couldn't find a channel in that. Send @username, an ID or forward a post.",
                             reply_markup=CANCEL_KB)
        return
    try:
        chat = await bot.get_chat(ref)
        me = await bot.get_chat_member(chat.id, (await bot.me()).id)
    except TelegramBadRequest as e:
        await message.answer(f"❌ I can't access that channel ({html.escape(e.message)}). "
                             "Add the bot as an admin first, then try again.", reply_markup=CANCEL_KB)
        return
    if me.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR):
        await message.answer("❌ The bot is not an admin in that channel yet. Make it an admin, then send it again.",
                             reply_markup=CANCEL_KB)
        return
    if chat.username:
        link = f"https://t.me/{chat.username}"
    else:
        link = chat.invite_link
        if not link:
            try:
                link = (await bot.create_chat_invite_link(chat.id, name="Required subscription")).invite_link
            except TelegramBadRequest:
                await message.answer("❌ It's a private channel and I can't make an invite link. "
                                     "Give the bot the \"Invite users\" admin right and try again.",
                                     reply_markup=CANCEL_KB)
                return
    await db.add_channel(chat.id, chat.title or str(chat.id), link)
    await state.clear()
    text, kb = await _channels_view()
    await message.answer(f"✅ Added <b>{html.escape(chat.title or '')}</b>.\n\n{text}", reply_markup=kb)


# ---------- profile picture and description ----------

@router.callback_query(F.data == "adm:look")
async def look_start(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.answer_photo(
        FSInputFile(ASSETS / "avatar.jpg"),
        caption="🎨 <b>Bot profile</b>\n\nThis sets the picture above as the bot's profile photo, and fills in its "
                "description in Uzbek, Russian and English. It replaces what you set in @BotFather.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [btn("✅ Apply", "look:go", GREEN), btn("✖️ Cancel", "look:no")]]))


@router.callback_query(F.data == "look:no")
async def look_cancel(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.delete()


@router.callback_query(F.data == "look:go")
async def look_apply(call: CallbackQuery, bot: Bot) -> None:
    await call.answer()
    try:
        await bot.set_my_profile_photo(photo=InputProfilePhotoStatic(photo=FSInputFile(ASSETS / "avatar.jpg")))
        for code in (None, "uz", "ru", "en"):
            text = t(code or config.default_lang, "share_text")
            await bot.set_my_short_description(short_description=text, language_code=code)
            await bot.set_my_description(description=text, language_code=code)
    except Exception as e:  # noqa: BLE001 - e.g. an old Bot API server without this feature
        log.exception("Profile update failed")
        await call.message.edit_caption(caption=f"❌ It didn't work: {html.escape(str(e)[:500])}\n\n"
                                                "You can set the picture by hand in @BotFather with /setuserpic.")
        return
    await call.message.edit_caption(caption="✅ Done. Telegram can take a few minutes to show it everywhere.")


# ---------- ban / unban ----------

@router.callback_query(F.data == "adm:ban")
async def ban_start(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminState.ban)
    await call.answer()
    await edit_text(
        call.message, "🚫 Send a user ID to ban them, or <code>-ID</code> to unban.\n"
        "You can also use /ban ID and /unban ID at any time.", reply_markup=CANCEL_KB)


@router.message(AdminState.ban)
async def ban_input(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not re.fullmatch(r"-?\d+", text):
        await message.answer("Send a numeric user ID.", reply_markup=CANCEL_KB)
        return
    unban = text.startswith("-")
    await state.clear()
    await _set_ban(message, int(text.lstrip("-")), not unban)


@router.message(Command("ban", "unban"))
async def ban_command(message: Message, command: CommandObject) -> None:
    if not command.args or not command.args.strip().isdigit():
        await message.answer(f"Usage: /{command.command} USER_ID")
        return
    await _set_ban(message, int(command.args.strip()), command.command == "ban")


async def _set_ban(message: Message, user_id: int, banned: bool) -> None:
    if user_id in config.admin_ids:
        await message.answer("You can't ban an admin.", reply_markup=BACK_KB)
        return
    found = await db.set_banned(user_id, banned)
    if not found:
        await message.answer("That user hasn't used the bot.", reply_markup=BACK_KB)
        return
    await message.answer(f"{'🚫 Banned' if banned else '✅ Unbanned'} <code>{user_id}</code>.", reply_markup=BACK_KB)
