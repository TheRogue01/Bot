"""Uses the whole bot the way a person does: a pretend Telegram keeps the chat, checks Telegram's own rules
(text lengths, button data, HTML) and lets the test tap buttons by their label. ffmpeg runs for real."""
import asyncio
import datetime
import html.parser
import os
import re
import shutil
import subprocess
import sys
import tempfile

os.environ.setdefault("BOT_TOKEN", "123:abc")
os.environ.setdefault("ADMIN_IDS", "1")

import pytest  # noqa: E402
from aiogram import Bot  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter  # noqa: E402
from aiogram.methods import AnswerCallbackQuery, SendAudio, SendMessage  # noqa: E402
from aiogram.types import (  # noqa: E402
    Audio, CallbackQuery, Chat, ChatMemberLeft, ChatMemberMember, ChatMemberUpdated, File, FSInputFile, InaccessibleMessage,
    Message, MessageEntity, PhotoSize, Update, User, Video, VideoNote, Voice,
)

from app import charts, db, downloader, i18n, main, media, net, services, songs, ui  # noqa: E402
from app.handlers import download as dl  # noqa: E402
from app.handlers import music  # noqa: E402

BOT = User(id=999, is_bot=True, first_name="Bot", username="Yukla2bot")
NOW = datetime.datetime.now()
KINDS = {"SendPhoto": "photo", "SendVideo": "video", "SendAudio": "audio", "SendVoice": "voice",
         "SendVideoNote": "video_note"}


class Checker(html.parser.HTMLParser):
    ALLOWED = {"b", "i", "code", "a", "blockquote"}

    def __init__(self, text):
        super().__init__()
        self.open, self.visible = [], ""
        self.feed(text)
        self.close()
        assert not self.open, f"unclosed tags in {text!r}"

    def handle_starttag(self, tag, attrs):
        assert tag in self.ALLOWED, tag
        self.open.append(tag)

    def handle_endtag(self, tag):
        assert self.open and self.open.pop() == tag

    def handle_data(self, data):
        self.visible += data


