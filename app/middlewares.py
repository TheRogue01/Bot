"""Registers users, picks their language and stops banned users."""
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import TelegramObject, User

from . import db
from .config import config
from .i18n import pick_lang


class UserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        if user is None or user.is_bot:
            return await handler(event, data)

        chat = data.get("event_chat")
        in_group = chat is not None and chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)
        if in_group:
            # Group members who never opened the bot are not stored, so broadcasts only reach real users.
            data["lang"] = pick_lang(None, user.language_code, config.default_lang)
            return await handler(event, data)

        row = await db.touch_user(user.id, user.username, user.full_name)
        if row["banned"] and user.id not in config.admin_ids:
            return None
        data["lang"] = pick_lang(row["lang"], user.language_code, config.default_lang)
        return await handler(event, data)
