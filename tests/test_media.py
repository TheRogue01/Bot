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


def test_recognize_tries_several_places(monkeypatch, tmp_path):
    path = str(tmp_path / "a.mp3")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=60", path], check=True)
    answers = [{"matches": []}, {"track": {"title": "Waka Waka", "subtitle": "Shakira"}}]
    heard = []

    class FakeShazam:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            heard.append("closed")

        async def recognize(self, sample):
            heard.append(os.path.getsize(sample))
            return answers[len(heard) - 1]

    monkeypatch.setattr(recognize, "Shazam", FakeShazam)
    assert asyncio.run(recognize.recognize(path)) == "Shakira - Waka Waka"
    assert heard.pop() == "closed"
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