class Telegram(BaseSession):
    """Keeps every message in memory and refuses what the real Telegram would refuse."""

    def __init__(self):
        super().__init__()
        self.messages: dict[int, Message] = {}
        self.log, self.toasts = [], []
        self.next_id, self.joined = 1000, True
        self.files: dict[str, str] = {}
        self.folder = tempfile.mkdtemp()

    async def close(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    async def stream_content(self, url, *a, **k):
        with open(self.files[url.rsplit("/", 1)[1]], "rb") as f:
            yield f.read()

    def _file(self, value, kind):
        if isinstance(value, str):
            assert value in self.files, f"unknown file_id {value}"
            return value
        assert isinstance(value, FSInputFile) and os.path.getsize(value.path) > 0
        fid = f"{kind}{len(self.files)}"
        self.files[fid] = shutil.copy(value.path, os.path.join(self.folder, fid))
        return fid

    def _check(self, method, text, limit):
        if text:
            assert len(Checker(text).visible) <= limit, f"too long for Telegram: {text}"
        markup = getattr(method, "reply_markup", None)
        for row in markup.inline_keyboard if markup else []:
            assert 1 <= len(row) <= 8
            for b in row:
                assert b.text and bool(b.callback_data) + bool(b.url) == 1
                assert len((b.callback_data or "").encode()) <= 64
                assert b.style in (None, "primary", "success", "danger")

    def _content(self, kind, method):
        fid = self._file(getattr(method, kind, None) or method.media.media, kind)
        ids = {"file_id": fid, "file_unique_id": f"u{fid}"}
        size = {"width": 100, "height": 100}
        return {
            "photo": lambda: [PhotoSize(**ids, **size)],
            "video": lambda: Video(**ids, **size, duration=method.duration or 3),
            "audio": lambda: Audio(**ids, duration=method.duration or 3, title=method.title, performer=method.performer),
            "voice": lambda: Voice(**ids, duration=method.duration or 3),
            "video_note": lambda: VideoNote(**ids, length=method.length, duration=method.duration or 3),
        }[kind]()

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        self.log.append(method)
        if name == "GetMe":
            return BOT
        if name == "GetChatMember":
            user = User(id=method.user_id, is_bot=False, first_name="U")
            return ChatMemberMember(user=user) if self.joined else ChatMemberLeft(user=user)
        if name == "GetFile":
            return File(file_id=method.file_id, file_unique_id="x", file_path=method.file_id)
        if name == "AnswerCallbackQuery":
            assert len(method.text or "") <= 200
            self.toasts.append(method.text)
            return True
        if name == "DeleteMessage":
            self.messages.pop(method.message_id, None)
            return True
        if name == "SendChatAction" or name.startswith("SetMy"):
            return True

        text = getattr(method, "text", None) or getattr(method, "caption", None)
        if name == "EditMessageMedia":
            text = method.media.caption
        self._check(method, text, 4096 if name in ("SendMessage", "EditMessageText") else 1024)
        if name.startswith("Edit"):
            old = self.messages.get(method.message_id)
            if old is None:
                raise TelegramBadRequest(method, "message to edit not found")
            if name == "EditMessageText" and old.photo:
                raise TelegramBadRequest(method, "there is no text in the message to edit")
            new = {"reply_markup": method.reply_markup}
            if name == "EditMessageText":
                new["text"] = text
            if name == "EditMessageMedia":
                new |= {"photo": self._content("photo", method), "caption": text}
            if name == "EditMessageCaption":
                new["caption"] = text
            changed = old.model_copy(update=new)
            if changed == old:
                raise TelegramBadRequest(method, "Bad Request: message is not modified")
        else:
            self.next_id += 1
            kind = KINDS.get(name)
            assert kind or name == "SendMessage", name
            content = {kind: self._content(kind, method), "caption": text} if kind else {"text": text}
            chat = Chat(id=method.chat_id, type="private" if method.chat_id > 0 else "supergroup")
            changed = Message(message_id=self.next_id, date=NOW, chat=chat, from_user=BOT,
                              reply_markup=method.reply_markup, **content)
        self.messages[changed.message_id] = changed
        return changed.as_(bot)


class Phone:
    """One user's Telegram app."""

    def __init__(self, tg, bot, dp, uid=7, lang="en"):
        self.tg, self.bot, self.dp, self.n = tg, bot, dp, 0
        self.user = User(id=uid, is_bot=False, first_name="Ann <3", language_code=lang)

    @property
    def last(self) -> Message:
        return self.tg.messages[max(self.tg.messages)]

    @property
    def text(self) -> str:
        return self.last.text or self.last.caption or ""

    def labels(self, message=None) -> list[str]:
        markup = (message or self.last).reply_markup
        return [b.text for row in markup.inline_keyboard for b in row] if markup else []

    async def send(self, text=None, chat=None, **kw):
        self.n += 1
        services._last_request.clear()
        entities = [MessageEntity(type="url", offset=m.start(), length=len(m.group()))
                    for m in re.finditer(r"\S+\.\w+/\S+", text or "")] or None
        await self.dp.feed_update(self.bot, Update(update_id=self.n, message=Message(
            message_id=self.n, date=NOW, chat=chat or Chat(id=self.user.id, type="private"), from_user=self.user,
            text=text, entities=entities, **kw)))

    async def tap(self, label, message=None):
        message = message or self.last
        for row in message.reply_markup.inline_keyboard:
            for b in row:
                if label == b.text or (len(label) > 2 and label in b.text):
                    await self.raw_tap(b.callback_data, message)
                    return
        raise AssertionError(f"no button {label!r} in {self.labels(message)}")

    async def raw_tap(self, data, message):
        self.n += 1
        await self.dp.feed_update(self.bot, Update(update_id=self.n, callback_query=CallbackQuery(
            id=str(self.n), from_user=self.user, chat_instance="x", data=data, message=message)))


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("m") / "clip.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=15:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", path], check=True)
    return path


class World:
    """What the internet answers in a test."""

    def __init__(self, clip):
        self.clip, self.downloads, self.error, self.delay = clip, [], None, 0
        self.alerts = []

    async def download(self, url, audio=False, quality=None, progress=None, song=False):
        self.downloads.append((url, audio, quality))
        if progress:
            progress(0.4)
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "a.mp3" if audio else "a.mp4")
        if audio:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", self.clip, "-vn", path], check=True)
        else:
            shutil.copy(self.clip, path)
        kind = "audio" if audio else "video"
        return downloader.Result(folder, "Song <1>", "Artist", [downloader.MediaFile(path, kind, 320, 180, 3)])

    async def search(self, query, limit=8):
        return [downloader.Track(f"id{i:09d}", f"{query} & <{i}>", "Ch", 60 + i) for i in range(min(limit, 23))]


@pytest.fixture
def world(clip, monkeypatch):
    w = World(clip)

    async def recognize(path):
        assert os.path.getsize(path) > 0
        return "Shakira - Waka <Waka>"

    async def alert(bot, text, key=None, every=0):
        w.alerts.append(text)
    for module in (dl, music, songs):
        monkeypatch.setattr(module, "download", w.download)
    monkeypatch.setattr(songs, "search_music", w.search)
    monkeypatch.setattr(music, "recognize", recognize)
    monkeypatch.setattr(services, "alert_admins", alert)
    monkeypatch.setattr(main, "alert_admins", alert)
    return w


