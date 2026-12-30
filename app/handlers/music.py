"""Everything about songs: search, recognition, charts, saved songs, effects and round videos."""
import html
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command
from aiogram.types import CallbackQuery, FSInputFile, Message
from aiogram.utils.chat_action import ChatActionSender

from .. import charts, db, media, services, songs
from ..downloader import TooBig, Track, download, platform_of
from ..i18n import t
from ..recognize import RecognitionBusy, recognize
from ..ui import BLUE, GREEN, PAGE, RED, btn, edit_text, keyboard, number_rows, page_row, send_card, song_lines, turn_card
from .download import _delete, gate, process_link, report_failure

log = logging.getLogger(__name__)
router = Router(name="music")


async def send_song(message: Message, bot: Bot, user_id: int, lang: str, song: str) -> None:
    """Find a song by name and send it."""
    started = time.monotonic()
    if row := await db.track_of(song):
        track = Track(row["track_id"], song, "", row["duration"])
    else:
        try:
            tracks = await songs.search(song, limit=1)
        except Exception as e:  # noqa: BLE001
            await report_failure(message, bot, "youtube", song, e, lang)
            return
        if not tracks:
            await message.reply(t(lang, "no_results"))
            return
        track = tracks[0]
        await db.remember_track(song, track.video_id, track.duration)
    songs.remember([track], name=song)
    await process_link(message, bot, user_id, songs.address(track.video_id), lang, song=True,
                       search_seconds=time.monotonic() - started)


# ---------- recognition ----------

_named: OrderedDict[str, str] = OrderedDict()  # songs named before, so the same file isn't sent to Shazam again


async def _find_and_send(message: Message, bot: Bot, user_id: int, lang: str, find: Callable[[], Awaitable[str | None]],
                         key: str, platform: str, retry: str) -> None:
    """Run `find` to name the song, then send the full song. key = the link or file, retry = data of "Try again"."""
    status = await message.reply(t(lang, "recognizing"))
    try:
        async with services.UserJob(user_id) as free:
            if not free:
                await message.reply(t(lang, "busy"))
                return
            song = _named.get(key) or await find()
    except RecognitionBusy as e:
        log.warning("Couldn't name the song in %s: %s", key, e)
        await services.alert_admins(bot, f"⚠️ Song recognition isn't working: <code>{html.escape(str(e))}</code>",
                                    key="recognize")
        await message.reply(t(lang, "recognize_busy"), reply_markup=keyboard([btn(t(lang, "retry_btn"), retry, BLUE)]))
        return
    except Exception as e:  # noqa: BLE001
        await report_failure(message, bot, platform, key, e, lang)
        return
    finally:
        await _delete(status)
    if not song:
        await message.reply(t(lang, "music_not_found"))
        return
    _named[key] = song
    while len(_named) > 2000:
        _named.popitem(last=False)
    await message.reply(t(lang, "music_found", song=html.escape(song)))
    await send_song(message, bot, user_id, lang, song)


@router.callback_query(F.data.regexp(r"^f:\d+$"))
async def on_find_button(call: CallbackQuery, bot: Bot, lang: str) -> None:
    url = await db.link_url(int(call.data[2:]))
    await call.answer()
    if not url:
        return
    if call.message.chat.type == ChatType.PRIVATE and not await gate(call.message, bot, call.from_user.id, lang):
        return

    message = call.message
    if not message.video and message.reply_to_message:  # "Try again" under our answer to the video
        await _delete(message)
        message = message.reply_to_message

    async def find() -> str | None:
        if message.video:
            try:
                async with media.fetched(bot, message.video) as path:
                    return await recognize(path)
            except RecognitionBusy:
                raise
            except Exception as e:  # noqa: BLE001 - e.g. too big to fetch: ask the site instead
                log.info("Couldn't use the video in Telegram for %s: %r", url, e)
        result = await download(url, audio=True)
        try:
            return await recognize(result.files[0].path)
        finally:
            result.cleanup()

    await _find_and_send(message, bot, call.from_user.id, lang, find, url, platform_of(url) or "?", call.data)


@router.message(F.chat.type == ChatType.PRIVATE, F.video | F.audio | F.voice | F.video_note)
async def on_media(message: Message, bot: Bot, lang: str) -> None:
    user_id = message.from_user.id
    if services.too_fast(user_id):
        await message.reply(t(lang, "slow_down"))
        return
    if await gate(message, bot, user_id, lang):
        await _name_file(message, bot, user_id, lang)


