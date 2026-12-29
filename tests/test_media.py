"""Qualities, Instagram photo posts and song recognition, without touching the internet."""
import asyncio
import functools
import http.server
import os
import subprocess
import threading

os.environ.setdefault("BOT_TOKEN", "123:abc")
os.environ.setdefault("ADMIN_IDS", "1")

import pytest  # noqa: E402
import yt_dlp  # noqa: E402

from app import downloader, recognize, services  # noqa: E402

MB = 1024 * 1024


def video(fid, w, h, size, codec="avc1.64001f"):
    return {"format_id": fid, "url": f"https://x/{fid}", "ext": "mp4", "width": w, "height": h,
            "vcodec": codec, "acodec": "none", "filesize": size}


def youtube_info(*formats):
    return {"id": "ID", "title": "Clip", "duration": 100, "extractor": "youtube", "extractor_key": "Youtube",
            "webpage_url": "https://youtube.com/watch?v=ID",
            "formats": [{"format_id": "140", "url": "https://x/140", "ext": "m4a", "vcodec": "none",
                         "acodec": "mp4a.40.2", "filesize": 2 * MB}, *formats]}


def pick(monkeypatch, *formats, limit="2000"):
    monkeypatch.setenv("MAX_FILE_MB", limit)
    return [(q.height, q.size // MB) for q in downloader._pick_qualities(youtube_info(*formats)).videos]


def test_qualities_with_sizes(monkeypatch):
    formats = [video("18", 640, 360, 5 * MB), video("22", 1280, 720, 20 * MB), video("37", 1920, 1080, 60 * MB),
               video("313", 3840, 2160, 400 * MB, "vp09")]
    assert pick(monkeypatch, *formats) == [(360, 7), (720, 22), (1080, 62)]
    # Files over the limit get no button.
    assert pick(monkeypatch, *formats, limit="50") == [(360, 7), (720, 22)]


def test_missing_vertical_and_widescreen_qualities(monkeypatch):
    assert pick(monkeypatch, video("a", 640, 360, MB)) == [(360, 3)]
    assert pick(monkeypatch, video("a", 360, 640, MB), video("b", 1080, 1920, 9 * MB)) == [(360, 3), (1080, 11)]
    assert pick(monkeypatch, video("a", 1920, 804, 9 * MB)) == [(1080, 11)]


def test_quality_keyboard():
    options = downloader.QualityList("T", [downloader.Quality(720, 20 * MB), downloader.Quality(1080, None)], 3 * MB)
    buttons = [(b.text, b.callback_data) for row in services.quality_keyboard(7, options).inline_keyboard for b in row]
    assert buttons == [("🎬 720p · 20 MB", "q:7:720"), ("🎬 1080p", "q:7:1080"), ("🎵 MP3 · 3 MB", "a:7")]


@pytest.fixture
def media_server(tmp_path):
    root = tmp_path / "www"
    root.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=64x64", "-f", "lavfi", "-i",
                    "sine=d=1", str(root / "v.mp4")], check=True)
    (root / "big.jpg").write_bytes(b"big")
    (root / "small.jpg").write_bytes(b"small")

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def fake_extract(monkeypatch, post):
    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", lambda self, url, **kw: post)


def photo_item(base, item_id):
    return {"id": item_id, "formats": [], "thumbnails": [
        {"url": f"{base}/big.jpg?x=1", "width": 1080, "height": 1350},
        {"url": f"{base}/small.jpg", "width": 100, "height": 125}]}


def test_instagram_mixed_album_keeps_order(monkeypatch, tmp_path, media_server):
    monkeypatch.setattr(downloader, "config", type("C", (), {
        "download_dir": str(tmp_path / "dl"), "max_file_mb": 50, "cookies_file": ""})())
    video_item = {"id": "a_b", "duration": 1.0,
                  "formats": [{"url": f"{media_server}/v.mp4", "format_id": "0", "width": 64, "height": 64}]}
    items = [photo_item(media_server, f"z{i}") for i in range(9)]
    items.insert(1, video_item)
    fake_extract(monkeypatch, {"_type": "playlist", "id": "P", "title": "Post by me", "extractor": "Instagram",
                               "extractor_key": "Instagram", "webpage_url": "https://instagram.com/p/P",
                               "entries": items})
    result = downloader._download_sync("https://instagram.com/p/P", audio=False)
    assert [f.kind for f in result.files] == ["photo", "video"] + ["photo"] * 8
    assert [os.path.basename(f.path).split("_")[0] for f in result.files] == [str(i) for i in range(1, 11)]
    assert open(result.files[0].path, "rb").read() == b"big"
    assert (result.files[1].width, result.files[1].duration) == (64, 1)
    assert result.title == "Post by me"
    result.cleanup()


