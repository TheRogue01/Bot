"""The bot's look: coloured buttons, picture cards, numbered song lists and the progress bar."""
import asyncio
import html
import logging
import os
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, Message

from . import db
from .i18n import t

log = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parent.parent / "assets"
PAGE = 10

# Button colours. Telegram apps that don't support them show normal buttons.
BLUE, GREEN, RED = "primary", "success", "danger"

PLATFORM_NAMES = {
    "tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube", "x": "X", "pinterest": "Pinterest",
    "facebook": "Facebook", "snapchat": "Snapchat", "likee": "Likee", "vk": "VK", "reddit": "Reddit",
    "vimeo": "Vimeo", "dailymotion": "Dailymotion", "soundcloud": "SoundCloud", "rutube": "Rutube",
    "ok": "OK.ru", "twitch": "Twitch",
}


def platform_name(platform: str) -> str:
    return PLATFORM_NAMES.get(platform, platform.capitalize())


def btn(text: str, data: str, style: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def link(text: str, url: str, style: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, url=url, style=style)


def keyboard(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[row for row in rows if row])


# ---------- picture cards ----------

def _card_key(name: str) -> str:
    path = ASSETS / f"{name}.jpg"
    return f"card:{name}:{path.stat().st_size}"  # a changed picture is uploaded again


async def _card_photo(name: str):
    cached = await db.cache_get(_card_key(name))
    return cached["file_id"] if cached else FSInputFile(ASSETS / f"{name}.jpg")


async def _remember(name: str, sent) -> None:
    if isinstance(sent, Message) and sent.photo:
        await db.cache_put(_card_key(name), sent.photo[-1].file_id, "photo", None)


async def send_card(message: Message, name: str, text: str, markup: InlineKeyboardMarkup) -> None:
    """Send a menu card: a picture with text and buttons under it."""
    if not os.path.exists(ASSETS / f"{name}.jpg"):
        await message.answer(text, reply_markup=markup)
        return
    try:
        sent = await message.answer_photo(await _card_photo(name), caption=text, reply_markup=markup)
    except TelegramBadRequest:  # the remembered picture is no longer valid
        await db.cache_drop(_card_key(name))
        sent = await message.answer_photo(await _card_photo(name), caption=text, reply_markup=markup)
    await _remember(name, sent)


async def turn_card(call: CallbackQuery, name: str, text: str, markup: InlineKeyboardMarkup) -> None:
    """Change the card the user tapped on into another one, in place."""
    message = call.message
    if not message.photo or not os.path.exists(ASSETS / f"{name}.jpg"):
        await send_card(message, name, text, markup)
        return
    try:
        sent = await message.edit_media(InputMediaPhoto(media=await _card_photo(name), caption=text),
                                        reply_markup=markup)
        await _remember(name, sent)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            await db.cache_drop(_card_key(name))
            await send_card(message, name, text, markup)


async def edit_text(message: Message, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise


# ---------- song lists ----------

def duration_label(seconds: int) -> str:
    h, rest = divmod(int(seconds), 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


def _short(text: str, limit: int = 46) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def song_lines(songs: list[tuple[str, int]], first: int) -> str:
    """Numbered list. songs = [(title, seconds)], seconds may be 0 when unknown."""
    lines = []
    for number, (title, seconds) in enumerate(songs, start=first):
        length = f"  <i>{duration_label(seconds)}</i>" if seconds else ""
        lines.append(f"<b>{number}.</b> {html.escape(_short(title))}{length}")
    return "\n".join(lines)


def number_rows(datas: list[str], first: int, style: str | None = None) -> list[list[InlineKeyboardButton]]:
    buttons = [btn(str(n), data, style) for n, data in enumerate(datas, start=first)]
    return [buttons[i:i + 5] for i in range(0, len(buttons), 5)]


def page_row(page: int, total: int, data: str) -> list[InlineKeyboardButton]:
    """‹ 2/4 › buttons. data has a {page} field. Empty when everything fits on one page."""
    pages = max(1, -(-total // PAGE))
    if pages == 1:
        return []
    return [
        btn("‹", data.format(page=(page - 1) % pages)),
        btn(f"{page + 1}/{pages}", "noop"),
        btn("›", data.format(page=(page + 1) % pages)),
    ]


# ---------- progress ----------

def bar(share: float, cells: int = 12) -> str:
    full = round(share * cells)
    return "▰" * full + "▱" * (cells - full)


class Progress:
    """A status message that shows how far the download is. report() may be called from any thread."""

    EVERY = 2.0  # seconds between edits, to stay under Telegram's limits

    def __init__(self, message: Message, lang: str, platform: str, waiting: bool):
        self.message, self.lang, self.platform = message, lang, platform_name(platform)
        self.waiting = waiting
        self.share = 0.0
        self.status: Message | None = None
        self._shown = ""
        self._task: asyncio.Task | None = None

    def report(self, share: float) -> None:
        self.share = max(self.share, min(share, 1.0))

    def _text(self) -> str:
        if self.waiting:
            return t(self.lang, "queued", platform=self.platform)
        if self.share >= 1:
            return f"{t(self.lang, 'uploading', platform=self.platform)}\n{bar(1)}"
        return f"{t(self.lang, 'downloading', platform=self.platform)}\n{bar(self.share)}  {self.share:.0%}"

    async def show(self) -> None:
        self._shown = self._text()
        self.status = await self.message.reply(self._shown)

    async def begin(self) -> None:
        """The queue is over: start moving the bar."""
        self.waiting = False
        self._task = asyncio.create_task(self._loop())

    async def _refresh(self) -> None:
        text = self._text()
        if self.status and text != self._shown:
            self._shown = text
            try:
                await self.status.edit_text(text)
            except Exception as e:  # noqa: BLE001 - a missed update doesn't matter
                log.debug("Progress edit failed: %s", e)

    async def _loop(self) -> None:
        while True:
            await self._refresh()
            await asyncio.sleep(self.EVERY)

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self.status:
            try:
                await self.status.delete()
            except Exception:  # noqa: BLE001
                pass