def scenario(test):
    """Runs an async test with a fresh database, bot and phone."""
    def run(world, monkeypatch):
        async def go():
            await db.init(os.path.join(tempfile.mkdtemp(), "t.db"))
            tg = Telegram()
            bot = Bot("123:abc", session=tg, default=DefaultBotProperties(parse_mode="HTML"))
            try:
                await test(Phone(tg, bot, main.make_dispatcher(bot)), world, monkeypatch)
            finally:
                await db.close()
                await tg.close()
            assert not services._queued and not services._locks
        asyncio.run(go())
    run.__name__ = test.__name__
    run.__doc__ = test.__doc__
    return run


@scenario
async def test_menu_in_every_language(phone, world, monkeypatch):
    async def songs(place):
        return [f"Artist {place} & <{i}> with a really long name that goes on and on - Title {i}" for i in range(50)]
    monkeypatch.setattr(charts, "top_songs", songs)
    await phone.send("/start")
    assert phone.last.photo and "Ann &lt;3" in phone.text
    card = phone.last.message_id
    for code, name in i18n.LANGS.items():
        await phone.tap(i18n.t(phone_lang(phone), "b_settings"))
        await phone.tap(i18n.t(phone_lang(phone), "b_lang"))
        await phone.tap(name)
        phone.code = code
        assert i18n.LANGS[code] in phone.text
        await phone.tap("720p")
        assert "✓ 720p" in phone.labels() and "720p" in phone.text
        await phone.tap(i18n.t(code, "q_ask"))
        await phone.tap(i18n.t(code, "b_back"))
        await phone.tap(i18n.t(code, "b_help"))
        assert "@Yukla2bot" in phone.text
        await phone.tap(i18n.t(code, "b_back"))
        await phone.tap(i18n.t(code, "b_top"))
        for flag in ("🇷🇺", "🌍", "🇺🇿"):
            await phone.tap(flag)
        await phone.tap("‹")
        assert "5/5" in phone.labels() and "<b>50.</b>" in phone.text
        await phone.tap("›")
        assert "<b>1.</b>" in phone.text
        await phone.tap(i18n.t(code, "b_back"))
        await phone.tap(i18n.t(code, "b_my"))
        await phone.tap(i18n.t(code, "b_back"))
    assert phone.last.message_id == card, "the menu should change in place, not send new messages"
    assert not world.alerts
    # Each picture is uploaded once and reused after that.
    uploads = [m for m in phone.tg.log if isinstance(getattr(m, "photo", None) or
                                                     getattr(getattr(m, "media", None), "media", None), FSInputFile)]
    assert len(uploads) == 5


def phone_lang(phone):
    return getattr(phone, "code", "en")


@scenario
async def test_commands(phone, world, monkeypatch):
    async def none(place):
        return []
    monkeypatch.setattr(charts, "top_songs", none)
    for command, words in {"/menu": "Drop a link", "/help": "What I can do", "/settings": "Settings",
                           "/lang": "Choose", "/top": "didn't open", "/my": "Nothing here"}.items():
        await phone.send(command)
        assert words in phone.text, command
        assert phone.last.photo
    assert not world.alerts


@scenario
async def test_video_and_its_buttons(phone, world, monkeypatch):
    await phone.send("https://www.tiktok.com/@a/video/1")
    video = phone.last
    assert video.video and phone.labels() == ["🎵 MP3", "🔎 Find music", "⭕ Round video"]
    assert not any(m.text for m in phone.tg.messages.values()), "the status message should be gone"

    await phone.tap("⭕ Round video", video)
    note = phone.last.video_note
    assert note and note.length == media.ROUND_SIZE
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", phone.tg.files[note.file_id]], capture_output=True, text=True).stdout
    assert probe.strip() == "480,480"

    await phone.tap("🎵 MP3", video)
    song = phone.last
    assert len(world.downloads) == 1, "the MP3 is made from the video in Telegram, not downloaded again"
    assert song.audio.title == "Song <1>"
    assert song.audio and phone.labels() == ["❤️ Save", "🎛 Effects"]

    await phone.tap("🔎 Find music", video)
    assert phone.last.audio
    assert any("Waka &lt;Waka&gt;" in (m.text or "") for m in phone.tg.messages.values())
    assert not world.alerts


@scenario
async def test_effects(phone, world, monkeypatch):
    await phone.send("https://www.tiktok.com/@a/video/1")
    await phone.tap("🎵 MP3")
    song = phone.last.message_id
    lengths = {}
    await phone.tap("🎛 Effects")
    for label in ("🔊 Bass", "🎧 8D", "🌙 Slowed", "⚡ Sped up", "🎤 Voice message"):
        await phone.tap(label, phone.tg.messages[song])
        made = phone.last.audio or phone.last.voice
        assert phone.last.message_id != song and made, label
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                              phone.tg.files[made.file_id]], capture_output=True, text=True).stdout
        lengths[label] = float(out)
    assert lengths["🌙 Slowed"] > lengths["🔊 Bass"] * 1.1 > lengths["⚡ Sped up"] * 1.2
    # The second time it comes from memory.
    made = len(phone.tg.files)
    await phone.tap("🔊 Bass", phone.tg.messages[song])
    assert phone.last.audio and len(phone.tg.files) == made
    await phone.tap("‹ Back", phone.tg.messages[song])
    assert phone.labels(phone.tg.messages[song]) == ["❤️ Save", "🎛 Effects"]
    assert not world.alerts


