import asyncio
import os
import tempfile

os.environ.setdefault("BOT_TOKEN", "123:abc")
os.environ.setdefault("ADMIN_IDS", "1")

from app import db  # noqa: E402
from app.downloader import find_url, normalize, platform_of  # noqa: E402
from app.i18n import TEXTS, pick_lang, t  # noqa: E402


def test_i18n_keys_match():
    keys = set(TEXTS["en"])
    for lang, texts in TEXTS.items():
        assert set(texts) == keys, lang


def test_pick_lang():
    assert pick_lang(None, "ru-RU", "uz") == "ru"
    assert pick_lang("en", "ru", "uz") == "en"
    assert pick_lang(None, "de", "uz") == "uz"
    assert "50" in t("en", "too_big", mb=50)


def test_urls():
    assert find_url("look https://vm.tiktok.com/ZM123/ wow") == "https://vm.tiktok.com/ZM123/"
    assert platform_of("https://www.instagram.com/reel/abc/") == "instagram"
    assert platform_of("https://youtu.be/xyz") == "youtube"
    assert platform_of("https://x.com/a/status/1") == "x"
    assert platform_of("https://example.com/v") is None
    assert platform_of("https://notyoutube.com/v") is None
    assert normalize("https://www.instagram.com/reel/abc/?igsh=123") == "https://instagram.com/reel/abc"
    assert normalize("https://m.youtube.com/watch?v=ID&t=10&si=x") == "https://youtube.com/watch?v=ID"


def test_db():
    async def run():
        path = os.path.join(tempfile.mkdtemp(), "t.db")
        await db.init(path)
        await db.touch_user(5, "u", "User")
        await db.touch_user(5, "u", "User")
        assert (await db.stats())["users_total"] == 1
        await db.add_channel(-100, "Chan", "https://t.me/chan")
        await db.toggle_channel(-100)
        assert await db.list_channels(active_only=True) == []
        await db.toggle_channel(-100)
        assert len(await db.list_channels(active_only=True)) == 1
        lid = await db.link_id("https://a")
        assert lid == await db.link_id("https://a")
        assert await db.link_url(lid) == "https://a"
        await db.cache_put("k", "fid", "video", "T")
        assert (await db.cache_get("k"))["file_id"] == "fid"
        await db.log_download(5, "tiktok", "video")
        s = await db.stats()
        assert s["downloads_total"] == 1 and s["by_platform"] == [("tiktok", 1)]
        assert await db.set_banned(5, True)
        assert await db.broadcast_targets() == []
        await db.close()
    asyncio.run(run())
