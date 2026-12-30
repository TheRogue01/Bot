"""Shared helpers: forced subscription check, sending results, admin alerts, rate limiting."""
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.types import (
    FSInputFile,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
)

from . import db
from .config import config
from .downloader import QualityList, Result
from .i18n import t
from .ui import BLUE, GREEN, btn, keyboard, link

log = logging.getLogger(__name__)

NOT_MEMBER = {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}

# ---------- forced subscription ----------

_alerted_channels: dict[int, float] = {}


async def missing_channels(bot: Bot, user_id: int) -> list:
    """Active channels the user hasn't joined. Admins are never asked."""
    if user_id in config.admin_ids:
        return []
    missing = []
    for ch in await db.list_channels(active_only=True):
        try:
            member = await bot.get_chat_member(ch["chat_id"], user_id)
            if member.status in NOT_MEMBER:
                missing.append(ch)
        except Exception as e:  # noqa: BLE001 - bot was removed from the channel, etc.
            # Don't lock users out because of a broken channel; tell the admins instead.
            if time.time() - _alerted_channels.get(ch["chat_id"], 0) > 3600:
                _alerted_channels[ch["chat_id"]] = time.time()
                await alert_admins(
                    bot,
                    f"⚠️ Can't check members of channel <b>{ch['title']}</b> ({ch['chat_id']}): {e}\n"
                    "Make sure the bot is still an admin there. Users are not asked to join it until fixed.",
                )
    return missing


def subscribe_keyboard(channels: list, lang: str) -> InlineKeyboardMarkup:
    rows = [[link(t(lang, "join", title=ch["title"]), ch["link"], BLUE)] for ch in channels]
    return keyboard(*rows, [btn(t(lang, "sub_check"), "sub:check", GREEN)])


# ---------- admin alerts ----------

_alert_times: dict[str, float] = {}


async def alert_admins(bot: Bot, text: str, key: str | None = None, every: int = 1800) -> None:
    """Message all admins; with a key, the same alert is sent at most once per `every` seconds."""
    if key:
        if time.time() - _alert_times.get(key, 0) < every:
            return
        _alert_times[key] = time.time()
    for admin_id in config.admin_ids:
        try:
            await bot.send_message(admin_id, text[:4000])
        except Exception:  # noqa: BLE001
            log.warning("Could not alert admin %s", admin_id)


# ---------- rate limiting ----------

_last_request: dict[int, float] = {}


def too_fast(user_id: int) -> bool:
    if user_id in config.admin_ids:
        return False
    now = time.monotonic()
    if now - _last_request.get(user_id, 0) < config.rate_limit_seconds:
        return True
    _last_request[user_id] = now
    return False


MAX_QUEUE = 5
_locks: dict[int, asyncio.Lock] = {}
_queued: dict[int, int] = {}


def queue_full(user_id: int) -> bool:
    return _queued.get(user_id, 0) >= MAX_QUEUE


class UserJob:
    """One download at a time per user; the next ones wait their turn. Gives False when the queue is full."""

    def __init__(self, user_id: int):
        self.user_id = user_id
        self.joined = False

    @property
    def must_wait(self) -> bool:
        return self.user_id in _queued

    async def __aenter__(self) -> bool:
        if queue_full(self.user_id):
            return False
        _queued[self.user_id] = _queued.get(self.user_id, 0) + 1
        try:
            await _locks.setdefault(self.user_id, asyncio.Lock()).acquire()
        except BaseException:
            self._leave()
            raise
        self.joined = True
        return True

    async def __aexit__(self, *exc) -> None:
        if self.joined:
            _locks[self.user_id].release()
            self._leave()

    def _leave(self) -> None:
        _queued[self.user_id] -= 1
        if not _queued[self.user_id]:
            del _queued[self.user_id]
            _locks.pop(self.user_id, None)


# ---------- sending ----------

