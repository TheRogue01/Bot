"""yt-dlp wrapper: platform detection, video/audio/photo download, quality list, music search."""
import asyncio
import copy
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar
from urllib.parse import urlparse

import yt_dlp

from .config import config

log = logging.getLogger(__name__)

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

PLATFORMS = {
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com", "instagr.am"),
    "youtube": ("youtube.com", "youtu.be"),
    "x": ("twitter.com", "x.com"),
    "pinterest": ("pinterest.com", "pin.it"),
    "facebook": ("facebook.com", "fb.watch", "fb.com"),
    "snapchat": ("snapchat.com",),
    "likee": ("likee.video", "l.likee.video"),
    "vk": ("vk.com", "vk.ru", "vkvideo.ru"),
    "reddit": ("reddit.com", "redd.it"),
    "vimeo": ("vimeo.com",),
    "dailymotion": ("dailymotion.com", "dai.ly"),
    "soundcloud": ("soundcloud.com",),
    "rutube": ("rutube.ru",),
    "ok": ("ok.ru",),
    "twitch": ("twitch.tv",),  # clips only, see platform_of
}

# These have no video, so download() always returns audio.
AUDIO_ONLY = {"soundcloud"}

# Query parameters that say which post it is. Everything else is tracking and gets dropped.
ID_PARAMS = {
    "youtube": ("v",),
    "facebook": ("v", "story_fbid", "fbid", "id"),
    "vk": ("z",),
    "vimeo": ("h",),
    "rutube": ("p",),
}

ProgressCallback = Callable[[float], None]
T = TypeVar("T")

VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".opus"}

QUALITIES = (360, 720, 1080)
MP3_KBPS = 192

# YouTube answers each kind of "player" differently, and often refuses one while accepting another.
# None is yt-dlp's own choice. Each retry moves on to the next entry.
# visionos comes first because it is the quickest: no JavaScript puzzle to solve, and no wait for an ad to
# finish, which takes 3 to 14 seconds with the TV players.
YOUTUBE_PLAYERS: tuple[list[str] | None, ...] = (["visionos"], None, ["tv_downgraded"])
RETRY_WAITS = (1, 4)  # seconds before the second and third attempt

# Problems that often go away on a second attempt. A private or deleted post is not one of them.
_NETWORK = re.compile(r"timed? ?out|connection|reset by peer|IncompleteRead|bytes read|HTTP Error 5\d\d|resolve"
                      r"|Temporary failure|EOF|SSL", re.I)
_REFUSED = re.compile(r"HTTP Error 4(?:03|29)|not a bot|try again later|page needs to be reloaded|rate.?limit"
                      r"|no video formats|format is not available|Unable to extract|status code|no media files", re.I)
_HOPELESS = re.compile(r"HTTP Error 404|unsupported url|DRM|live stream", re.I)


class TooBig(Exception):
    pass


class DownloadFailed(Exception):
    pass


@dataclass
class MediaFile:
    path: str
    kind: str  # "video" | "photo" | "audio"
    width: int | None = None
    height: int | None = None
    duration: int | None = None


@dataclass
class Result:
    workdir: str
    title: str
    performer: str | None
    files: list[MediaFile] = field(default_factory=list)
    # Seconds spent on "queue", "ask" (the site's answer, with any retries), "download" and "convert".
    timings: dict[str, float] = field(default_factory=dict)

    def cleanup(self) -> None:
        shutil.rmtree(self.workdir, ignore_errors=True)


@dataclass
class Quality:
    height: int  # as in "720p": the shorter side, so vertical videos are labelled correctly
    size: int | None  # bytes, estimated


@dataclass
class QualityList:
    title: str
    videos: list[Quality]
    mp3_size: int | None


@dataclass
class Track:
    video_id: str
    title: str
    uploader: str
    duration: int


