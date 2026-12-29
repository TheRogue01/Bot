"""Link downloads (private chats and groups), quality and MP3 buttons, and music search."""
import html
import logging

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .. import db, services
from ..config import config
from ..downloader import (
    QUALITIES,
    DownloadFailed,
    TooBig,
    download,
    find_url,
    list_qualities,
    normalize,
    platform_of,
    search_music,
)
from ..i18n import t

log = logging.getLogger(__name__)
router = Router(name="download")

# Link a user sent before joining the required channels; processed after they tap "Check".
pending_links: dict[int, tuple[str, bool]] = {}


async def gate(message: Message, bot: Bot, user_id: int, lang: str, url: str | None = None, audio: bool = False) -> bool:
    """Forced subscription. Returns True if the user may continue."""
    missing = await services.missing_channels(bot, user_id)
    if not missing:
        return True
    if url:
        pending_links[user_id] = (url, audio)
    await message.answer(t(lang, "sub_required"), reply_markup=services.subscribe_keyboard(missing, lang))
    return False


async def report_failure(message: Message, bot: Bot, platform: str, url: str, error: Exception, lang: str,
                         quiet: bool = False) -> None:
    """Tell the user a download failed, and the admins why."""
    if isinstance(error, TooBig):
        if not quiet:
            await message.reply(t(lang, "too_big", mb=config.max_file_mb))
        return
    if isinstance(error, DownloadFailed):
        log.warning("Download failed for %s: %s", url, error)
        await services.alert_admins(
            bot,
            f"⚠️ <b>{platform}</b> downloads are failing.\n<code>{html.escape(str(error)[:500])}</code>\n"
            f"URL: {html.escape(url)}\nTry updating yt-dlp or adding cookies.",
            key=f"fail:{platform}",
        )
    else:  # upload errors etc.
        log.error("Sending failed for %s", url, exc_info=error)
        await services.alert_admins(bot, f"⚠️ Upload error: <code>{html.escape(repr(error)[:500])}</code>",
                                    key="upload")
    if not quiet:
        await message.reply(t(lang, "failed"))


async def _delete(status: Message | None) -> None:
    if status:
        try:
            await status.delete()
        except Exception:  # noqa: BLE001
            pass


async def offer_qualities(message: Message, bot: Bot, user_id: int, url: str, lang: str) -> None:
    """Reply with one button per available quality, with file sizes."""
    lid = await db.link_id(normalize(url))
    with services.UserJob(user_id) as free:
        if not free:
            await message.reply(t(lang, "busy"))
            return
        status = await message.reply(t(lang, "checking"))
        try:
            options = await list_qualities(url)
            title = html.escape(options.title[:200])
            await message.reply(f"<b>{title}</b>\n\n{t(lang, 'choose_quality')}",
                                reply_markup=services.quality_keyboard(lid, options))
        except Exception as e:  # noqa: BLE001
            await report_failure(message, bot, "youtube", url, e, lang)
        finally:
            await _delete(status)


async def process_link(message: Message, bot: Bot, user_id: int, url: str, lang: str,
                       audio: bool = False, quiet: bool = False, quality: int | None = None) -> None:
    """Download `url` and reply to `message`. quiet=True (groups) means no error messages."""
    platform = platform_of(url)
    if platform is None:
        if not quiet:
            await message.reply(t(lang, "unsupported"))
        return
    if platform == "youtube" and not audio and not quiet and quality is None:
        await offer_qualities(message, bot, user_id, url, lang)
        return

    me = await bot.me()
    caption = t(lang, "caption", bot=me.username)
    norm = normalize(url)
    lid = await db.link_id(norm)
    kind = "audio" if audio else "video"
    key = f"{norm}|{kind}" + (f":{quality}" if quality and not audio else "")
    markup = None if audio else services.audio_keyboard(lid, lang)

    cached = await db.cache_get(key)
    if cached:
        try:
            await services.send_cached(message, cached, caption, markup)
            await db.log_download(user_id, platform, kind)
            return
        except Exception:  # noqa: BLE001 - file_id expired; download again
            await db.cache_drop(key)

    with services.UserJob(user_id) as free:
        if not free:
            if not quiet:
                await message.reply(t(lang, "busy"))
            return
        status = None if quiet else await message.reply(t(lang, "downloading"))
        await bot.send_chat_action(message.chat.id, "upload_voice" if audio else "upload_video")
        result = None
        try:
            result = await download(url, audio=audio, quality=quality)
            sent = await services.send_result(message, result, caption, markup)
            if sent and (fid := services.file_id_of(sent)):
                await db.cache_put(key, fid[0], fid[1], result.title)
            await db.log_download(user_id, platform, kind)
        except Exception as e:  # noqa: BLE001
            await report_failure(message, bot, platform, url, e, lang, quiet)
        finally:
            if result:
                result.cleanup()
            await _delete(status)