def test_instagram_single_photo(monkeypatch, tmp_path, media_server):
    monkeypatch.setattr(downloader, "config", type("C", (), {
        "download_dir": str(tmp_path / "dl"), "max_file_mb": 50, "cookies_file": ""})())
    fake_extract(monkeypatch, {**photo_item(media_server, "P"), "title": "One"})
    result = downloader._download_sync("https://instagram.com/p/P", audio=False)
    assert [f.kind for f in result.files] == ["photo"]


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch):
    recognize._slots.clear()
    monkeypatch.setattr(recognize, "_paused_until", float("-inf"))
    monkeypatch.setattr(recognize, "_refusals", 0)


def test_recognize_tries_several_places(monkeypatch, tmp_path):
    path = str(tmp_path / "a.mp3")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=60", path], check=True)
    answers = [{"matches": []}, {"track": {"title": "Waka Waka", "subtitle": "Shakira"}}]
    heard = []

    class FakeShazam:
        def __init__(self, http_client):
            pass

        async def recognize(self, sample):
            heard.append(os.path.getsize(sample))
            return answers[len(heard) - 1]

    monkeypatch.setattr(recognize, "Shazam", FakeShazam)
    assert asyncio.run(recognize.recognize(path)) == "Shakira - Waka Waka"
    assert len(heard) == 2 and all(size > 12 * 16000 * 2 for size in heard)


def test_recognize_without_audio(tmp_path):
    path = tmp_path / "x.bin"
    path.write_bytes(b"not media")
    assert asyncio.run(recognize.recognize(str(path))) is None


def test_new_sites_and_link_ids():
    of, norm = downloader.platform_of, downloader.normalize
    assert [of(u) for u in ("https://vkvideo.ru/video-1_2", "https://redd.it/a", "https://on.soundcloud.com/a",
                            "https://m.ok.ru/video/1", "https://clips.twitch.tv/A", "https://www.twitch.tv/u/clip/A",
                            "https://www.twitch.tv/videos/1", "https://notok.ru/video/1")] == [
        "vk", "reddit", "soundcloud", "ok", "twitch", "twitch", None, None]
    # Different videos must not share a cache entry.
    assert norm("https://www.facebook.com/watch/?v=123&ref=x") == "https://facebook.com/watch?v=123"
    assert norm("https://vk.com/video?z=video-1_2&t=5") == "https://vk.com/video?z=video-1_2"


def test_progress_covers_video_then_audio():
    seen = []
    tracker = downloader._Progress(seen.append)
    for codecs in ({"vcodec": "avc1", "acodec": "none"}, {"vcodec": "none", "acodec": "mp4a"}):
        tracker.hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "info_dict": codecs})
        tracker.hook({"status": "finished", "info_dict": codecs})
    assert seen == pytest.approx([0.45, 0.9, 0.95, 1.0])


def test_progress_from_a_real_download(monkeypatch, tmp_path, media_server):
    monkeypatch.setattr(downloader, "config", type("C", (), {
        "download_dir": str(tmp_path / "dl"), "max_file_mb": 50, "cookies_file": ""})())
    clip = {"id": "V", "formats": [{"url": f"{media_server}/v.mp4", "format_id": "0"}]}
    fake_extract(monkeypatch, {"_type": "playlist", "id": "P", "title": "T", "extractor": "Instagram",
                               "extractor_key": "Instagram", "webpage_url": "https://instagram.com/p/P",
                               "entries": [photo_item(media_server, "A"), clip]})
    seen = []
    downloader._download_sync("https://instagram.com/p/P", audio=False, progress=seen.append)
    assert seen[0] == 0.5 and seen[-1] == 1.0 and seen == sorted(seen)


def test_soundcloud_is_always_audio(monkeypatch, tmp_path):
    used = []
    monkeypatch.setattr(downloader, "_audio_opts", lambda *a: used.append("audio") or {"quiet": True})
    fake_extract(monkeypatch, None)
    with pytest.raises(downloader.DownloadFailed):
        downloader._download_sync("https://soundcloud.com/a/b", audio=False)
    assert used == ["audio"]


@pytest.fixture
def no_waiting(monkeypatch):
    monkeypatch.setattr(downloader.time, "sleep", lambda s: None)
    monkeypatch.setattr(downloader, "_recent", downloader._RecentVideos())


