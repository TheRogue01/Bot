from aiogram import Router
from aiogram.types import CallbackQuery

from ..i18n import t
from . import admin, download, inline, music, start

leftovers = Router(name="leftovers")


@leftovers.callback_query()
async def on_unknown_button(call: CallbackQuery, lang: str) -> None:
    """A button no handler wants, e.g. from an older version of the bot. Without an answer it would spin forever."""
    await call.answer(t(lang, "old_message"), show_alert=True)


def setup_routers() -> Router:
    root = Router(name="root")
    # Order matters: admin states first, then commands and links; the text search in music comes last.
    root.include_routers(admin.router, start.router, inline.router, download.router, music.router, leftovers)
    return root
