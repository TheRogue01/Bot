"""Connection to Telegram: enough time for big uploads, waits when Telegram asks to, ignores expired taps."""
import asyncio
import logging

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.methods import AnswerCallbackQuery, EditMessageMedia, GetFile, SendChatAction, TelegramMethod
from aiogram.types import InputFile

log = logging.getLogger(__name__)

# aiogram ignores request_timeout on shortcuts like message.reply_video(), so the time is chosen here for every call.
FILE_TIMEOUT = 3600
MAX_WAIT = 60


def moves_file(method: TelegramMethod) -> bool:
    if isinstance(method, (GetFile, EditMessageMedia)) or type(method).__name__ == "SendMediaGroup":
        return True
    return any(isinstance(value, InputFile) for _, value in method)


async def patient(call, bot: Bot, method: TelegramMethod, timeout: int | None):
    """Run a request the way this bot wants it. `call` does the real request."""
    if moves_file(method):
        timeout = FILE_TIMEOUT
    for attempt in range(3):
        try:
            return await call(bot, method, timeout)
        except TelegramRetryAfter as e:
            if isinstance(method, SendChatAction):  # "sending video..." is only decoration
                return True
            if attempt == 2 or e.retry_after > MAX_WAIT:
                raise
            log.warning("Telegram asked to wait %s s", e.retry_after)
            await asyncio.sleep(e.retry_after + 0.5)
        except TelegramBadRequest as e:
            if isinstance(method, AnswerCallbackQuery) and ("too old" in e.message or "query ID is invalid" in e.message):
                return True  # the tap waited while the bot was off; still do what it asked for
            raise
    raise AssertionError("unreachable")


class Session(AiohttpSession):
    async def make_request(self, bot, method, timeout=None):
        return await patient(super().make_request, bot, method, timeout)