def failing_youtube(monkeypatch, tmp_path, error, works_from=99):
    """YouTube that refuses until attempt number `works_from`. Returns the players it was asked with."""
    monkeypatch.setattr(downloader, "config", type("C", (), {
        "download_dir": str(tmp_path / "dl"), "max_file_mb": 50, "cookies_file": ""})())
    asked = []

    def extract(self, url, **kw):
        asked.append((self.params.get("extractor_args") or {}).get("youtube", {}).get("player_client"))
        if len(asked) < works_from:
            raise yt_dlp.utils.DownloadError(error)
        return youtube_info(video("22", 1280, 720, 20 * MB))
    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", extract)
    return asked


@pytest.mark.parametrize("error", ["Sign in to confirm you’re not a bot", "HTTP Error 403: Forbidden",
                                   "Video unavailable. This content isn't available, try again later",
                                   "The read operation timed out"])
def test_refused_youtube_is_asked_with_other_players(monkeypatch, tmp_path, no_waiting, error):
    asked = failing_youtube(monkeypatch, tmp_path, error, works_from=3)
    assert [q.height for q in downloader._qualities_sync("https://youtu.be/abcdefghijk").videos] == [720]
    assert asked == [["visionos"], None, ["tv_downgraded"]]


@pytest.mark.parametrize("error", ["Private video. Sign in if you've been granted access",
                                   "Sign in to confirm your age", "Video unavailable. Removed by the uploader"])
def test_lost_causes_are_not_retried(monkeypatch, tmp_path, no_waiting, error):
    asked = failing_youtube(monkeypatch, tmp_path, error)
    with pytest.raises(downloader.DownloadFailed):
        downloader._download_sync("https://youtu.be/abcdefghijk", audio=False)
    assert len(asked) == 1


def test_download_reuses_the_quality_answer_once(monkeypatch, tmp_path, no_waiting):
    asked = failing_youtube(monkeypatch, tmp_path, "", works_from=1)
    raw = {**youtube_info(video("22", 1280, 720, MB)), "id": "abcdefghijk"}
    downloader._recent.put(raw)
    processed = []

    def process(self, info, download=True, **kw):
        processed.append(info["id"])
        if len(processed) == 1:
            raise yt_dlp.utils.DownloadError("HTTP Error 403: Forbidden")
        path = self.params["outtmpl"]["default"].replace("%(playlist_index|0)s_%(id)s.%(ext)s", "0_ID.mp4")
        open(path, "wb").write(b"x")
        return info
    monkeypatch.setattr(yt_dlp.YoutubeDL, "process_ie_result", process)
    result = downloader._download_sync("https://www.youtube.com/watch?v=abcdefghijk", audio=False, quality=720)
    # The saved answer was tried first. After it failed, YouTube was asked afresh with another player.
    assert processed == ["abcdefghijk", "ID"] and asked == [None]
    assert result.files[0].kind == "video"


def test_live_streams_are_refused(monkeypatch, tmp_path, no_waiting):
    failing_youtube(monkeypatch, tmp_path, "", works_from=1)
    fake_extract(monkeypatch, {"id": "abcdefghijk", "live_status": "is_live"})
    with pytest.raises(downloader.DownloadFailed, match="live stream"):
        downloader._download_sync("https://youtu.be/abcdefghijk", audio=False)


def test_recognize_survives_one_bad_answer(monkeypatch, tmp_path):
    path = str(tmp_path / "a.mp3")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=60", path], check=True)
    answers = [OSError("down"), {"track": {"title": "T", "subtitle": "A"}}]

    class FakeShazam:
        def __init__(self, http_client):
            pass

        async def recognize(self, sample):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
    monkeypatch.setattr(recognize, "Shazam", FakeShazam)
    assert asyncio.run(recognize.recognize(path)) == "A - T"
    answers[:] = [OSError("down")] * 3
    recognize._slots.clear()
    with pytest.raises(recognize.RecognitionBusy):
        asyncio.run(recognize.recognize(path))
    assert len(answers) == 1, "two failures in a row are enough"


@pytest.mark.parametrize("duration, samples", [(3, 1), (18.5, 1), (30, 2), (60, 3)])
def test_short_recordings_use_fewer_requests(duration, samples):
    starts = recognize._starts(duration)
    assert len(starts) == samples and all(0 <= s <= max(duration - 12, 0) for s in starts)