@scenario
async def test_saved_songs(phone, world, monkeypatch):
    for i in range(12):
        await phone.send(f"https://soundcloud.com/a/{i}")
        await phone.tap("❤️ Save")
        assert phone.tg.toasts[-1].startswith("Added")
    assert world.downloads[0][1] is True, "SoundCloud has no video"
    await phone.tap("❤️ Save")
    assert "already" in phone.tg.toasts[-1]
    await phone.send("/my")
    assert "· 12" in phone.text and "Artist - Song &lt;1&gt;" in phone.text and "1/2" in phone.labels()
    card = phone.last
    await phone.tap("1", card)
    assert phone.last.audio
    await phone.tap("›", card)
    await phone.tap("🗑 Remove", phone.tg.messages[card.message_id])
    for _ in range(2):  # empties the second page, so the first one opens
        await phone.tap("11", phone.tg.messages[card.message_id])
    assert "· 10" in phone.tg.messages[card.message_id].caption
    await phone.tap("✓ Done", phone.tg.messages[card.message_id])
    # Another person has their own list and can't open this one's songs.
    other = Phone(phone.tg, phone.bot, phone.dp, uid=8)
    other.n = 500
    await other.send("/my")
    assert "Nothing here" in other.text
    before = len(phone.tg.messages)
    await other.raw_tap("l:1", other.last)
    assert len(phone.tg.messages) == before


@scenario
async def test_search_pages(phone, world, monkeypatch):
    await phone.send("shape of you")
    assert "<b>1.</b> shape of you &amp; &lt;0&gt;" in phone.text and "1/3" in phone.labels()
    results = phone.last.message_id
    await phone.tap("‹")
    assert "3/3" in phone.labels() and "21" in phone.labels()
    await phone.tap("21")
    assert phone.last.audio and world.downloads[-1] == ("https://www.youtube.com/watch?v=id000000020", True, None)
    # After a restart the page buttons explain themselves and the song buttons still work.
    music._searches.clear()
    await phone.tap("›", phone.tg.messages[results])
    assert "too old" in phone.tg.toasts[-1]
    await phone.tap("22", phone.tg.messages[results])
    assert phone.last.audio


@scenario
async def test_youtube_quality_setting(phone, world, monkeypatch):
    async def qualities(url):
        return downloader.QualityList("Clip", [downloader.Quality(360, 5 << 20), downloader.Quality(720, 9 << 20)], 1 << 20)
    monkeypatch.setattr(dl, "list_qualities", qualities)
    await phone.send("https://youtu.be/abc")
    assert phone.labels() == ["🎬 360p · 5 MB", "🎬 720p · 9 MB", "🎵 MP3 · 1 MB"]
    await phone.tap("720p")
    assert phone.last.video and world.downloads[-1][2] == 720
    await phone.send("/settings")
    await phone.tap("1080p")
    await phone.send("youtube.com/watch?v=zzz")  # typed without https://
    assert phone.last.video and world.downloads[-1] == ("https://youtube.com/watch?v=zzz", False, 1080)
    # Too big for the chosen quality: offer smaller ones instead of giving up.
    world.error = downloader.TooBig()
    await phone.send("https://youtu.be/huge")
    assert "🎬 360p · 5 MB" in phone.labels()


@scenario
async def test_failures(phone, world, monkeypatch):
    cases = {
        "ERROR: [youtube] x: Private video. Sign in": "private account",
        "ERROR: [TikTok] 1: HTTP Error 404: Not Found": "couldn't find",
        "ERROR: [youtube] x: Sign in to confirm your age": "age-restricted",
        "ERROR: [Instagram] x: This content isn't available to everyone: It can't be seen by certain audiences.":
            "Not everyone can see",
        "this is a live stream": "live stream",
    }
    for i, (error, words) in enumerate(cases.items()):
        world.error = downloader.DownloadFailed(error)
        await phone.send(f"https://tiktok.com/@a/video/{i}")
        assert words in phone.text and not phone.labels()
    assert not world.alerts, "problems with a post are not the owner's problem"

    world.error = downloader.DownloadFailed("Sign in to confirm you're not a bot")
    await phone.send("https://tiktok.com/@a/video/9")
    assert "try again" in phone.text and phone.labels() == ["🔄 Try again"] and len(world.alerts) == 1
    world.error = None
    await phone.tap("🔄 Try again")
    assert phone.last.video

    await phone.send("https://example.com/video")
    assert "this site" in phone.text


