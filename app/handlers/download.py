"""Link downloads (private chats and groups), and the quality, MP3 and "Try again" buttons."""
import html
import logging
import re
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import CallbackQuery, Message, Video
from aiogram.utils.chat_action import ChatActionSender

from .. import db, media, services, songs
from ..config import config
from ..downloader import (
    AUDIO_ONLY,
    QUALITIES,
    URL_RE,
    DownloadFailed,
    Result,
    TooBig,
    download,
    list_qualities,
    normalize,
    platform_of,
)
from ..i18n import t
from ..ui import Progress, send_card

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
    await send_card(message, "join", t(lang, "sub_required"), services.subscribe_keyboard(missing, lang))
    return False


# Problems with the post itself: nothing to fix on our side, so admins aren't alerted. The first match wins.
POST_PROBLEMS = (
    # YouTube says "Video unavailable ... try again later" when it limits us: the video itself is fine.
    (None, re.compile(r"try again later", re.I)),
    ("err_live", re.compile(r"live stream|live event will begin|premieres in", re.I)),
    ("err_restricted", re.compile(r"isn.t available to everyone|certain audiences|available in your (?:country|region)"
                                  r"|geo.?restrict|from your location|blocked it (in|on)", re.I)),
    ("err_age", re.compile(r"confirm your age|age.restricted|inappropriate for some users", re.I)),
    ("err_private", re.compile(r"\bprivate (video|account|post|profile|user)|video is private|account is private"
                               r"|members.only|only available to followers", re.I)),
    ("err_gone", re.compile(r"HTTP Error 404|does not exist|has been (removed|deleted)|no longer available"
                            r"|video unavailable|video is unavailable|been terminated", re.I)),
)


def post_problem(error: Exception) -> str | None:
    """Text key that explains what is wrong with the post, or None if the download itself broke."""
    for key, pattern in POST_PROBLEMS:
        if pattern.search(str(error)):
            return key
    return None


async def report_failure(message: Message, bot: Bot, platform: str, url: str, error: Exception, lang: str,
                         quiet: bool = False, retry: str | None = None) -> None:
    """Tell the user a download failed, and the admins why. retry = what the "Try again" button repeats."""
    if isinstance(error, TooBig):
        if not quiet:
            await message.reply(t(lang, "too_big", mb=config.max_file_mb))
        return
    problem = post_problem(error) if isinstance(error, DownloadFailed) else None
    if problem:
        log.info("Can't open %s: %s", url, error)
        if not quiet:
            await message.reply(t(lang, problem))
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
        markup = None
        if retry and platform_of(url):
            markup = services.retry_keyboard(await db.link_id(normalize(url)), lang, retry)
        await message.reply(t(lang, "failed"), reply_markup=markup)


async def _delete(status: Message | None) -> None:
    if status:
        try:
            await status.delete()
        except Exception:  # noqa: BLE001
            pass


async def offer_qualities(message: Message, bot: Bot, user_id: int, url: str, lang: str) -> None:
    """Reply with one button per available quality, with file sizes."""
    lid = await db.link_id(normalize(url))
    status = await message.reply(t(lang, "checking"))
    try:
        options = await list_qualities(url)
        title = html.escape(options.title[:200])
        await message.reply(f"<b>{title}</b>\n{t(lang, 'choose_quality')}",
                            reply_markup=services.quality_keyboard(lid, options))
    except Exception as e:  # noqa: BLE001
        await report_failure(message, bot, "youtube", url, e, lang, retry="v")
    finally:
        await _delete(status)


async def _get(bot: Bot, url: str, audio: bool, song: bool, quality: int | None, report,
               source: Video | None) -> Result:
    """Try the ways to get this file, from the most dependable to the least."""
    if audio and source:
        try:
            return await media.extract_song(bot, source, await db.cached_title(normalize(url)))
        except Exception as e:  # noqa: BLE001 - too big to fetch, or no sound in it
            log.info("Couldn't use the video in Telegram for %s: %r", url, e)
    if song:
        return await songs.fetch(url, report)
    return await download(url, audio=audio, quality=quality, progress=report)


