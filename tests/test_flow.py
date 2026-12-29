"""Feed fake updates through the dispatcher with a fake Telegram session."""
import asyncio
import datetime
import os
import tempfile

os.environ.setdefault("BOT_TOKEN", "123:abc")
os.environ.setdefault("ADMIN_IDS", "1")

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.methods import (  # noqa: E402
    AnswerCallbackQuery, EditMessageText, GetChat, GetChatMember, GetMe, SendMessage, SendPhoto, SendVideo,
)
from aiogram.types import (  # noqa: E402
    CallbackQuery, Chat, ChatFullInfo, ChatMemberAdministrator, ChatMemberLeft, ChatMemberMember, Message, Update, User, Video,
)

from app import db, downloader  # noqa: E402
from app.handlers import download as dl_handlers  # noqa: E402
from app.handlers import music  # noqa: E402
from app.handlers import setup_routers  # noqa: E402
from app.middlewares import UserMiddleware  # noqa: E402

BOT_USER = User(id=999, is_bot=True, first_name="Bot", username="testbot")
NOW = datetime.datetime.now()


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.joined = False

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        chat = Chat(id=getattr(method, "chat_id", 10) if isinstance(getattr(method, "chat_id", 10), int) else 10,
                    type="private")
        if isinstance(method, GetMe):
            return BOT_USER
        if isinstance(method, GetChatMember):
            if method.user_id == BOT_USER.id:
                return ChatMemberAdministrator.model_construct(status="administrator", user=BOT_USER, can_be_edited=False, is_anonymous=False,
                                               can_manage_chat=True, can_delete_messages=True,
                                               can_manage_video_chats=True, can_restrict_members=True,
                                               can_promote_members=False, can_change_info=True,
                                               can_invite_users=True, can_post_stories=False,
                                               can_edit_stories=False, can_delete_stories=False)
            user = User(id=method.user_id, is_bot=False, first_name="U")
            return ChatMemberMember(user=user) if self.joined else ChatMemberLeft(user=user)
        if isinstance(method, GetChat):
            return ChatFullInfo.model_construct(id=-1001, type="channel", title="My Channel", username="mychan",
                                                invite_link=None)
        if isinstance(method, SendVideo):
            return Message(message_id=50, date=NOW, chat=chat, from_user=BOT_USER,
                           video=Video(file_id="VID", file_unique_id="u", width=1, height=1, duration=1))
        if isinstance(method, (SendMessage, EditMessageText)):
            return Message(message_id=51, date=NOW, chat=chat, from_user=BOT_USER, text="x")
        if isinstance(method, AnswerCallbackQuery):
            return True
        return True

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield b""


def msg_update(uid, text, upd_id):
    return Update(update_id=upd_id, message=Message(
        message_id=upd_id, date=NOW, chat=Chat(id=uid, type="private"),
        from_user=User(id=uid, is_bot=False, first_name="User", language_code="en"), text=text))


def button(data, upd_id):
    return Update(update_id=upd_id, callback_query=CallbackQuery(
        id="1", from_user=User(id=7, is_bot=False, first_name="User", language_code="en"),
        chat_instance="x", data=data,
        message=Message(message_id=60, date=NOW, chat=Chat(id=7, type="private"), from_user=BOT_USER, text="x")))


