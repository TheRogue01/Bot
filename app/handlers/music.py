"""Find the song in a video: the "Find music" button, and media sent to the bot."""
import html
import logging
import os
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message

from .. import db, services
from ..config import config
from ..downloader import download, platform_of, search_music
from ..i18n import t
from ..recognize import recognize
from .download import _delete, gate, process_link, report_failure

log = logging.getLogger(__name__)
router = Router(name="music")

# Telegram's own servers only let bots fetch files up to 20 MB. A local Bot API server has no such limit.
CLOUD_FETCH_LIMIT_MB = 20


async def _find_and_send(message: Message, bot: Bot, user_id: int, lang: str,
                         find: Callable[[], Awaitable[str | None]], source: str, platform: str) -> None:
    """Run `find` to name the song, then send the full song as MP3."""
    with services.UserJob(user_id) as free:
        if not free:
            await message.reply(t(lang, "busy"))
            return
        status = await message.reply(t(lang, "recognizing"))
        try:
            song = await find()
            tracks = await search_music(song, limit=1) if song else []
        except Exception as e:  # noqa: BLE001
            await report_failure(message, bot, platform, source, e, lang)
            return
        finally:
            await _delete(status)
    if not song:
        await message.reply(t(lang, "music_not_found"))
        return
    await message.reply(t(lang, "music_found", song=html.escape(song)))
    if tracks:
        url = f"https://www.youtube.com/watch?v={tracks[0].video_id}"
        await process_link(message, bot, user_id, url, lang, audio=True)


@router.callback_query(F.data.regexp(r"^f:\d+$"))
async def on_find_button(call: CallbackQuery, bot: Bot, lang: str) -> None:
    url = await db.link_url(int(call.data[2:]))
    await call.answer()
    if not url or call.message is None:
        return
    if call.message.chat.type == ChatType.PRIVATE and not await gate(call.message, bot, call.from_user.id, lang):
        return

    async def find() -> str | None:
        result = await download(url, audio=True)
        try:
            return await recognize(result.files[0].path)
        finally:
            result.cleanup()

    await _find_and_send(call.message, bot, call.from_user.id, lang, find, url, platform_of(url) or "?")


@router.message(F.chat.type == ChatType.PRIVATE, F.video | F.audio | F.voice | F.video_note)
async def on_media(message: Message, bot: Bot, lang: str) -> None:
    user_id = message.from_user.id
    if services.too_fast(user_id):
        await message.reply(t(lang, "slow_down"))
        return
    if not await gate(message, bot, user_id, lang):
        return
    media = message.video or message.audio or message.voice or message.video_note
    limit = config.max_file_mb if config.bot_api_url else CLOUD_FETCH_LIMIT_MB
    if (media.file_size or 0) > limit * 1024 * 1024:
        await message.reply(t(lang, "too_big", mb=limit))
        return

    async def find() -> str | None:
        fd, path = tempfile.mkstemp()
        os.close(fd)
        try:
            file = await bot.get_file(media.file_id, request_timeout=services.UPLOAD_TIMEOUT)
            await bot.download_file(file.file_path, destination=path, timeout=services.UPLOAD_TIMEOUT)
            if config.bot_api_url:
                # The local Bot API server keeps its own copy; remove it so the disk doesn't fill up.
                Path(file.file_path).unlink(missing_ok=True)
            return await recognize(path)
        finally:
            os.unlink(path)

    await _find_and_send(message, bot, user_id, lang, find, "file sent by a user", "telegram")