class _RecentVideos:
    """YouTube's answer to the quality list, reused for the download so YouTube is asked only once."""

    KEEP_SECONDS = 1800  # the file addresses inside work for a few hours
    SIZE = 50

    def __init__(self) -> None:
        self._items: OrderedDict[str, tuple[float, dict]] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, raw: dict) -> None:
        with self._lock:
            self._items[raw["id"]] = (time.monotonic(), raw)
            self._items.move_to_end(raw["id"])
            while len(self._items) > self.SIZE:
                self._items.popitem(last=False)

    def get(self, url: str) -> dict | None:
        with self._lock:
            saved, raw = self._items.get(youtube_id(url) or "", (0.0, None))
            return copy.deepcopy(raw) if raw and time.monotonic() - saved < self.KEEP_SECONDS else None

    def drop(self, url: str) -> None:
        with self._lock:
            self._items.pop(youtube_id(url) or "", None)


_recent = _RecentVideos()

_semaphore: asyncio.Semaphore | None = None


def _sem() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(config.max_concurrent_downloads)
    return _semaphore


def find_url(text: str | None) -> str | None:
    if not text:
        return None
    m = URL_RE.search(text)
    return m.group(0).rstrip(").,!?") if m else None


def platform_of(url: str) -> str | None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.endswith("twitch.tv") and host != "clips.twitch.tv" and "/clip/" not in parsed.path:
        return None  # streams and recordings can last for hours
    for name, domains in PLATFORMS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return name
    return None


def youtube_id(url: str) -> str | None:
    m = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/|/live/|/embed/)([\w-]{11})", url)
    return m.group(1) if m else None


def normalize(url: str) -> str:
    """Strip tracking params so the same post hits the cache."""
    p = urlparse(url)
    host = (p.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    keep = ID_PARAMS.get(platform_of(url), ())
    query = "&".join(kv for kv in p.query.split("&") if kv.split("=", 1)[0] in keep)
    return f"https://{host}{p.path.rstrip('/')}" + (f"?{query}" if query else "")


class _Progress:
    """Turns yt-dlp's per-file progress into one number from 0 to 1 that never goes down."""

    def __init__(self, callback: ProgressCallback):
        self.callback = callback
        self.last = -1.0
        self.item, self.items = 1, 1  # position in an Instagram album

    def report(self, value: float) -> None:
        value = min(max(value, 0.0), 1.0)
        if value > self.last:
            self.last = value
            self.callback(value)

    def item_done(self) -> None:
        self.report(self.item / self.items)

    def hook(self, d: dict) -> None:
        if d.get("status") == "finished":
            part = 1.0
        elif total := d.get("total_bytes") or d.get("total_bytes_estimate"):
            part = (d.get("downloaded_bytes") or 0) / total
        elif d.get("fragment_count"):
            part = (d.get("fragment_index") or 0) / d["fragment_count"]
        else:
            return
        info = d.get("info_dict") or {}
        # Video and sound often come as two files; the sound is the small one at the end.
        if info.get("vcodec") not in (None, "none") and info.get("acodec") == "none":
            part *= 0.9
        elif self.last > 0 and info.get("vcodec") == "none":
            part = 0.9 + part * 0.1
        item, items = self.item, self.items
        if items == 1 and info.get("n_entries") and info.get("playlist_index"):
            item, items = info["playlist_index"], info["n_entries"]
        self.report((item - 1 + part) / items)


class _Timer:
    """Splits one request into steps, using yt-dlp's progress messages."""

    def __init__(self) -> None:
        self.start = time.monotonic()
        self.first = self.last = None

    def hook(self, d: dict) -> None:
        self.last = time.monotonic()
        if self.first is None:
            self.first = self.last

    def timings(self) -> dict[str, float]:
        end = time.monotonic()
        first, last = self.first or end, self.last or end
        steps = {"ask": first - self.start, "download": last - first, "convert": end - last}
        return {name: round(seconds, 1) for name, seconds in steps.items()}


def _base_opts(workdir: str, platform: str | None) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "outtmpl": os.path.join(workdir, "%(playlist_index|0)s_%(id)s.%(ext)s"),
        "max_filesize": config.max_file_mb * 1024 * 1024,
        "socket_timeout": 30,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "writethumbnail": False,
    }
    if platform == "youtube":
        opts["noplaylist"] = True
        opts["playlistend"] = 1
    else:
        opts["playlistend"] = 10  # Instagram/X carousels
        opts["match_filter"] = yt_dlp.utils.match_filter_func("!is_live")  # a live stream would never end
    if config.cookies_file and os.path.exists(config.cookies_file):
        opts["cookiefile"] = config.cookies_file
    return opts