@scenario
async def test_several_links_and_queue(phone, world, monkeypatch):
    monkeypatch.setattr(ui.Progress, "EVERY", 0.01)
    await phone.send(" ".join(f"https://tiktok.com/@a/video/{i}" for i in range(3)))
    assert len(world.downloads) == 3
    # Links sent one after another wait their turn; the sixth is refused.
    world.delay = 0.1
    await asyncio.gather(*(phone.send(f"https://tiktok.com/@b/video/{i}") for i in range(6)))
    videos = [m for m in phone.tg.messages.values() if m.video]
    assert len(videos) == 8
    texts = [m.text for m in phone.tg.log if type(m).__name__ in ("SendMessage", "EditMessageText")]
    assert any("In the queue" in x for x in texts) and any("queue is full" in x for x in texts)
    assert any("▰" in x and "40%" in x for x in texts)
    # The same link twice at once is downloaded once.
    count = len(world.downloads)
    await asyncio.gather(*(phone.send("https://tiktok.com/@c/video/1") for _ in range(2)))
    assert len(world.downloads) == count + 1


@scenario
async def test_required_channel(phone, world, monkeypatch):
    await db.add_channel(-100, "Chan <1>", "https://t.me/chan")
    phone.tg.joined = False
    await phone.send("/start")
    assert "One step left" in phone.text and phone.labels() == ["➕ Chan <1>", "✅ Check"]
    await phone.send("https://tiktok.com/@a/video/1")
    await phone.tap("✅ Check")
    assert "haven't joined" in phone.tg.toasts[-1] and not world.downloads
    phone.tg.joined = True
    await phone.tap("✅ Check")
    assert phone.last.video


@scenario
async def test_sent_media_groups_and_old_buttons(phone, world, monkeypatch):
    phone.tg.files["voice"] = world.clip
    await phone.send(voice=Voice(file_id="voice", file_unique_id="v", duration=3))
    assert phone.last.audio

    group = Chat(id=-5, type="supergroup")
    await phone.dp.feed_update(phone.bot, Update(update_id=900, my_chat_member=ChatMemberUpdated(
        chat=group, from_user=phone.user, date=NOW, old_chat_member=ChatMemberLeft(user=BOT),
        new_chat_member=ChatMemberMember(user=BOT))))
    assert "turn them into videos" in phone.text
    count = len(phone.tg.messages)
    await phone.send("just talking", chat=group)
    world.error = downloader.DownloadFailed("boom")
    await phone.send("https://tiktok.com/@a/video/5", chat=group)
    assert len(phone.tg.messages) == count, "the bot stays quiet in groups when something fails"
    world.error = None
    await phone.send("https://tiktok.com/@a/video/5", chat=group)
    assert phone.last.video and phone.last.chat.id == -5

    await phone.raw_tap("a:1", InaccessibleMessage(chat=Chat(id=7, type="private"), message_id=1))
    assert "too old" in phone.tg.toasts[-1]


@scenario
async def test_admin_panel(phone, world, monkeypatch):
    await phone.send("/admin")
    assert not phone.tg.messages, "only the owner can open the panel"
    owner = Phone(phone.tg, phone.bot, phone.dp, uid=1)
    owner.n = 500
    await owner.send("/admin")
    await owner.tap("Statistics")
    await owner.tap("Refresh")  # nothing changed, which must not be an error
    assert "Users: <b>2</b>" in owner.text
    await owner.tap("Back")
    await owner.tap("Required channels")
    await owner.tap("Back")
    await owner.tap("Broadcast")
    await owner.tap("Cancel")
    await owner.tap("Bot profile")
    await owner.tap("Apply")
    assert "Done" in owner.text and not world.alerts
    done = [type(m).__name__ for m in phone.tg.log]
    assert "SetMyProfilePhoto" in done and done.count("SetMyDescription") == 4


FOUND = [{"title": "shape of you & <0>", "uploader": "Ch", "duration": 51, "url": "https://soundcloud.com/x/1"}]


@scenario
async def test_song_from_soundcloud_when_youtube_refuses(phone, world, monkeypatch):
    real, asked = world.download, []

    async def download(url, **kw):
        assert kw["song"] is True
        if "youtube" in url:
            asked.append(url)
            raise downloader.DownloadFailed("Sign in to confirm you're not a bot")
        return await real(url, **kw)
    monkeypatch.setattr(songs, "download", download)
    monkeypatch.setattr(songs, "_search", lambda query: FOUND)
    monkeypatch.setattr(songs, "_refused_at", float("-inf"))
    await phone.send("shape of you")
    results = phone.last
    await phone.tap("1", results)
    assert phone.last.audio and world.downloads == [("https://soundcloud.com/x/1", True, None)]
    await phone.tap("1", results)
    assert phone.last.audio and len(world.downloads) == 1, "the second time it comes from memory"
    await phone.tap("9", results)  # not on SoundCloud with that length: say so instead of sending a wrong song
    assert phone.labels() == ["🔄 Try again"]
    await phone.tap("Try again")
    assert len(asked) == 3 and phone.labels() == ["🔄 Try again"]