def test_flow(monkeypatch):
    async def run():
        await db.init(os.path.join(tempfile.mkdtemp(), "t.db"))
        try:
            await body()
        finally:
            await db.close()

    async def body():
        session = FakeSession()
        bot = Bot("123:abc", session=session)
        dp = Dispatcher()
        dp.update.outer_middleware(UserMiddleware())
        dp.include_router(setup_routers())

        # Fake downloader: produce a small mp4 file.
        async def fake_download(url, audio=False, progress=None, quality=None, song=False):
            d = tempfile.mkdtemp()
            p = os.path.join(d, "a.mp4")
            open(p, "wb").write(b"0")
            return downloader.Result(workdir=d, title="T", performer=None,
                                     files=[downloader.MediaFile(path=p, kind="video")])
        monkeypatch.setattr(dl_handlers, "download", fake_download)

        # Admin adds a required channel.
        await dp.feed_update(bot, msg_update(1, "/admin", 1))
        from aiogram.fsm.context import FSMContext
        from aiogram.fsm.storage.base import StorageKey
        from app.handlers.admin import AdminState
        ctx = FSMContext(dp.storage, StorageKey(bot_id=bot.id, chat_id=1, user_id=1))
        await ctx.set_state(AdminState.add_channel)
        await dp.feed_update(bot, msg_update(1, "@mychan", 2))
        assert [c["chat_id"] for c in await db.list_channels()] == [-1001]

        # A normal user sends a link: must be asked to subscribe.
        session.calls.clear()
        await dp.feed_update(bot, msg_update(7, "https://www.tiktok.com/@a/video/1", 3))
        texts = [c.caption for c in session.calls if isinstance(c, SendPhoto)]
        assert any("Join the channels" in x for x in texts), texts
        assert not any(isinstance(c, SendVideo) for c in session.calls)

        # User joins and taps Check: the pending link is downloaded.
        session.joined = True
        session.calls.clear()
        cb = Update(update_id=4, callback_query=CallbackQuery(
            id="1", from_user=User(id=7, is_bot=False, first_name="User", language_code="en"),
            chat_instance="x", data="sub:check",
            message=Message(message_id=60, date=NOW, chat=Chat(id=7, type="private"), from_user=BOT_USER, text="x")))
        await dp.feed_update(bot, cb)
        assert any(isinstance(c, SendVideo) for c in session.calls), session.calls
        assert (await db.cache_get("https://tiktok.com/@a/video/1|video"))["file_id"] == "VID"

        # A YouTube link asks for a quality first, and the button downloads that quality.
        async def fake_qualities(url):
            return downloader.QualityList("Clip <1>", [downloader.Quality(720, 5 * 1024 * 1024)], None)
        monkeypatch.setattr(dl_handlers, "list_qualities", fake_qualities)
        dl_handlers.services._last_request.clear()
        session.calls.clear()
        await dp.feed_update(bot, msg_update(7, "https://youtu.be/abc", 6))
        menu = [c for c in session.calls if isinstance(c, SendMessage) and c.reply_markup]
        assert "Clip &lt;1&gt;" in menu[0].text and not any(isinstance(c, SendVideo) for c in session.calls)
        await dp.feed_update(bot, button(menu[0].reply_markup.inline_keyboard[0][0].callback_data, 7))
        assert any(isinstance(c, SendVideo) for c in session.calls)
        assert await db.cache_get("https://youtu.be/abc|video:720")

        # "Find music" names the song and sends it as MP3.
        async def fake_recognize(path):
            return "Shakira - Waka Waka"

        async def fake_search(query, limit=8):
            assert query == "Shakira - Waka Waka"
            return [downloader.Track("SONG", "Waka", "Shakira", 200)]
        monkeypatch.setattr(music, "download", fake_download)
        monkeypatch.setattr(music.songs, "download", fake_download)
        monkeypatch.setattr(music, "recognize", fake_recognize)
        monkeypatch.setattr(music.songs, "search_music", fake_search)
        session.calls.clear()
        lid = await db.link_id("https://tiktok.com/@a/video/1")
        await dp.feed_update(bot, button(f"f:{lid}", 8))
        assert any("Waka Waka" in c.text for c in session.calls if isinstance(c, SendMessage))
        assert await db.cache_get("https://youtube.com/watch?v=SONG|song")

        # Second request is served from cache (no new download).
        monkeypatch.setattr(dl_handlers, "download", None)
        session.calls.clear()
        await asyncio.sleep(0)
        dl_handlers.services._last_request.clear()
        await dp.feed_update(bot, msg_update(7, "https://tiktok.com/@a/video/1?lang=en", 5))
        sent = [c for c in session.calls if isinstance(c, SendVideo)]
        assert sent and sent[0].video == "VID"

        # Stats counted every download.
        assert (await db.stats())["downloads_total"] == 4
    asyncio.run(run())