# ---------- private chat: links ----------

@router.message(F.chat.type == ChatType.PRIVATE, F.text.func(find_url))
async def on_private_link(message: Message, bot: Bot, lang: str) -> None:
    url = find_url(message.text)
    if services.too_fast(message.from_user.id):
        await message.reply(t(lang, "slow_down"))
        return
    if not await gate(message, bot, message.from_user.id, lang, url):
        return
    await process_link(message, bot, message.from_user.id, url, lang)


# ---------- groups: turn shared links into videos ----------

@router.message(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}), F.text.func(find_url))
async def on_group_link(message: Message, bot: Bot, lang: str) -> None:
    url = find_url(message.text)
    if platform_of(url) is None or message.from_user is None:
        return
    await process_link(message, bot, message.from_user.id, url, lang, quiet=True)


# ---------- MP3 button ----------

@router.callback_query(F.data.startswith("a:"))
async def on_audio_button(call: CallbackQuery, bot: Bot, lang: str) -> None:
    url = await db.link_url(int(call.data[2:]))
    await call.answer()
    if not url or call.message is None:
        return
    if call.message.chat.type == ChatType.PRIVATE:
        if not await gate(call.message, bot, call.from_user.id, lang, url, audio=True):
            return
    await process_link(call.message, bot, call.from_user.id, url, lang, audio=True)


# ---------- quality buttons ----------

@router.callback_query(F.data.regexp(r"^q:\d+:\d+$"))
async def on_quality_button(call: CallbackQuery, bot: Bot, lang: str) -> None:
    _, lid, quality = call.data.split(":")
    url = await db.link_url(int(lid))
    await call.answer()
    if not url or call.message is None or int(quality) not in QUALITIES:
        return
    if not await gate(call.message, bot, call.from_user.id, lang, url):
        return
    await process_link(call.message, bot, call.from_user.id, url, lang, quality=int(quality))


# ---------- music search: any other text in a private chat ----------

def _fmt_duration(sec: int) -> str:
    return f"{sec // 60}:{sec % 60:02d}"


@router.message(F.chat.type == ChatType.PRIVATE, F.text, ~F.text.startswith("/"))
async def on_search(message: Message, bot: Bot, lang: str) -> None:
    query = message.text.strip()[:100]
    if services.too_fast(message.from_user.id):
        await message.reply(t(lang, "slow_down"))
        return
    if not await gate(message, bot, message.from_user.id, lang):
        return
    status = await message.reply(t(lang, "searching"))
    try:
        tracks = await search_music(query)
    except Exception:  # noqa: BLE001
        log.exception("Search failed")
        tracks = []
    if not tracks:
        await status.edit_text(t(lang, "no_results"))
        return
    rows = [
        [InlineKeyboardButton(
            text=f"🎵 {tr.title[:45]} · {_fmt_duration(tr.duration)}",
            callback_data=f"m:{tr.video_id}",
        )]
        for tr in tracks
    ]
    await status.edit_text(
        t(lang, "results", query=html.escape(query)),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("m:"))
async def on_track(call: CallbackQuery, bot: Bot, lang: str) -> None:
    video_id = call.data[2:]
    await call.answer()
    if call.message is None:
        return
    url = f"https://www.youtube.com/watch?v={video_id}"
    if not await gate(call.message, bot, call.from_user.id, lang, url, audio=True):
        return
    await process_link(call.message, bot, call.from_user.id, url, lang, audio=True)