@router.callback_query(F.data == "again")
async def on_name_again(call: CallbackQuery, bot: Bot, lang: str) -> None:
    message = call.message.reply_to_message
    if not message or not (message.video or message.audio or message.voice or message.video_note):
        await call.answer(t(lang, "old_message"), show_alert=True)
        return
    await call.answer()
    if await gate(call.message, bot, call.from_user.id, lang):
        await _delete(call.message)
        await _name_file(message, bot, call.from_user.id, lang)


async def _name_file(message: Message, bot: Bot, user_id: int, lang: str) -> None:
    """Name the song in a file the user sent."""
    file = message.video or message.audio or message.voice or message.video_note
    if (file.file_size or 0) > media.fetch_limit_mb() * 1024 * 1024:
        await message.reply(t(lang, "too_big", mb=media.fetch_limit_mb()))
        return

    async def find() -> str | None:
        async with media.fetched(bot, file) as path:
            return await recognize(path)

    await _find_and_send(message, bot, user_id, lang, find, file.file_unique_id, "telegram", "again")


# ---------- charts ----------

def _place_label(place: str, lang: str) -> str:
    return t(lang, "world") if place == "WW" else charts.PLACES[place]


async def _top_card(place: str, page: int, lang: str):
    chart = await charts.top_songs(place)
    places = [btn(flag, f"top:{code}:0", GREEN if code == place else None) for code, flag in charts.PLACES.items()]
    back = [btn(t(lang, "b_back"), "nav:home")]
    if not chart:
        return "top", t(lang, "top_failed"), keyboard(places, back)
    first = page * PAGE
    shown = chart[first:first + PAGE]
    text = f"{t(lang, 'top_title', place=_place_label(place, lang))}\n\n{song_lines([(s, 0) for s in shown], first + 1)}"
    rows = number_rows([f"c:{place}:{first + i}" for i in range(len(shown))], first + 1)
    return "top", text, keyboard(*rows, page_row(page, len(chart), f"top:{place}:{{page}}"), places, back)


@router.message(Command("top"), F.chat.type == ChatType.PRIVATE)
async def on_top(message: Message, lang: str) -> None:
    await send_card(message, *await _top_card("UZ", 0, lang))


@router.callback_query(F.data.regexp(r"^top:[A-Z]{2}:\d+$"))
async def on_top_page(call: CallbackQuery, lang: str) -> None:
    _, place, page = call.data.split(":")
    await call.answer()
    if place in charts.PLACES:
        await turn_card(call, *await _top_card(place, int(page), lang))


@router.callback_query(F.data.regexp(r"^c:[A-Z]{2}:\d+$"))
async def on_top_song(call: CallbackQuery, bot: Bot, lang: str) -> None:
    _, place, index = call.data.split(":")
    chart = await charts.top_songs(place) if place in charts.PLACES else []
    if int(index) >= len(chart):
        await call.answer(t(lang, "top_failed"), show_alert=True)
        return
    song = chart[int(index)]
    await call.answer(song[:190])
    if await gate(call.message, bot, call.from_user.id, lang):
        await send_song(call.message, bot, call.from_user.id, lang, song)


# ---------- saved songs ----------

MAX_SAVED = 500