async def process_link(message: Message, bot: Bot, user_id: int, url: str, lang: str,
                       audio: bool = False, quiet: bool = False, quality: int | None = None,
                       source: Video | None = None, song: bool = False, search_seconds: float = 0) -> None:
    """Download `url` and reply to `message`. quiet=True (groups) means no error messages.

    source = the same video in Telegram; an MP3 is then made from it without asking the site again.
    song = picked from a list, so it is sent as it is on the site (M4A), which is faster than making an MP3.
    """
    platform = platform_of(url)
    if platform is None:
        if not quiet:
            await message.reply(t(lang, "unsupported"))
        return
    started = time.monotonic()
    audio = audio or song or platform in AUDIO_ONLY
    by_setting = False
    if platform == "youtube" and not audio and not quiet and quality is None:
        quality = await db.get_quality(user_id)
        by_setting = bool(quality)
        if not quality:
            await offer_qualities(message, bot, user_id, url, lang)
            return

    me = await bot.me()
    caption = t(lang, "caption", bot=me.username)
    norm = normalize(url)
    lid = await db.link_id(norm)
    kind = "audio" if audio else "video"
    key = f"{norm}|song" if song else f"{norm}|{kind}" + (f":{quality}" if quality and not audio else "")
    markup = services.song_keyboard(lang) if audio else services.video_keyboard(lid, lang)

    async def from_cache() -> bool:
        cached = await db.cache_get(key) or (await db.cache_get(f"{norm}|audio") if song else None)
        if not cached:
            return False
        if not await services.send_again(lambda: services.send_cached(message, cached, caption, markup), cached["key"]):
            return False
        log.info("Sent %s (%s) from Telegram's own copy in %.1f s", url, "song" if song else kind,
                 search_seconds + time.monotonic() - started)
        await db.log_download(user_id, platform, kind)
        return True

    retry = "s" if song else "a" if audio else str(quality or "v")
    try:
        if await from_cache():
            return
    except Exception as e:  # noqa: BLE001
        await report_failure(message, bot, platform, url, e, lang, quiet, retry=retry)
        return

    job = services.UserJob(user_id)
    waited = job.must_wait
    progress = None if quiet else Progress(message, lang, platform, waited)
    if progress and not services.queue_full(user_id):
        await progress.show()
    result = None
    too_big = False
    try:
        async with job as free:
            if not free:
                if not quiet:
                    await message.reply(t(lang, "busy"))
                return
            if waited and await from_cache():  # the same link was just ahead in the queue
                return
            if progress:
                await progress.begin()
            action = "upload_voice" if audio else "upload_video"
            async with ChatActionSender(bot=bot, chat_id=message.chat.id, action=action):
                begun = time.monotonic()
                result = await _get(bot, url, audio, song, quality, progress.report if progress else None, source)
                got = time.monotonic()
                try:
                    sent = await services.send_result(message, result, caption, markup)
                except TelegramNetworkError as e:  # the file is still here, so only the upload is repeated
                    log.warning("Upload of %s broke, trying once more: %s", url, e)
                    sent = await services.send_result(message, result, caption, markup)
            steps = {"search": search_seconds, "own queue": begun - started, **result.timings, "all fetching": got - begun,
                     "upload": time.monotonic() - got}
            log.info("Sent %s (%s) in %.1f s: %s", url, "song" if song else kind,
                     search_seconds + time.monotonic() - started,
                     ", ".join(f"{name} {seconds:.1f}" for name, seconds in steps.items()))
            if sent and (fid := services.file_id_of(sent)):
                await db.cache_put(key, fid[0], fid[1], result.title)
            await db.log_download(user_id, platform, kind)
    except Exception as e:  # noqa: BLE001
        too_big = isinstance(e, TooBig) and by_setting
        if not too_big:
            await report_failure(message, bot, platform, url, e, lang, quiet, retry=retry)
    finally:
        if result:
            result.cleanup()
        if progress:
            await progress.close()
    if too_big:  # the quality from Settings doesn't fit this video, so let the user pick a smaller one
        await offer_qualities(message, bot, user_id, url, lang)


MAX_LINKS = 5


def message_urls(message: Message) -> list[str]:
    """Links in a message or a caption, also ones hidden behind text or typed without https://."""
    text = message.text or message.caption or ""
    found = []
    for e in message.entities or message.caption_entities or []:
        if e.type == "text_link" and e.url and platform_of(e.url):
            found.append(e.url)
        elif e.type == "url":
            raw = e.extract_from(text)
            if "://" in raw:
                found.append(raw)
            elif platform_of(f"https://{raw}"):  # anything else may be part of a song name, like "feat.me"
                found.append(f"https://{raw}")
    found = found or [u.rstrip(").,!?") for u in URL_RE.findall(text)]
    return list(dict.fromkeys(found))[:MAX_LINKS]


def has_urls(message: Message) -> bool:
    return bool(message_urls(message))


# ---------- private chat: links ----------

@router.message(F.chat.type == ChatType.PRIVATE, F.text | F.photo, has_urls)
async def on_private_link(message: Message, bot: Bot, lang: str) -> None:
    urls = message_urls(message)
    if not await gate(message, bot, message.from_user.id, lang, urls[0]):
        return
    # Links to sites the bot doesn't know are ignored when there is a good one next to them.
    for url in [u for u in urls if platform_of(u)] or urls[:1]:
        await process_link(message, bot, message.from_user.id, url, lang)


# ---------- groups: turn shared links into videos ----------

@router.message(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}), F.text | F.photo, has_urls)
async def on_group_link(message: Message, bot: Bot, lang: str) -> None:
    if message.from_user is None:
        return
    for url in message_urls(message):
        if platform_of(url):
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
    await process_link(call.message, bot, call.from_user.id, url, lang, audio=True, source=call.message.video)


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


# ---------- "Try again" ----------

@router.callback_query(F.data.regexp(r"^r:\d+:(a|s|v|\d+)$"))
async def on_retry(call: CallbackQuery, bot: Bot, lang: str) -> None:
    _, lid, what = call.data.split(":")
    url = await db.link_url(int(lid))
    await call.answer()
    if not url or not await gate(call.message, bot, call.from_user.id, lang, url):
        return
    await _delete(call.message)
    # Answer the message with the link again if there is one, because ours is gone now.
    target = call.message.reply_to_message or call.message
    await process_link(target, bot, call.from_user.id, url, lang, audio=what == "a", song=what == "s",
                       quality=int(what) if what.isdigit() else None)