def test_slow_youtube_does_not_hold_up_a_song(monkeypatch, tmp_path):
    folders = []

    async def download(url, **kw):
        await asyncio.sleep(0.3 if "youtube" in url else 0.05)
        folder = tmp_path / ("yt" if "youtube" in url else "sc")
        folder.mkdir()
        folders.append(folder)
        return downloader.Result(str(folder), folder.name, None)
    monkeypatch.setattr(songs, "download", download)
    monkeypatch.setattr(songs, "_search", lambda query: FOUND)
    monkeypatch.setattr(songs, "_refused_at", float("-inf"))
    songs.remember([downloader.Track("abc", "shape of you & <0>", "Ch", 51)])

    async def go(head_start):
        monkeypatch.setattr(songs, "HEAD_START", head_start)
        result = await songs.fetch("https://www.youtube.com/watch?v=abc")
        await asyncio.sleep(0.4)
        return result.title
    assert asyncio.run(go(0.1)) == "sc"
    assert [f.name for f in folders if f.exists()] == ["sc"], "the slower copy is deleted"
    folders[0].rmdir()
    assert asyncio.run(go(5)) == "yt"
    assert [f.name for f in folders] == ["sc", "yt", "yt"], "a quick YouTube is used alone"


def test_chart_with_broken_quotes():
    """A real row from the USA chart; it made the whole list fail."""
    text = ('\ufeff\n"Tuesday, 29 December 2026 [performance over the past 7 days]"\nRank,Artist,Title\n'
            '1,"Madvillain","All Caps"\n'
            '186,"Peter Cetera","Glory of Love (Theme from "the Karate Kid, Pt. II")"\n'
            '3,"","No artist"\n4,"A, B","One, Two"\n')
    rows = [(r.rank, r.artist, r.title) for r in charts.parse_chart(text)]
    assert rows[0] == (1, "Madvillain", "All Caps") and rows[-1] == (4, "A, B", "One, Two") and len(rows) == 3
    assert rows[1][1] == "Peter Cetera" and rows[1][2].startswith("Glory of Love") and '"' not in rows[1][2]
    assert charts.shazamio.api.parse_chart_csv is charts.parse_chart


def test_soundcloud_choice():
    def item(title, uploader, duration):
        return {"title": title, "uploader": uploader, "duration": duration, "url": title}
    found = [item("Waka Waka (This Time for Africa)", "Shakira", 30.0), item("Shakira - Waka Waka (sped up)", "J", 166),
             item("Shakira Interview", "Radio", 205), item("Shakira - Waka Waka Live", "O", 214)]
    title = "Shakira - Waka Waka (This Time for Africa) (Official Song)"
    assert songs.pick(title, 211, found) == ["Shakira - Waka Waka Live"]
    assert songs.pick(title, 150, found) == []
    assert songs.pick("Shakira - Waka Waka (sped up)", 166, found) == ["Shakira - Waka Waka (sped up)"]


@scenario
async def test_mp3_when_the_video_cannot_be_fetched(phone, world, monkeypatch):
    await phone.send("https://www.tiktok.com/@a/video/1")
    video = phone.last

    async def broken(*a, **k):
        raise RuntimeError("file is gone")
    monkeypatch.setattr(media, "extract_song", broken)
    await phone.tap("MP3", video)
    assert phone.last.audio and world.downloads[-1] == ("https://tiktok.com/@a/video/1", True, None)


@scenario
async def test_search_without_youtube(phone, world, monkeypatch):
    async def broken(*a, **k):
        raise RuntimeError("YouTube is down")
    monkeypatch.setattr(songs, "search_music", broken)
    monkeypatch.setattr(songs, "_search", lambda q: [
        {"id": 5, "title": "Preview", "duration": 30.0}, {"id": 77, "title": "Song", "uploader": "A", "duration": 99.5}])
    await phone.send("song")
    assert "Preview" not in phone.text
    await phone.tap("1")
    assert phone.last.audio and world.downloads == [("https://api.soundcloud.com/tracks/77", True, None)]


@scenario
async def test_broken_upload_is_repeated_without_a_new_download(phone, world, monkeypatch):
    real, tries = services.send_result, []

    async def flaky(*args):
        tries.append(1)
        if len(tries) == 1:
            raise TelegramNetworkError(None, "Request timeout error")
        return await real(*args)
    monkeypatch.setattr(services, "send_result", flaky)
    await phone.send("https://www.tiktok.com/@a/video/1")
    assert phone.last.video and len(tries) == 2 and len(world.downloads) == 1