async def _my_card(user_id: int, page: int, lang: str, removing: bool = False):
    total = await db.library_count(user_id)
    back = [btn(t(lang, "b_back"), "nav:home")]
    if not total:
        return "library", t(lang, "my_empty"), keyboard([btn(t(lang, "b_top"), "top:UZ:0", BLUE)], back)
    page = min(page, (total - 1) // PAGE)
    saved = await db.library_page(user_id, PAGE, page * PAGE)
    first = page * PAGE + 1
    text = f"{t(lang, 'my_title', n=total)}\n\n{song_lines([(s['title'], s['duration']) for s in saved], first)}"
    if removing:
        text += f"\n\n{t(lang, 'my_pick_delete')}"
        rows = number_rows([f"ld:{s['id']}:{page}" for s in saved], first, RED)
        switch = btn(t(lang, "my_done"), f"my:{page}", GREEN)
    else:
        rows = number_rows([f"l:{s['id']}" for s in saved], first)
        switch = btn(t(lang, "my_edit"), f"myd:{page}")
    return "library", text, keyboard(*rows, page_row(page, total, "myd:{page}" if removing else "my:{page}"),
                                     [switch], back)


@router.message(Command("my"), F.chat.type == ChatType.PRIVATE)
async def on_my(message: Message, lang: str) -> None:
    await send_card(message, *await _my_card(message.from_user.id, 0, lang))


@router.callback_query(F.data.regexp(r"^myd?:\d+$"))
async def on_my_page(call: CallbackQuery, lang: str) -> None:
    mode, page = call.data.split(":")
    await call.answer()
    await turn_card(call, *await _my_card(call.from_user.id, int(page), lang, removing=mode == "myd"))


@router.callback_query(F.data.regexp(r"^ld:\d+:\d+$"))
async def on_my_remove(call: CallbackQuery, lang: str) -> None:
    _, song_id, page = call.data.split(":")
    await db.library_remove(call.from_user.id, int(song_id))
    await call.answer(t(lang, "my_removed"))
    await turn_card(call, *await _my_card(call.from_user.id, int(page), lang, removing=True))


@router.callback_query(F.data.regexp(r"^l:\d+$"))
async def on_my_song(call: CallbackQuery, bot: Bot, lang: str) -> None:
    song = await db.library_get(call.from_user.id, int(call.data[2:]))
    if song is None:
        await call.answer(t(lang, "my_removed"))
        return
    await call.answer()
    if await gate(call.message, bot, call.from_user.id, lang):
        me = await bot.me()
        await call.message.answer_audio(song["file_id"], caption=t(lang, "caption", bot=me.username),
                                        reply_markup=services.song_keyboard(lang))


@router.callback_query(F.data == "lib:add", F.message.audio)
async def on_save(call: CallbackQuery, lang: str) -> None:
    song = call.message.audio
    if await db.library_count(call.from_user.id) >= MAX_SAVED:
        await call.answer(t(lang, "my_full", n=MAX_SAVED), show_alert=True)
        return
    title = song.title or song.file_name or "MP3"
    if song.performer and song.performer.lower() not in title.lower():
        title = f"{song.performer} - {title}"
    new = await db.library_add(call.from_user.id, song.file_unique_id, song.file_id, title[:200], song.duration or 0)
    await call.answer(t(lang, "my_added" if new else "my_already"))


# ---------- effects and round videos ----------

FX_LABELS = {"bass": "fx_bass", "8d": "fx_8d", "slow": "fx_slow", "fast": "fx_fast", "voice": "fx_voice"}


@router.callback_query(F.data.in_({"fx:menu", "fx:back"}))
async def on_fx_menu(call: CallbackQuery, lang: str) -> None:
    await call.answer()
    if call.data == "fx:back":
        markup = services.song_keyboard(lang)
    else:
        bass, eight, slow, fast, voice = (btn(t(lang, label), f"fx:{fx}") for fx, label in FX_LABELS.items())
        markup = keyboard([bass, eight], [slow, fast], [voice], [btn(t(lang, "b_back"), "fx:back")])
    await call.message.edit_reply_markup(reply_markup=markup)


async def _convert(call: CallbackQuery, bot: Bot, lang: str, file, name: str, action: str,
                   make: Callable[[str], Awaitable[str]], send: Callable[..., Awaitable[Message]]) -> None:
    """Turn a file the bot sent into something else. The result is remembered, so repeats are instant."""
    message = call.message
    key = f"{file.file_unique_id}|{name}"
    cached = await db.cache_get(key)
    await call.answer(None if cached else t(lang, "fx_working"))
    if cached:
        try:
            if await services.send_again(lambda: send(cached["file_id"]), key):
                return
        except Exception:  # noqa: BLE001
            log.exception("Sending the %s version again failed", name)
            await message.reply(t(lang, "failed"))
            return
    try:
        async with services.UserJob(call.from_user.id) as free:
            if not free:
                await message.reply(t(lang, "busy"))
                return
            async with ChatActionSender(bot=bot, chat_id=message.chat.id, action=action):
                async with media.fetched(bot, file) as path:
                    sent = await send(FSInputFile(await make(path)))
        made = sent.audio or sent.voice or sent.video_note
        if made:
            await db.cache_put(key, made.file_id, name, None)
    except TooBig:
        await message.reply(t(lang, "too_big", mb=media.fetch_limit_mb()))
    except Exception:  # noqa: BLE001
        log.exception("Converting to %s failed", name)
        await message.reply(t(lang, "fx_failed"))


@router.callback_query(F.data.startswith("fx:"), F.message.audio)
async def on_effect(call: CallbackQuery, bot: Bot, lang: str) -> None:
    effect = call.data[3:]
    if effect not in FX_LABELS:
        await call.answer()
        return
    message, song = call.message, call.message.audio
    if effect == "voice":
        await _convert(call, bot, lang, song, "voice", "record_voice", media.to_voice,
                       lambda file: message.reply_voice(file, duration=song.duration))
        return
    label = t(lang, FX_LABELS[effect]).split(" ", 1)[1]
    me = await bot.me()

    async def send(file):
        return await message.reply_audio(
            file, title=f"{song.title or 'MP3'} ({label})", performer=song.performer,
            duration=round((song.duration or 0) / media.SPEED.get(effect, 1)), caption=t(lang, "caption", bot=me.username),
            reply_markup=services.song_keyboard(lang))

    await _convert(call, bot, lang, song, f"fx-{effect}", "upload_voice",
                   lambda path: media.add_effect(path, effect), send)


@router.callback_query(F.data == "rv", F.message.video)
async def on_round(call: CallbackQuery, bot: Bot, lang: str) -> None:
    message, video = call.message, call.message.video
    await _convert(call, bot, lang, video, "round", "record_video_note", media.to_round,
                   lambda file: message.reply_video_note(
                       file, duration=min(video.duration or 0, media.ROUND_SECONDS), length=media.ROUND_SIZE))


# ---------- search: any other text in a private chat ----------

SEARCH_SIZE = 30
_searches: OrderedDict[int, tuple[str, list[Track]]] = OrderedDict()  # recent results, for the page buttons
_next_search = int(time.time())  # grows across restarts, so an old button never opens someone else's search


def _search_view(search_id: int, page: int, lang: str):
    query, tracks = _searches[search_id]
    first = page * PAGE
    shown = tracks[first:first + PAGE]
    lines = song_lines([(tr.title, tr.duration) for tr in shown], first + 1)
    text = f"{t(lang, 'results', query=html.escape(query))}\n\n{lines}\n\n{t(lang, 'pick_number')}"
    return text, keyboard(*number_rows([f"m:{tr.video_id}" for tr in shown], first + 1),
                          page_row(page, len(tracks), f"s:{search_id}:{{page}}"))


@router.message(F.chat.type == ChatType.PRIVATE, F.text, ~F.text.startswith("/"))
async def on_search(message: Message, bot: Bot, lang: str) -> None:
    global _next_search
    query = message.text.strip()[:100]
    if services.too_fast(message.from_user.id):
        await message.reply(t(lang, "slow_down"))
        return
    if not await gate(message, bot, message.from_user.id, lang):
        return
    status = await message.reply(t(lang, "searching"))
    try:
        tracks = await songs.search(query, limit=SEARCH_SIZE)
    except Exception as e:  # noqa: BLE001
        await _delete(status)
        await report_failure(message, bot, "youtube", query, e, lang)
        return
    if not tracks:
        await status.edit_text(t(lang, "no_results"))
        return
    _next_search += 1
    _searches[_next_search] = (query, tracks)
    while len(_searches) > 1000:
        _searches.popitem(last=False)
    text, markup = _search_view(_next_search, 0, lang)
    await status.edit_text(text, reply_markup=markup)


@router.callback_query(F.data.regexp(r"^s:\d+:\d+$"))
async def on_search_page(call: CallbackQuery, lang: str) -> None:
    _, search_id, page = call.data.split(":")
    if int(search_id) not in _searches:
        await call.answer(t(lang, "old_message"), show_alert=True)
        return
    await call.answer()
    await edit_text(call.message, *_search_view(int(search_id), int(page), lang))


@router.callback_query(F.data.startswith("m:"))
async def on_track(call: CallbackQuery, bot: Bot, lang: str) -> None:
    url = songs.address(call.data[2:])
    await call.answer()
    if await gate(call.message, bot, call.from_user.id, lang, url, audio=True):
        await process_link(call.message, bot, call.from_user.id, url, lang, song=True)