@pytest.fixture
def shazam(monkeypatch, tmp_path):
    """A Shazam that, like the real one, refuses the 4th request within 30 seconds. Time is simulated."""
    path = str(tmp_path / "a.mp3")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=5", path], check=True)

    class World:
        now, asked, refused, down = 1000.0, [], 0, False
    world = World()
    world.asked = []

    class FakeShazam:
        def __init__(self, http_client):
            assert http_client.retry_options.attempts == 2 and 429 not in http_client.retry_options.statuses

        async def recognize(self, sample):
            if world.down or len([t for t in world.asked if t > world.now - 29]) >= 3:
                world.refused += 1
                raise recognize.RateLimited("429")
            world.asked.append(world.now)
            return {"track": {"title": "T", "subtitle": "A"}}

    async def sleep(seconds):
        world.now += seconds
    monkeypatch.setattr(recognize, "Shazam", FakeShazam)
    monkeypatch.setattr(recognize.time, "monotonic", lambda: world.now)
    monkeypatch.setattr(recognize.asyncio, "sleep", sleep)
    world.recognize = lambda: asyncio.run(recognize.recognize(path))
    return world


def test_recognize_waits_instead_of_being_refused(shazam):
    for _ in range(7):
        assert shazam.recognize() == "A - T"
    assert shazam.refused == 0 and shazam.asked[2] == 1000 and shazam.now == 1060


def test_recognize_recovers_from_one_refusal(shazam):
    shazam.asked = [999.0] * 3  # someone else on this address used the limit up
    assert shazam.recognize() == "A - T"
    assert shazam.refused == 1 and shazam.now == 1030


def test_recognize_leaves_shazam_alone_while_it_refuses(shazam):
    shazam.down = True
    with pytest.raises(recognize.RecognitionBusy):
        shazam.recognize()
    assert shazam.refused == 2
    for _ in range(5):
        with pytest.raises(recognize.RecognitionBusy):
            shazam.recognize()
    assert shazam.refused == 2, "no more requests during the pause"
    shazam.down, shazam.now = False, shazam.now + 60
    assert shazam.recognize() == "A - T"


@pytest.mark.parametrize("text, key", [
    ("[Instagram] A: This content isn't available to everyone: It can't be seen by certain audiences.", "err_restricted"),
    ("The uploader has not made this video available in your country", "err_restricted"),
    ("this is a live stream", "err_live"),
    ("Video unavailable. This content isn't available, try again later", None),
    ("Video unavailable. This video has been removed by the uploader", "err_gone"),
    ("Sign in to confirm you're not a bot", None),
    ("Sign in to confirm your age", "err_age"),
])
def test_what_users_are_told(text, key):
    from app.handlers.download import post_problem
    assert post_problem(downloader.DownloadFailed(text)) == key
    if key:
        assert not downloader._worth_retrying(downloader.DownloadFailed(text))


@pytest.mark.parametrize("source, song, expected", [
    ("a.m4a", True, ".m4a"), ("a.mp3", True, ".mp3"), ("a.webm", True, ".mp3"), ("a.m4a", False, ".mp3")])
def test_songs_are_only_converted_when_needed(monkeypatch, tmp_path, source, song, expected):
    monkeypatch.setattr(downloader, "config", type("C", (), {
        "download_dir": str(tmp_path / "dl"), "max_file_mb": 50, "cookies_file": "", "max_concurrent_downloads": 1})())
    monkeypatch.setattr(downloader, "_semaphore", None)
    root = tmp_path / "www"
    root.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=2", str(root / source)], check=True)
    codec = {"a.m4a": "mp4a.40.2", "a.mp3": "mp3", "a.webm": "opus"}[source]
    info = {"id": "S", "title": "Song", "extractor": "x", "extractor_key": "X", "webpage_url": "https://x/s",
            "formats": [{"format_id": "0", "url": (root / source).as_uri(), "ext": source[2:], "vcodec": "none",
                         "acodec": codec}]}
    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info",
                        lambda self, url, **kw: self.process_ie_result(info, download=True))
    base = downloader._base_opts
    monkeypatch.setattr(downloader, "_base_opts", lambda *a: {**base(*a), "enable_file_urls": True})
    result = asyncio.run(downloader.download("https://vimeo.com/1", audio=True, song=song))
    assert [os.path.splitext(f.path)[1] for f in result.files] == [expected]
    assert result.files[0].kind == "audio" and list(result.timings) == ["queue", "ask", "download", "convert"]
    result.cleanup()
