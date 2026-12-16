"""Inline mode: type @bot <link> in any chat.

Flow: the user picks the "Download" result -> a placeholder message is posted -> the bot downloads,
uploads the file to STORAGE_CHAT_ID to get a file_id, then swaps the placeholder for the video.
Needs /setinline and /setinlinefeedback (100%) in @BotFather.
"""
import logging

from aiogram import Bot, Router
from aiogram.types import (
    ChosenInlineResult,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultCachedAudio,
    InlineQueryResultCachedDocument,
    InlineQueryResultCachedPhoto,
    InlineQueryResultCachedVideo,
    InlineQueryResultsButton,
    InputMediaAudio,
    InputMediaPhoto,
    InputMediaVideo,
    InputTextMessageContent,
)

from .. import db, services
from ..config import config
from ..downloader import DownloadFailed, TooBig, download, find_url, normalize, platform_of
from ..i18n import t

log = logging.getLogger(__name__)
router = Router(name="inline")


def _cached_result(row, result_id: str, caption: str):
    fid, kind, title = row["file_id"], row["media_type"], row["title"] or "Video"
    if kind == "video":
        return InlineQueryResultCachedVideo(id=result_id, video_file_id=fid, title=title, caption=caption)
    if kind == "photo":
        return InlineQueryResultCachedPhoto(id=result_id, photo_file_id=fid, caption=caption)
    if kind == "audio":
        return InlineQueryResultCachedAudio(id=result_id, audio_file_id=fid, caption=caption)
    return InlineQueryResultCachedDocument(id=result_id, document_file_id=fid, title=title, caption=caption)


@router.inline_query()
async def on_inline(query: InlineQuery, bot: Bot, lang: str) -> None:
    url = find_url(query.query)
    if not url or platform_of(url) is None:
        await query.answer([], cache_time=5, is_personal=True,
                           button=InlineQueryResultsButton(text=t(lang, "inline_hint"), start_parameter="inline"))
        return

    if await services.missing_channels(bot, query.from_user.id):
        await query.answer([], cache_time=5, is_personal=True,
                           button=InlineQueryResultsButton(text=t(lang, "inline_sub"), start_parameter="subscribe"))
        return

    me = await bot.me()
    caption = t(lang, "caption", bot=me.username)
    norm = normalize(url)
    lid = await db.link_id(norm)

    cached = await db.cache_get(f"{norm}|video")
    if cached:
        await query.answer([_cached_result(cached, f"c{lid}", caption)], cache_time=60, is_personal=True)
        return

    if not config.storage_chat_id:
        # Inline uploads need a storage channel; without one, send people to the bot.
        await query.answer([], cache_time=5, is_personal=True,
                           button=InlineQueryResultsButton(text=t(lang, "inline_open_bot"), start_parameter="inline"))
        return

    placeholder = InlineQueryResultArticle(
        id=f"d{lid}",
        title=t(lang, "inline_download"),
        description=url[:100],
        input_message_content=InputTextMessageContent(message_text=t(lang, "downloading")),
        # A keyboard is required, otherwise Telegram gives no inline_message_id to edit later.
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⏳", url=f"https://t.me/{me.username}")]]
        ),
    )
    await query.answer([placeholder], cache_time=0, is_personal=True)


@router.chosen_inline_result()
async def on_chosen(chosen: ChosenInlineResult, bot: Bot, lang: str) -> None:
    if not chosen.result_id.startswith("d") or not chosen.inline_message_id:
        if chosen.result_id.startswith("c") and (url := await db.link_url(int(chosen.result_id[1:]))):
            await db.log_download(chosen.from_user.id, platform_of(url) or "?", "video")
        return
    url = await db.link_url(int(chosen.result_id[1:]))
    if not url:
        return
    imid = chosen.inline_message_id
    me = await bot.me()
    caption = t(lang, "caption", bot=me.username)
    norm = normalize(url)
    result = None
    try:
        result = await download(url)
        f = result.files[0]
        src = FSInputFile(f.path)
        if f.kind == "video":
            sent = await bot.send_video(config.storage_chat_id, src, supports_streaming=True, width=f.width,
                                        height=f.height, duration=f.duration, request_timeout=services.UPLOAD_TIMEOUT)
            media = InputMediaVideo(media=sent.video.file_id, caption=caption, supports_streaming=True)
        elif f.kind == "photo":
            sent = await bot.send_photo(config.storage_chat_id, src, request_timeout=services.UPLOAD_TIMEOUT)
            media = InputMediaPhoto(media=sent.photo[-1].file_id, caption=caption)
        else:
            sent = await bot.send_audio(config.storage_chat_id, src, request_timeout=services.UPLOAD_TIMEOUT)
            media = InputMediaAudio(media=sent.audio.file_id, caption=caption)
        await bot.edit_message_media(media=media, inline_message_id=imid)
        if len(result.files) == 1 and (fid := services.file_id_of(sent)):
            await db.cache_put(f"{norm}|video", fid[0], fid[1], result.title)
        await db.log_download(chosen.from_user.id, platform_of(url) or "?", "video")
    except TooBig:
        await bot.edit_message_text(text=t(lang, "too_big", mb=config.max_file_mb), inline_message_id=imid)
    except (DownloadFailed, Exception) as e:  # noqa: BLE001
        log.warning("Inline download failed for %s: %s", url, e)
        try:
            await bot.edit_message_text(text=t(lang, "failed"), inline_message_id=imid)
        except Exception:  # noqa: BLE001
            pass
    finally:
        if result:
            result.cleanup()