@scenario
async def test_dead_button_is_answered(phone, world, monkeypatch):
    await phone.send("/help")
    for data in ("something:old", "rv", "lib:add"):
        await phone.raw_tap(data, phone.last)
        assert "too old" in phone.tg.toasts[-1]


def test_connection_rules(monkeypatch):
    waits = []

    async def nap(seconds):
        waits.append(seconds)
    monkeypatch.setattr(net.asyncio, "sleep", nap)

    async def go():
        seen = []

        async def call(bot, method, timeout):
            seen.append(timeout)
            if len(seen) == 1:
                raise TelegramRetryAfter(method, "slow down", 3)
            return "ok"
        assert await net.patient(call, None, SendAudio(chat_id=1, audio=FSInputFile("x")), None) == "ok"
        assert seen == [net.FILE_TIMEOUT] * 2 and waits == [3.5]
        assert await net.patient(call, None, SendMessage(chat_id=1, text="x"), 7) == "ok" and seen[-1] == 7

        async def expired(bot, method, timeout):
            raise TelegramBadRequest(method, "Bad Request: query is too old and response timeout expired")
        assert await net.patient(expired, None, AnswerCallbackQuery(callback_query_id="1"), None)
        with pytest.raises(TelegramBadRequest):
            await net.patient(expired, None, SendMessage(chat_id=1, text="x"), None)
    asyncio.run(go())


def test_big_uploads_get_more_than_a_minute(tmp_path, monkeypatch):
    """The shortcut methods must reach Telegram with the long timeout, which aiogram alone doesn't do."""
    path = tmp_path / "a.mp3"
    path.write_bytes(b"x")
    seen = []

    async def real(self, bot, method, timeout=None):
        seen.append(timeout)
        return True
    monkeypatch.setattr(net.AiohttpSession, "make_request", real)

    async def go():
        bot = Bot("123:abc", session=net.Session())
        message = Message(message_id=1, date=NOW, chat=Chat(id=1, type="private")).as_(bot)
        await message.reply_audio(FSInputFile(path))
        await message.reply("hi")
    asyncio.run(go())
    assert seen == [net.FILE_TIMEOUT, None]


@scenario
async def test_unexpected_error_reaches_the_user(phone, world, monkeypatch):
    async def broken(*a):
        raise RuntimeError("bug")
    monkeypatch.setattr(db, "library_count", broken)
    await phone.send("/my")
    assert "couldn't" in phone.text and "RuntimeError" in world.alerts[0]


def test_database_from_the_old_version(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, lang TEXT, first_seen INTEGER"
                " NOT NULL, last_seen INTEGER NOT NULL, banned INTEGER NOT NULL DEFAULT 0, blocked_bot INTEGER NOT NULL"
                " DEFAULT 0)")
    con.execute("INSERT INTO users (id, first_seen, last_seen) VALUES (5, 1, 1)")
    con.commit()
    con.close()

    async def go():
        await db.init(path)
        await db.set_quality(5, 720)
        assert await db.get_quality(5) == 720
        await db.close()
    asyncio.run(go())


@scenario
async def test_busy_recognition_says_so_and_tries_again(phone, world, monkeypatch):
    answers, asked = [], []

    async def recognize(path):
        asked.append(path)
        if not answers:
            raise music.RecognitionBusy("Shazam refused twice (HTTP 429)")
        return answers[0]
    monkeypatch.setattr(music, "recognize", recognize)
    music._named.clear()
    phone.tg.files["voice"] = phone.tg.files["vid"] = world.clip
    voice = Voice(file_id="voice", file_unique_id="busy1", duration=18)
    await phone.send(voice=voice)
    assert "busy" in phone.text and phone.labels() == ["🔄 Try again"] and world.downloads == []
    assert "Song recognition" in world.alerts[0] and "Upload" not in world.alerts[0]

    sent = Message(message_id=phone.n, date=NOW, chat=Chat(id=7, type="private"), from_user=phone.user, voice=voice)
    busy = phone.last.model_copy(update={"reply_to_message": sent})
    answers.append("Shakira - Waka Waka")
    await phone.tap("Try again", busy)
    assert phone.last.audio and busy.message_id not in phone.tg.messages
    await phone.send(voice=voice)
    assert phone.last.audio and len(asked) == 2, "a file that was named before isn't sent to Shazam again"
    await phone.raw_tap("again", phone.last)
    assert "too old" in phone.tg.toasts[-1]

    answers.clear()
    await phone.send("https://tiktok.com/@a/video/77")
    video = phone.last
    await phone.tap("Find music", video)
    assert "busy" in phone.text
    busy, answers[:] = phone.last.model_copy(update={"reply_to_message": video}), ["A - B"]
    count = len(world.downloads)
    await phone.tap("Try again", busy)
    assert phone.last.audio and len(world.downloads) == count, "the video in Telegram was used"