def video_keyboard(link_id: int, lang: str) -> InlineKeyboardMarkup:
    return keyboard(
        [btn(t(lang, "audio_btn"), f"a:{link_id}", BLUE), btn(t(lang, "music_btn"), f"f:{link_id}")],
        [btn(t(lang, "round_btn"), "rv")],
    )


def song_keyboard(lang: str) -> InlineKeyboardMarkup:
    return keyboard([btn(t(lang, "save_btn"), "lib:add", BLUE), btn(t(lang, "fx_btn"), "fx:menu")])


def _size_label(size: int | None) -> str:
    return f" · {max(1, round(size / 1024 / 1024))} MB" if size else ""


def quality_keyboard(link_id: int, options: QualityList) -> InlineKeyboardMarkup:
    rows = [[btn(f"🎬 {q.height}p{_size_label(q.size)}", f"q:{link_id}:{q.height}")] for q in options.videos]
    if rows:
        rows[-1][0].style = BLUE  # the best quality stands out
    return keyboard(*rows, [btn(f"🎵 MP3{_size_label(options.mp3_size)}", f"a:{link_id}")])


def retry_keyboard(link_id: int, lang: str, what: str) -> InlineKeyboardMarkup:
    return keyboard([btn(t(lang, "retry_btn"), f"r:{link_id}:{what}", BLUE)])


async def send_again(send: Callable[[], Awaitable], key: str) -> bool:
    """Send a file that is already in Telegram, without uploading it. False if Telegram doesn't know it any more.

    A lost connection says nothing about the file, so it stays remembered and only the request is repeated."""
    for last_try in (False, True):
        try:
            await send()
            return True
        except TelegramBadRequest as e:
            log.info("Telegram can't send %s again, so it will be uploaded: %s", key, e)
            await db.cache_drop(key)
            return False
        except TelegramNetworkError:
            if last_try:
                raise
    raise AssertionError("unreachable")


async def send_cached(message: Message, row, caption: str, markup=None) -> Message:
    kind = row["media_type"]
    if kind == "video":
        return await message.reply_video(row["file_id"], caption=caption, reply_markup=markup)
    if kind == "photo":
        return await message.reply_photo(row["file_id"], caption=caption)
    if kind == "document":
        return await message.reply_document(row["file_id"], caption=caption, reply_markup=markup)
    return await message.reply_audio(row["file_id"], caption=caption, reply_markup=markup)


async def send_result(message: Message, result: Result, caption: str, markup=None) -> Message | None:
    """Upload the downloaded files. Returns the sent message when it was a single file (for caching)."""
    files = result.files
    if len(files) == 1:
        f = files[0]
        src = FSInputFile(f.path)
        if f.kind == "video":
            return await message.reply_video(
                src, caption=caption, reply_markup=markup, supports_streaming=True,
                width=f.width, height=f.height, duration=f.duration,
            )
        if f.kind == "photo":
            return await message.reply_photo(src, caption=caption)
        return await message.reply_audio(
            src, caption=caption, reply_markup=markup, title=result.title or None,
            performer=result.performer, duration=f.duration,
        )
    # Carousel: send as albums of up to 10.
    media = []
    for i, f in enumerate(files[:10]):
        cap = caption if i == 0 else None
        if f.kind == "video":
            media.append(InputMediaVideo(media=FSInputFile(f.path), caption=cap, supports_streaming=True,
                                         width=f.width, height=f.height, duration=f.duration))
        else:
            media.append(InputMediaPhoto(media=FSInputFile(f.path), caption=cap))
    await message.reply_media_group(media)
    return None


def file_id_of(sent: Message) -> tuple[str, str] | None:
    if sent.video:
        return sent.video.file_id, "video"
    if sent.photo:
        return sent.photo[-1].file_id, "photo"
    if sent.audio:
        return sent.audio.file_id, "audio"
    if sent.document:  # very large videos may arrive as documents
        return sent.document.file_id, "document"
    return None
