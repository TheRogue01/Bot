from aiogram import Router

from . import admin, download, inline, music, start


def setup_routers() -> Router:
    root = Router(name="root")
    # Order matters: admin states first, then commands, then the catch-all text search.
    root.include_routers(admin.router, start.router, inline.router, music.router, download.router)
    return root