def uploads(tg) -> int:
    return sum(isinstance(getattr(m, kind, None), FSInputFile) for m in tg.log for kind in ("audio", "voice", "video"))


@scenario
async def test_a_song_is_uploaded_only_once(phone, world, monkeypatch):
    """Uploads are the slowest step on a home connection."""
    searched = []

    async def search(query, limit=8):
        searched.append(query)
        return [downloader.Track(f"vid{len(searched):08d}", query, "Ch", 60)]  # a different video each time
    monkeypatch.setattr(songs, "search_music", search)
    music._named.clear()
    phone.tg.files["v1"] = phone.tg.files["v2"] = world.clip
    await phone.send(voice=Voice(file_id="v1", file_unique_id="once1", duration=3))
    song = phone.last
    assert song.audio and uploads(phone.tg) == 1

    songs._known.clear()  # as after a restart
    music._named.clear()
    await phone.send(voice=Voice(file_id="v2", file_unique_id="once2", duration=3))
    assert phone.last.audio and uploads(phone.tg) == 1 and len(searched) == 1

    async def top(place):
        return ["SHAKIRA - Waka <Waka>"]
    monkeypatch.setattr(charts, "top_songs", top)
    await phone.send("/top")
    await phone.tap("1")
    assert phone.last.audio and uploads(phone.tg) == 1, "a chart song that was recognized before"

    await phone.raw_tap("fx:bass", song)
    assert uploads(phone.tg) == 2
    await phone.raw_tap("fx:bass", song)
    assert uploads(phone.tg) == 2 and phone.last.audio

    # A bad connection must not make the bot forget the file.
    real, broken = phone.tg.make_request, []

    async def flaky(bot, method, timeout=None):
        if type(method).__name__ == "SendAudio" and broken:
            raise broken.pop()
        return await real(bot, method, timeout)
    monkeypatch.setattr(phone.tg, "make_request", flaky)

    def lost():
        return TelegramNetworkError(method=None, message="Request timeout error")
    broken[:] = [lost()]
    await phone.send("/top")
    top_card = phone.last
    await phone.tap("1", top_card)
    assert phone.last.audio and uploads(phone.tg) == 2
    broken[:] = [lost(), lost()]
    await phone.tap("1", top_card)
    assert phone.labels() == ["🔄 Try again"]
    await phone.tap("Try again")
    assert phone.last.audio and uploads(phone.tg) == 2
    broken[:] = [lost(), lost()]
    await phone.raw_tap("fx:bass", song)
    await phone.raw_tap("fx:bass", song)
    assert phone.last.audio and uploads(phone.tg) == 2

    broken[:] = [TelegramBadRequest(method=None, message="wrong file identifier")]
    await phone.tap("1", top_card)
    assert phone.last.audio and uploads(phone.tg) == 3, "a file Telegram lost is uploaded again"


START = """
import asyncio, sys
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.methods import GetMe
from aiogram.types import User
from app import main
calls = []

async def request(self, bot, method, timeout=None):
    calls.append(method)
    if sys.argv[1] == "bad token":
        raise TelegramUnauthorizedError(method=method, message="Unauthorized")
    if len(calls) in (1, 2, 4):  # 4 is the first command list
        raise TelegramNetworkError(method=method, message="Request timeout error")
    return User(id=1, is_bot=True, first_name="b", username="b") if isinstance(method, GetMe) else True

async def nap(seconds, real=asyncio.sleep):
    print("wait", seconds, flush=True)
    await real(0)

async def polling(self, bot, **kw):
    print("polling", (await bot.me()).username, flush=True)
    while len(calls) < 9:
        await real_sleep(0.01)
    raise RuntimeError("crash while running")

real_sleep = asyncio.sleep
main.Session.make_request = request
main.Dispatcher.start_polling = polling
main.asyncio.sleep = nap
asyncio.run(main.main())
"""


@pytest.mark.parametrize("case, output, error", [
    ("no internet", ["wait 2", "wait 4", "polling b", "wait 2"], "crash while running"),
    ("bad token", [], "Unauthorized"),
])
def test_start_waits_for_internet_and_a_crash_ends_the_process(tmp_path, case, output, error):
    """A crash has to end the process: Docker only restarts a bot that has exited."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "BOT_TOKEN": "123:abc", "ADMIN_IDS": "1", "DB_PATH": str(tmp_path / "b.db"), "PYTHONPATH": root}
    done = subprocess.run([sys.executable, "-c", START, case], env=env, cwd=root, capture_output=True, text=True, timeout=30)
    assert done.returncode == 1 and error in done.stderr.splitlines()[-1]
    assert done.stdout.splitlines() == output