def _video_opts(workdir: str, platform: str | None, quality: int | None = None) -> dict:
    opts = _base_opts(workdir, platform)
    # "res" compares the shorter side, so 1080 also means 1080x1920 for vertical videos.
    # When the user picked a quality, it matters more than the codec.
    sort = [f"res:{quality}", "vcodec:h264"] if quality else ["vcodec:h264", "res:1080"]
    opts.update(
        {
            # Prefer H.264/AAC in MP4 so videos play inline on every Telegram client.
            "format": "bv*+ba/b",
            "format_sort": [*sort, "acodec:aac", "ext:mp4:m4a"],
            "merge_output_format": "mp4",
        }
    )
    return opts


def _audio_opts(workdir: str, platform: str | None, song: bool = False) -> dict:
    """song=True keeps M4A as it is: Telegram plays it like MP3, and skipping the conversion saves seconds."""
    opts = _base_opts(workdir, platform)
    opts["playlistend"] = 1
    opts.update(
        {
            "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best" if song else "bestaudio/best",
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "m4a>m4a/mp3" if song else "mp3",
                 "preferredquality": str(MP3_KBPS)},
                {"key": "FFmpegMetadata"},
            ],
            # The fastest MP3 setting. The file size stays the same.
            "postprocessor_args": {"extractaudio+ffmpeg_o": ["-compression_level", "9"]},
        }
    )
    return opts


def _file_order(name: str) -> tuple[int, str]:
    index = name.split("_", 1)[0]
    return (int(index) if index.isdigit() else 0, name)


def _collect(workdir: str, info: dict, audio: bool) -> list[MediaFile]:
    entries = info.get("entries") or [info]
    by_id = {str(e.get("id")): e for e in entries if e}
    files = []
    for name in sorted(os.listdir(workdir), key=_file_order):
        path = os.path.join(workdir, name)
        ext = os.path.splitext(name)[1].lower()
        if os.path.getsize(path) > config.max_file_mb * 1024 * 1024:
            raise TooBig()
        meta = by_id.get(os.path.splitext(name)[0].split("_", 1)[-1], info)
        if audio and ext in AUDIO_EXT:
            kind = "audio"
        elif not audio and ext in VIDEO_EXT:
            kind = "video"
        elif not audio and ext in PHOTO_EXT:
            kind = "photo"
        else:
            continue
        files.append(
            MediaFile(
                path=path,
                kind=kind,
                width=meta.get("width"),
                height=meta.get("height"),
                duration=int(meta["duration"]) if meta.get("duration") else None,
            )
        )
    return files


def _best_photo(entry: dict) -> str | None:
    """URL of the largest picture of a post item."""
    thumbs = [th for th in entry.get("thumbnails") or [] if th.get("url")]
    if thumbs:
        # On a tie, the later one wins: yt-dlp lists thumbnails from worst to best.
        return max(enumerate(thumbs), key=lambda p: ((p[1].get("width") or 0) * (p[1].get("height") or 0), p[0]))[1]["url"]
    return entry.get("thumbnail")


