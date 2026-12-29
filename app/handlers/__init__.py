from aiogram import Router

from . import admin, download, inline, music, start


def setup_routers() -> Router:
    root = Router(name="root")
    # Order matters: admin states first, then commands and links; the text search in music comes last.
    root.include_routers(admin.router, start.router, inline.router, download.router, music.router)
    return root