def _download_instagram(url: str, workdir: str, opts: dict, progress: _Progress | None = None) -> dict:
    """Download a post that may contain photos, which yt-dlp alone treats as an error."""
    opts = {**opts, "ignore_no_formats_error": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        post = ydl.extract_info(url, download=False, process=False)
        if post is None:
            raise DownloadFailed("no info")
        if post.get("_type") in ("url", "url_transparent"):
            return ydl.process_ie_result(post, download=True)
        is_album = post.get("entries") is not None
        entries = [e for e in (post["entries"] if is_album else [post]) if e][: opts["playlistend"]]
        shared = {k: post[k] for k in ("title", "uploader", "channel", "extractor", "extractor_key", "webpage_url")
                  if post.get(k)}
        done = []
        for index, item in enumerate(entries, start=1):
            if progress:
                progress.item, progress.items = index, len(entries)
            entry = {**shared, **{k: v for k, v in item.items() if v is not None}}
            if entry.get("formats") or entry.get("url"):
                ydl.params["outtmpl"]["default"] = os.path.join(workdir, f"{index}_%(id)s.%(ext)s")
                done.append(ydl.process_ie_result(entry, download=True))
                continue
            photo = _best_photo(entry)
            if not photo:
                continue
            ext = os.path.splitext(urlparse(photo).path)[1].lower()
            path = os.path.join(workdir, f"{index}_{entry['id']}{ext if ext in PHOTO_EXT else '.jpg'}")
            with ydl.urlopen(photo) as response, open(path, "wb") as f:
                shutil.copyfileobj(response, f)
            if progress:
                progress.item_done()
            done.append(entry)
        return {**shared, "entries": done}


def _with_player(opts: dict, attempt: int) -> dict:
    player = YOUTUBE_PLAYERS[attempt % len(YOUTUBE_PLAYERS)]
    return {**opts, "extractor_args": {"youtube": {"player_client": player}}} if player else opts


def _youtube_info(url: str, opts: dict) -> dict:
    """Ask YouTube about a video, without choosing a format yet."""
    with yt_dlp.YoutubeDL(opts) as ydl:
        raw = ydl.extract_info(url, download=False, process=False)
    if raw is None:
        raise DownloadFailed("no info")
    if raw.get("live_status") in ("is_live", "is_upcoming"):
        raise DownloadFailed("this is a live stream")
    return raw


def _download_youtube(url: str, opts: dict, attempt: int) -> dict:
    opts = _with_player(opts, attempt)
    raw = _recent.get(url) if attempt == 0 else None
    if raw is None:
        raw = _youtube_info(url, opts)
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.process_ie_result(raw, download=True)


def _worth_retrying(error: Exception) -> bool:
    text = str(error)
    return not _HOPELESS.search(text) and bool(_NETWORK.search(text) or _REFUSED.search(text))


def _retrying(platform: str | None, what: str, action: Callable[[int], T]) -> T:
    """Run action(attempt) again after short pauses while the error looks temporary."""
    attempts = len(YOUTUBE_PLAYERS) if platform == "youtube" else 2
    for attempt in range(attempts):
        try:
            return action(attempt)
        except DownloadFailed as e:
            if attempt + 1 == attempts or not _worth_retrying(e):
                raise
            log.info("%s: attempt %d of %d failed, trying again: %s", what, attempt + 1, attempts, e)
            time.sleep(RETRY_WAITS[attempt])
    raise AssertionError("unreachable")


def _download_sync(url: str, audio: bool, quality: int | None = None,
                   progress: ProgressCallback | None = None, song: bool = False) -> Result:
    timer = _Timer()

    def once(attempt: int) -> Result:
        try:
            result = _download_once(url, audio, quality, progress, attempt, song, timer)
            result.timings = timer.timings()
            return result
        except DownloadFailed:
            _recent.drop(url)
            timer.first = timer.last = None  # a failed attempt counts as time spent asking
            raise

    return _retrying(platform_of(url), url, once)


def _download_once(url: str, audio: bool, quality: int | None, progress: ProgressCallback | None,
                   attempt: int, song: bool, timer: _Timer) -> Result:
    platform = platform_of(url)
    audio = audio or platform in AUDIO_ONLY
    if platform == "ok":
        url = url.replace("://m.ok.ru/", "://ok.ru/", 1)  # yt-dlp only knows the desktop address
    os.makedirs(config.download_dir, exist_ok=True)
    workdir = tempfile.mkdtemp(dir=config.download_dir)
    opts = _audio_opts(workdir, platform, song) if audio else _video_opts(workdir, platform, quality)
    tracker = _Progress(progress) if progress else None
    opts["progress_hooks"] = [timer.hook, *([tracker.hook] if tracker else [])]
    try:
        if platform == "instagram" and not audio:
            info = _download_instagram(url, workdir, opts, tracker)
        elif platform == "youtube":
            info = _download_youtube(url, opts, attempt)
        else:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        if info is None:
            raise DownloadFailed("no info")
        files = _collect(workdir, info, audio)
        if not files:
            # yt-dlp skips files over max_filesize silently.
            filesize = info.get("filesize") or info.get("filesize_approx") or 0
            if filesize > config.max_file_mb * 1024 * 1024:
                raise TooBig()
            raise DownloadFailed("no media files produced")
        title = (info.get("track") or info.get("title") or "").strip()[:200]
        performer = info.get("artist") or info.get("uploader") or info.get("channel")
        return Result(workdir=workdir, title=title, performer=performer, files=files)
    except TooBig:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    except DownloadFailed:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    except yt_dlp.utils.DownloadError as e:
        shutil.rmtree(workdir, ignore_errors=True)
        if "File is larger than max-filesize" in str(e):
            raise TooBig() from e
        raise DownloadFailed(str(e)) from e
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(workdir, ignore_errors=True)
        raise DownloadFailed(repr(e)) from e


async def download(url: str, audio: bool = False, quality: int | None = None,
                   progress: ProgressCallback | None = None, song: bool = False) -> Result:
    """`progress` gets numbers from 0 to 1 while downloading. It is called from a worker thread.

    song=True returns audio as M4A when the site has it, and as MP3 otherwise."""
    asked = time.monotonic()
    async with _sem():
        queued = round(time.monotonic() - asked, 1)
        result = await asyncio.to_thread(_download_sync, url, audio or song, quality, progress, song)
        result.timings = {"queue": queued, **result.timings}
        return result


def _selected_size(info: dict) -> int | None:
    """Expected file size of the formats yt-dlp picked, or None if any part is unknown."""
    total = 0
    for f in info.get("requested_formats") or [info]:
        size = f.get("filesize") or f.get("filesize_approx")
        if not size:
            return None
        total += int(size)
    return total


def _matches(info: dict, wanted: int) -> bool:
    """False when the video has no such quality and yt-dlp fell back to another one."""
    sides = [s for s in (info.get("width"), info.get("height")) if s]
    if not sides:
        return False
    # Widescreen films are e.g. 1920x804 and still "1080p", so the longer side counts too.
    long_side = wanted * 16 / 9
    return abs(min(sides) - wanted) <= wanted * 0.1 or abs(max(sides) - long_side) <= long_side * 0.1


def _pick_qualities(raw: dict) -> QualityList:
    """Work out which file each quality button would give, using the same rules as the download."""
    limit = config.max_file_mb * 1024 * 1024
    videos: dict[int, Quality] = {}
    for wanted in QUALITIES:
        with yt_dlp.YoutubeDL(_video_opts("", "youtube", wanted)) as ydl:
            info = ydl.process_ie_result(copy.deepcopy(raw), download=False)
        if not _matches(info, wanted):
            continue
        size = _selected_size(info)
        if size is None or size <= limit:
            videos[wanted] = Quality(wanted, size)
    duration = raw.get("duration")
    mp3_size = int(duration * MP3_KBPS * 1000 / 8) if duration else None
    return QualityList(raw.get("title") or "", list(videos.values()), mp3_size)


def _qualities_once(url: str, attempt: int) -> QualityList:
    try:
        raw = _youtube_info(url, _with_player(_video_opts("", "youtube"), attempt))
        if raw.get("_type", "video") != "video":
            raise DownloadFailed("not a single video")
        options = _pick_qualities(raw)
        if not options.videos and attempt == 0 and not raw.get("formats"):
            raise DownloadFailed("no video formats")
        _recent.put(raw)
        return options
    except DownloadFailed:
        raise
    except Exception as e:  # noqa: BLE001
        raise DownloadFailed(str(e) or repr(e)) from e


def _qualities_sync(url: str) -> QualityList:
    return _retrying("youtube", url, lambda attempt: _qualities_once(url, attempt))


async def list_qualities(url: str) -> QualityList:
    async with _sem():
        return await asyncio.to_thread(_qualities_sync, url)


def _search_sync(query: str, limit: int) -> list[Track]:
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit * 2}:{query}", download=False)
    tracks = []
    for e in info.get("entries") or []:
        dur = int(e.get("duration") or 0)
        # Skip long mixes and live streams; keep normal songs.
        if not e.get("id") or dur == 0 or dur > 15 * 60:
            continue
        tracks.append(Track(e["id"], e.get("title") or "?", e.get("channel") or e.get("uploader") or "", dur))
        if len(tracks) >= limit:
            break
    return tracks


async def search_music(query: str, limit: int = 8) -> list[Track]:
    return await asyncio.to_thread(_search_sync, query, limit)
